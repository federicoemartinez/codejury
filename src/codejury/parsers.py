import json
from collections.abc import Callable
from typing import cast

from codejury.model import Severity

type Parser = Callable[[str], object]
type Record = dict[str, object]

_ESLINT_ERROR = 2
_SEVERITY_WORDS: dict[str, Severity] = {
    "critical": Severity.ERROR,
    "error": Severity.ERROR,
    "high": Severity.ERROR,
    "medium": Severity.WARNING,
    "warning": Severity.WARNING,
    "info": Severity.INFO,
    "low": Severity.INFO,
    "note": Severity.INFO,
}


def parse_hc_json(stdout: str) -> object:
    return _json(stdout)


def parse_opengrep(stdout: str) -> list[Record]:
    report = _object(_json(stdout))
    errors = [
        error
        for error in _array(report.get("errors", []))
        if _object(error).get("level") == "error"
    ]
    if errors:
        first = _object(errors[0])
        msg = f"opengrep reported {len(errors)} error(s), first: {first.get('message')}"
        raise ValueError(msg)
    records: list[Record] = []
    for item in _array(report.get("results")):
        result = _object(item)
        extra = _object(result.get("extra", {}))
        record: Record = {
            # opengrep prefixes ids with the rule file's directory: "codejury.rules.<id>"
            "rule_id": _string(result.get("check_id")).rsplit(".", 1)[-1],
            "path": result.get("path"),
            "start_line": _object(result.get("start")).get("line"),
            "end_line": _object(result.get("end")).get("line"),
            "message": extra.get("message"),
        }
        prompt = _object(extra.get("metadata", {})).get("triage")
        if prompt is not None:
            record["prompt"] = prompt
        _add_severity(record, extra.get("severity"))
        records.append(record)
    return records


def parse_sarif(stdout: str) -> list[Record]:
    log = _object(_json(stdout))
    records: list[Record] = []
    for run in _array(log.get("runs")):
        for invocation in _array(_object(run).get("invocations", [])):
            _check_invocation(_object(invocation))
        for item in _array(_object(run).get("results", [])):
            result = _object(item)
            locations = _array(result.get("locations"))
            if not locations:
                msg = f"result {result.get('ruleId')!r} has no location"
                raise ValueError(msg)
            physical = _object(_object(locations[0]).get("physicalLocation"))
            region = _object(physical.get("region", {}))
            start = region.get("startLine", 1)
            record: Record = {
                "rule_id": result.get("ruleId") or _object(result.get("rule")).get("id"),
                "path": _object(physical.get("artifactLocation")).get("uri"),
                "start_line": start,
                "end_line": region.get("endLine", start),
                "message": _object(result.get("message", {})).get("text"),
            }
            _add_severity(record, result.get("level"))
            records.append(record)
    return records


def _check_invocation(invocation: dict[str, object]) -> None:
    # opengrep reports an invalid rule here and still sets executionSuccessful to true
    for key in ("toolExecutionNotifications", "toolConfigurationNotifications"):
        for item in _array(invocation.get(key, [])):
            notification = _object(item)
            if notification.get("level") == "error":
                text = _object(notification.get("message", {})).get("text")
                msg = f"tool reported an error: {text}"
                raise ValueError(msg)
    if invocation.get("executionSuccessful") is False:
        msg = "tool reported an unsuccessful run"
        raise ValueError(msg)


def parse_phpstan(stdout: str) -> list[Record]:
    report = _object(_json(stdout))
    general = _array(report.get("errors", []))
    if general:
        msg = f"phpstan reported {len(general)} error(s), first: {general[0]}"
        raise ValueError(msg)
    raw_files = report.get("files", {})
    # PHP encodes an empty map as [], which is what phpstan prints when there are no errors
    files: dict[str, object] = {} if raw_files == [] else _object(raw_files)
    records: list[Record] = []
    for path, entry in files.items():
        for item in _array(_object(entry).get("messages")):
            message = _object(item)
            records.append(
                {
                    "rule_id": message.get("identifier") or "phpstan",
                    "path": path,
                    "start_line": message.get("line") or 1,
                    "message": message.get("message"),
                }
            )
    return records


def parse_eslint(stdout: str) -> list[Record]:
    records: list[Record] = []
    for item in _array(_json(stdout)):
        file = _object(item)
        for entry in _array(file.get("messages", [])):
            message = _object(entry)
            line = message.get("line") or 1
            records.append(
                {
                    "rule_id": message.get("ruleId") or "eslint-fatal",
                    "path": file.get("filePath"),
                    "start_line": line,
                    "end_line": message.get("endLine") or line,
                    "message": message.get("message"),
                    "severity": Severity.ERROR
                    if message.get("severity") == _ESLINT_ERROR
                    else Severity.WARNING,
                }
            )
    return records


PARSERS: dict[str, Parser] = {
    "hc-json": parse_hc_json,
    "opengrep-json": parse_opengrep,
    "sarif": parse_sarif,
    "phpstan-json": parse_phpstan,
    "eslint-json": parse_eslint,
}


def _add_severity(record: Record, word: object) -> None:
    severity = _SEVERITY_WORDS.get(word.lower()) if isinstance(word, str) else None
    if severity is not None:
        record["severity"] = severity


def _json(text: str) -> object:
    return cast("object", json.loads(text))


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        msg = f"expected a JSON object, got {type(value).__name__}"
        raise TypeError(msg)
    return cast("dict[str, object]", value)


def _array(value: object) -> list[object]:
    if not isinstance(value, list):
        msg = f"expected a JSON array, got {type(value).__name__}"
        raise TypeError(msg)
    return cast("list[object]", value)


def _string(value: object) -> str:
    if not isinstance(value, str):
        msg = f"expected a string, got {type(value).__name__}"
        raise TypeError(msg)
    return value
