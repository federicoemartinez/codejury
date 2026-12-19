import argparse
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

from hybrid_check.config import ConfigError, apply_rules, load_config
from hybrid_check.report import Summary, render_json, render_text
from hybrid_check.scope import Scope, ScopeError, changed_lines, in_scope, resolve_paths
from hybrid_check.sources import SourceError, collect, prepare

EXIT_OK = 0
EXIT_ERROR = 2


class ScanArgs(argparse.Namespace):
    command: str = ""
    paths: Sequence[str] = ()
    diff: str | None = None
    config: Path = Path(".hybrid-check.yml")
    output_format: str = "text"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hybrid-check",
        description="Static heuristics find candidates; an LLM triages them against project rules.",
    )
    _ = parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('hybrid-check')}"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    scan_parser = commands.add_parser("scan", help="run the sources and report findings")
    _ = scan_parser.add_argument("paths", nargs="*", help="limit the scan to these paths")
    _ = scan_parser.add_argument(
        "--diff", metavar="BASE", help="only lines changed since the merge-base with BASE"
    )
    _ = scan_parser.add_argument("--config", type=Path, default=Path(".hybrid-check.yml"))
    _ = scan_parser.add_argument(
        "--format", dest="output_format", choices=("text", "json"), default="text"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv, namespace=ScanArgs())
    try:
        return scan(args)
    except (ConfigError, ScopeError, SourceError) as exc:
        _ = sys.stderr.write(f"hybrid-check: {exc}\n")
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
        _ = sys.stderr.write(f"hybrid-check: {error}\n")
    return EXIT_ERROR if collected.errors else EXIT_OK
