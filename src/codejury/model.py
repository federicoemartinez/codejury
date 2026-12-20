from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast
from urllib.parse import unquote, urlparse

type Severity = Literal["error", "warning", "info"]
type Status = Literal["violation", "ok", "uncertain", "untriaged", "dismissed"]
type Verdict = Literal["violation", "ok", "uncertain"]

SEVERITIES: tuple[Severity, ...] = ("error", "warning", "info")
STATUSES: tuple[Status, ...] = ("violation", "uncertain", "untriaged", "ok", "dismissed")
VERDICTS: tuple[Verdict, ...] = ("violation", "ok", "uncertain")
_FIELDS = frozenset({"rule_id", "path", "start_line", "end_line", "message", "prompt", "severity"})


class CandidateError(ValueError):
    pass


@dataclass(frozen=True)
class Candidate:
    source: str
    rule_id: str
    path: str
    start_line: int
    end_line: int
    message: str
    prompt: str | None = None
    severity: Severity | None = None


@dataclass(frozen=True)
class Finding:
    candidate: Candidate
    prompt: str
    severity: Severity
    status: Status
    reason: str


def severity_or_none(value: str) -> Severity | None:
    for severity in SEVERITIES:
        if severity == value:
            return severity
    return None


def verdict_or_none(value: object) -> Verdict | None:
    for verdict in VERDICTS:
        if verdict == value:
            return verdict
    return None


def normalize_path(raw: str, root: Path) -> str:
    if raw.startswith("file://"):
        raw = unquote(urlparse(raw).path)
    path = Path(raw)
    if path.is_absolute() and path.is_relative_to(root):
        path = path.relative_to(root)
    return path.as_posix()


def candidate_from_dict(record: object, *, source: str, root: Path) -> Candidate:
    if not isinstance(record, dict):
        msg = f"expected an object, got {type(record).__name__}"
        raise CandidateError(msg)
    fields = cast("dict[str, object]", record)
    unknown = sorted(set(fields) - _FIELDS)
    if unknown:
        msg = f"unknown field(s) {', '.join(unknown)}; allowed: {', '.join(sorted(_FIELDS))}"
        raise CandidateError(msg)
    start = _line(fields, "start_line", None)
    end = _line(fields, "end_line", start)
    if end < start:
        msg = f"end_line {end} is before start_line {start}"
        raise CandidateError(msg)
    severity = _text(fields, "severity", required=False)
    if severity and severity_or_none(severity) is None:
        msg = f"severity: expected one of {', '.join(SEVERITIES)}, got {severity!r}"
        raise CandidateError(msg)
    return Candidate(
        source=source,
        rule_id=_text(fields, "rule_id", required=True),
        path=normalize_path(_text(fields, "path", required=True), root),
        start_line=start,
        end_line=end,
        message=_text(fields, "message", required=False),
        prompt=_text(fields, "prompt", required=False) or None,
        severity=severity_or_none(severity),
    )


def _text(fields: dict[str, object], name: str, *, required: bool) -> str:
    value = fields.get(name)
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value):
        expected = "a non-empty string" if required else "a string"
        msg = f"{name}: expected {expected}"
        raise CandidateError(msg)
    return value


def _line(fields: dict[str, object], name: str, default: int | None) -> int:
    value = fields.get(name)
    if value is None and default is not None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        msg = f"{name}: expected a positive integer, got {value!r}"
        raise CandidateError(msg)
    return value
