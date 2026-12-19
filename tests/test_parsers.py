import json
import re
from pathlib import Path

import pytest

from hybrid_check.parsers import PARSERS

FIXTURES = Path(__file__).parent / "fixtures"


def parse(fmt: str, fixture: str) -> object:
    return PARSERS[fmt]((FIXTURES / fixture).read_text(encoding="utf-8"))


def test_opengrep_strips_path_prefix_and_reads_metadata() -> None:
    assert parse("opengrep-json", "opengrep.json") == [
        {
            "rule_id": "no-silent-drop",
            "path": "src/a.py",
            "start_line": 2,
            "end_line": 4,
            "message": "Candidates or findings are filtered here",
            "prompt": "Is a candidate dropped silently?",
            "severity": "warning",
        },
        {
            "rule_id": "plain-rule",
            "path": "src/b.py",
            "start_line": 7,
            "end_line": 7,
            "message": "no metadata",
            "severity": "error",
        },
    ]


def test_opengrep_errors_fail_even_with_exit_code_zero() -> None:
    expected = "opengrep reported 1 error(s), first: Invalid rule schema: missing languages"
    with pytest.raises(ValueError, match=f"^{re.escape(expected)}$"):
        _ = parse("opengrep-json", "opengrep-invalid-rule.json")


def test_sarif() -> None:
    assert parse("sarif", "ruff.sarif") == [
        {
            "rule_id": "C901",
            "path": "file:///repo/src/a.py",
            "start_line": 4,
            "end_line": 9,
            "message": "`f` is too complex (7 > 6)",
            "severity": "error",
        },
        {
            "rule_id": "X1",
            "path": "src/b.py",
            "start_line": 2,
            "end_line": 2,
            "message": "no end line",
            "severity": "info",
        },
    ]


def test_sarif_result_without_location_is_an_error() -> None:
    log: dict[str, object] = {
        "runs": [{"results": [{"ruleId": "R", "locations": [], "message": {"text": "m"}}]}]
    }
    with pytest.raises(ValueError, match="'R' has no location"):
        _ = PARSERS["sarif"](json.dumps(log))


@pytest.mark.parametrize(
    ("invocation", "error"),
    [
        (
            {
                "executionSuccessful": True,
                "toolExecutionNotifications": [
                    {"level": "warning", "message": {"text": "skipped a file"}},
                    {"level": "error", "message": {"text": "Invalid rule schema"}},
                ],
            },
            "tool reported an error: Invalid rule schema",
        ),
        (
            {"toolConfigurationNotifications": [{"level": "error", "message": {"text": "bad"}}]},
            "tool reported an error: bad",
        ),
        ({"executionSuccessful": False}, "tool reported an unsuccessful run"),
    ],
)
def test_sarif_tool_failures_are_errors(invocation: dict[str, object], error: str) -> None:
    log = {"runs": [{"invocations": [invocation], "results": []}]}
    with pytest.raises(ValueError, match=f"^{re.escape(error)}$"):
        _ = PARSERS["sarif"](json.dumps(log))


def test_sarif_successful_invocation() -> None:
    log = {"runs": [{"invocations": [{"executionSuccessful": True}], "results": []}]}
    assert PARSERS["sarif"](json.dumps(log)) == []


def test_phpstan() -> None:
    assert parse("phpstan-json", "phpstan.json") == [
        {
            "rule_id": "app.handlerScalars",
            "path": "/repo/src/Handler.php",
            "start_line": 12,
            "message": "Parameter $cmd has object type.",
        },
        {
            "rule_id": "phpstan",
            "path": "/repo/src/Handler.php",
            "start_line": 1,
            "message": "File-level problem.",
        },
    ]


def test_phpstan_empty_files_array_means_no_findings() -> None:
    assert parse("phpstan-json", "phpstan-clean.json") == []


def test_phpstan_general_errors_fail() -> None:
    report = {"files": [], "errors": ["Config not found"]}
    with pytest.raises(ValueError, match="phpstan reported 1 error"):
        _ = PARSERS["phpstan-json"](json.dumps(report))


def test_eslint() -> None:
    assert parse("eslint-json", "eslint.json") == [
        {
            "rule_id": "no-restricted-syntax",
            "path": "/repo/web/a.js",
            "start_line": 3,
            "end_line": 5,
            "message": "Banned",
            "severity": "error",
        },
        {
            "rule_id": "max-depth",
            "path": "/repo/web/a.js",
            "start_line": 8,
            "end_line": 8,
            "message": "Too deep",
            "severity": "warning",
        },
        {
            "rule_id": "eslint-fatal",
            "path": "/repo/web/a.js",
            "start_line": 1,
            "end_line": 1,
            "message": "Parsing error",
            "severity": "error",
        },
    ]


def test_hc_json_is_passed_through() -> None:
    assert PARSERS["hc-json"]('[{"rule_id": "r"}]') == [{"rule_id": "r"}]


@pytest.mark.parametrize(
    ("fmt", "text", "error"),
    [
        ("opengrep-json", "[]", "expected a JSON object, got list"),
        ("opengrep-json", '{"results": {}}', "expected a JSON array, got dict"),
        ("opengrep-json", '{"results": [{"check_id": 3}]}', "expected a string, got int"),
        ("sarif", "{}", "expected a JSON array, got NoneType"),
        ("eslint-json", "{}", "expected a JSON array, got dict"),
        ("hc-json", "not json", "Expecting value"),
    ],
)
def test_unexpected_shapes_raise(fmt: str, text: str, error: str) -> None:
    with pytest.raises((TypeError, ValueError), match=error):
        _ = PARSERS[fmt](text)


@pytest.mark.parametrize(
    ("fmt", "text", "expected"),
    [
        (
            "opengrep-json",
            (
                '{"results": [{"check_id": "r", "path": "a", '
                '"start": {"line": 1}, "end": {"line": 2}}]}'
            ),
            [{"rule_id": "r", "path": "a", "start_line": 1, "end_line": 2, "message": None}],
        ),
        (
            "sarif",
            (
                '{"runs": [{}, {"results": [{"ruleId": "R", "locations": '
                '[{"physicalLocation": {"artifactLocation": {"uri": "a"}}}]}]}]}'
            ),
            [{"rule_id": "R", "path": "a", "start_line": 1, "end_line": 1, "message": None}],
        ),
        ("phpstan-json", "{}", []),
        ("eslint-json", '[{"filePath": "a"}]', []),
    ],
)
def test_optional_keys_may_be_missing(fmt: str, text: str, expected: object) -> None:
    assert PARSERS[fmt](text) == expected
