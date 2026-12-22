import argparse
import sys
from collections.abc import Sequence
from dataclasses import replace
from enum import StrEnum
from importlib.metadata import version
from pathlib import Path
from typing import assert_never

from codejury.backends import make_agent_judge, make_judge
from codejury.config import (
    Config,
    ConfigError,
    apply_rules,
    load_config,
    require_judge,
)
from codejury.model import Finding, Severity, Status, TriageLevel
from codejury.report import Summary, render_host, render_json, render_text
from codejury.scope import Scope, ScopeError, changed_lines, in_scope, resolve_paths
from codejury.sources import SourceError, collect, prepare
from codejury.state import cache_path, load_cache, save_cache
from codejury.triage import host_batches, host_instructions, run

EXIT_OK = 0
EXIT_VIOLATIONS = 1
EXIT_ERROR = 2

DEFAULT_CONFIG_PATH = Path(".codejury.yml")


class OutputFormat(StrEnum):
    TEXT = "text"
    JSON = "json"


class FailOn(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"
    NEVER = "never"


class TriageOverride(StrEnum):
    NONE = "none"
    HOST = "host"
    ONE_SHOT = "one-shot"
    AGENT_SESSION = "agent-session"


class ScanArgs(argparse.Namespace):
    command: str = ""
    paths: Sequence[str] = ()
    diff: str | None = None
    config: Path = DEFAULT_CONFIG_PATH
    output_format: str = OutputFormat.TEXT.value
    triage: str | None = None
    fail_on: str = FailOn.ERROR.value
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
    _ = scan_parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    _ = scan_parser.add_argument(
        "--format",
        dest="output_format",
        choices=[member.value for member in OutputFormat],
        default=OutputFormat.TEXT.value,
    )
    _ = scan_parser.add_argument(
        "--triage",
        choices=[member.value for member in TriageOverride],
        help="judge every candidate at this level, or hand them to the host agent",
    )
    _ = scan_parser.add_argument(
        "--fail-on",
        choices=[member.value for member in FailOn],
        default=FailOn.ERROR.value,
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
    override = TriageOverride(args.triage) if args.triage else None
    forced = _forced_level(override)
    if forced is not None:
        require_judge(config.triage, forced, "--triage")
    scope = Scope(
        paths=resolve_paths(list(args.paths), config.root),
        changed=None if args.diff is None else changed_lines(config.root, args.diff),
    )
    collected = collect(prepare(config), scope, config.root)
    kept = [candidate for candidate in collected.candidates if in_scope(candidate, scope)]
    findings, dropped = apply_rules(kept, config.rules, config.triage.default, forced)
    host = override == TriageOverride.HOST
    triage_error = ""
    if not host:
        triage = replace(config.triage, max_calls=args.max_calls or config.triage.max_calls)
        findings, triage_error = _triage(findings, replace(config, triage=triage), args)
    errors = [*collected.errors, *([f"triage: {triage_error}"] if triage_error else [])]
    summary = Summary(
        findings=findings,
        dropped_without_prompt=dropped,
        out_of_scope=len(collected.candidates) - len(kept),
        skipped_sources=collected.skipped,
        errors=errors,
    )
    output_format = OutputFormat(args.output_format)
    _ = sys.stdout.write(_render(summary, config.context, output_format, host=host))
    for error in errors:
        _ = sys.stderr.write(f"codejury: {error}\n")
    if errors:
        return EXIT_ERROR
    return EXIT_VIOLATIONS if _blocking(findings, FailOn(args.fail_on)) else EXIT_OK


def _forced_level(override: TriageOverride | None) -> TriageLevel | None:
    match override:
        case None | TriageOverride.HOST:
            return None
        case TriageOverride.NONE:
            return TriageLevel.NONE
        case TriageOverride.ONE_SHOT:
            return TriageLevel.ONE_SHOT
        case TriageOverride.AGENT_SESSION:
            return TriageLevel.AGENT_SESSION
        case _:
            assert_never(override)


def _render(summary: Summary, context: str, output_format: OutputFormat, *, host: bool) -> str:
    if host:
        return render_host(host_instructions(context), host_batches(summary.findings), summary)
    match output_format:
        case OutputFormat.JSON:
            return render_json(summary)
        case OutputFormat.TEXT:
            return render_text(summary)
        case _:
            assert_never(output_format)


def _triage(findings: list[Finding], config: Config, args: ScanArgs) -> tuple[list[Finding], str]:
    triage = config.triage
    levels = {f.level for f in findings}
    judge = (
        make_judge(triage.one_shot) if triage.one_shot and TriageLevel.ONE_SHOT in levels else None
    )
    agent = (
        make_agent_judge(triage.agent, config.root)
        if triage.agent and TriageLevel.AGENT_SESSION in levels
        else None
    )
    if judge is None and agent is None:
        return findings, ""
    path = cache_path(config.root)
    stored = load_cache(path)
    result = run(findings, judge, config, {} if args.no_cache else stored, agent=agent)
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
