import argparse
import sys
from collections.abc import Sequence
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path

from codejury.backends import make_judge
from codejury.config import BACKENDS, Config, ConfigError, apply_rules, check_triage, load_config
from codejury.model import SEVERITIES, Finding
from codejury.report import Summary, render_json, render_text
from codejury.scope import Scope, ScopeError, changed_lines, in_scope, resolve_paths
from codejury.sources import SourceError, collect, prepare
from codejury.state import cache_path, load_cache, save_cache
from codejury.triage import BackendError, run

EXIT_OK = 0
EXIT_VIOLATIONS = 1
EXIT_ERROR = 2


class ScanArgs(argparse.Namespace):
    command: str = ""
    paths: Sequence[str] = ()
    diff: str | None = None
    config: Path = Path(".codejury.yml")
    output_format: str = "text"
    triage: str | None = None
    fail_on: str = "error"
    no_cache: bool = False
    max_calls: int | None = None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codejury",
        description="Static heuristics find candidates; an LLM triages them against project rules.",
    )
    _ = parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('codejury')}"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    scan_parser = commands.add_parser("scan", help="run the sources and report findings")
    _ = scan_parser.add_argument("paths", nargs="*", help="limit the scan to these paths")
    _ = scan_parser.add_argument(
        "--diff", metavar="BASE", help="only lines changed since the merge-base with BASE"
    )
    _ = scan_parser.add_argument("--config", type=Path, default=Path(".codejury.yml"))
    _ = scan_parser.add_argument(
        "--format", dest="output_format", choices=("text", "json"), default="text"
    )
    _ = scan_parser.add_argument("--triage", choices=BACKENDS, help="override triage.backend")
    _ = scan_parser.add_argument(
        "--fail-on",
        choices=(*SEVERITIES, "never"),
        default="error",
        help="lowest severity of a violation that makes the exit code 1",
    )
    _ = scan_parser.add_argument("--no-cache", action="store_true", help="ignore cached verdicts")
    _ = scan_parser.add_argument("--max-calls", type=_positive, help="override triage.max_calls")
    return parser


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        msg = "must be at least 1"
        raise argparse.ArgumentTypeError(msg)
    return value


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv, namespace=ScanArgs())
    try:
        return scan(args)
    except (ConfigError, ScopeError, SourceError, BackendError) as exc:
        _ = sys.stderr.write(f"codejury: {exc}\n")
        return EXIT_ERROR


def scan(args: ScanArgs) -> int:
    config = load_config(args.config)
    scope = Scope(
        paths=resolve_paths(list(args.paths), config.root),
        changed=None if args.diff is None else changed_lines(config.root, args.diff),
    )
    collected = collect(prepare(config), scope, config.root)
    kept = [candidate for candidate in collected.candidates if in_scope(candidate, scope)]
    findings, dropped = apply_rules(kept, config.rules)
    findings = _triage(findings, config, args)
    summary = Summary(
        findings=findings,
        dropped_without_prompt=dropped,
        out_of_scope=len(collected.candidates) - len(kept),
        skipped_sources=collected.skipped,
        errors=collected.errors,
    )
    render = render_json if args.output_format == "json" else render_text
    _ = sys.stdout.write(render(summary))
    for error in collected.errors:
        _ = sys.stderr.write(f"codejury: {error}\n")
    if collected.errors:
        return EXIT_ERROR
    return EXIT_VIOLATIONS if _blocking(findings, args.fail_on) else EXIT_OK


def _triage(findings: list[Finding], config: Config, args: ScanArgs) -> list[Finding]:
    triage = replace(
        config.triage,
        backend=args.triage or config.triage.backend,
        max_calls=args.max_calls or config.triage.max_calls,
    )
    check_triage(triage)
    if triage.backend == "none":
        return findings
    path = cache_path(config.root)
    stored = load_cache(path)
    judged, fresh = run(
        findings,
        make_judge(triage),
        replace(config, triage=triage),
        {} if args.no_cache else stored,
    )
    save_cache(path, stored | fresh)
    return judged


def _blocking(findings: list[Finding], fail_on: str) -> bool:
    if fail_on == "never":
        return False
    limit = SEVERITIES.index(fail_on)
    return any(f.status == "violation" and SEVERITIES.index(f.severity) <= limit for f in findings)
