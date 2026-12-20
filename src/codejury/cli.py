import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from enum import StrEnum
from importlib.metadata import version
from pathlib import Path
from typing import assert_never

from codejury.backends import make_judge
from codejury.config import (
    Backend,
    Config,
    ConfigError,
    TriageConfig,
    apply_rules,
    check_triage,
    load_config,
)
from codejury.model import Finding, ReprAsValue, Severity, Status
from codejury.report import Summary, render_host, render_json, render_text
from codejury.scope import Scope, ScopeError, changed_lines, in_scope, resolve_paths
from codejury.sources import SourceError, collect, prepare
from codejury.state import cache_path, load_cache, save_cache
from codejury.triage import host_batches, host_instructions, run

EXIT_OK = 0
EXIT_VIOLATIONS = 1
EXIT_ERROR = 2


class OutputFormat(ReprAsValue):
    TEXT = "text"
    JSON = "json"


class FailOn(ReprAsValue):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"
    NEVER = "never"


class ScanArgs(argparse.Namespace):
    command: str = ""
    paths: Sequence[str] = ()
    diff: str | None = None
    config: Path = Path(".codejury.yml")
    output_format: OutputFormat = OutputFormat.TEXT
    triage: Backend | None = None
    fail_on: FailOn = FailOn.ERROR
    no_cache: bool = False
    max_calls: int | None = None


def _soft[E: StrEnum](enum: type[E]) -> Callable[[str], E | str]:
    # argparse's own "invalid choice" message (built from `choices`) already names the
    # allowed values, so an unmatched value is passed through for that check to reject
    def parse(raw: str) -> E | str:
        try:
            return enum(raw)
        except ValueError:
            return raw

    return parse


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
        "--format",
        dest="output_format",
        type=_soft(OutputFormat),
        choices=list(OutputFormat),
        default=OutputFormat.TEXT,
    )
    _ = scan_parser.add_argument(
        "--triage", type=_soft(Backend), choices=list(Backend), help="override triage.backend"
    )
    _ = scan_parser.add_argument(
        "--fail-on",
        type=_soft(FailOn),
        choices=list(FailOn),
        default=FailOn.ERROR,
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
    except (ConfigError, ScopeError, SourceError) as exc:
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
    triage = _resolve_triage(config.triage, args)
    findings, triage_error = _triage(findings, replace(config, triage=triage), args)
    errors = [*collected.errors, *([f"triage: {triage_error}"] if triage_error else [])]
    summary = Summary(
        findings=findings,
        dropped_without_prompt=dropped,
        out_of_scope=len(collected.candidates) - len(kept),
        skipped_sources=collected.skipped,
        errors=errors,
    )
    _ = sys.stdout.write(_render(summary, triage, config.context, args.output_format))
    for error in errors:
        _ = sys.stderr.write(f"codejury: {error}\n")
    if errors:
        return EXIT_ERROR
    return EXIT_VIOLATIONS if _blocking(findings, args.fail_on) else EXIT_OK


def _resolve_triage(triage: TriageConfig, args: ScanArgs) -> TriageConfig:
    resolved = replace(
        triage,
        backend=args.triage or triage.backend,
        max_calls=args.max_calls or triage.max_calls,
    )
    check_triage(resolved)
    return resolved


def _render(
    summary: Summary, triage: TriageConfig, context: str, output_format: OutputFormat
) -> str:
    if triage.backend == Backend.HOST:
        return render_host(host_instructions(context), host_batches(summary.findings), summary)
    match output_format:
        case OutputFormat.JSON:
            return render_json(summary)
        case OutputFormat.TEXT:
            return render_text(summary)
        case _:
            assert_never(output_format)


def _triage(findings: list[Finding], config: Config, args: ScanArgs) -> tuple[list[Finding], str]:
    if config.triage.backend in (Backend.NONE, Backend.HOST):
        return findings, ""
    path = cache_path(config.root)
    stored = load_cache(path)
    result = run(findings, make_judge(config.triage), config, {} if args.no_cache else stored)
    save_cache(path, stored | result.fresh)
    if result.all_invalid:
        _ = sys.stderr.write("codejury: every triage call failed; findings stay untriaged\n")
    return result.findings, result.backend_error


def _blocking(findings: list[Finding], fail_on: FailOn) -> bool:
    if fail_on == FailOn.NEVER:
        return False
    order = list(Severity)
    limit = order.index(Severity(fail_on))
    return any(f.status == Status.VIOLATION and order.index(f.severity) <= limit for f in findings)
