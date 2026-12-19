import re
from pathlib import Path

import pytest

from hybrid_check.model import (
    Candidate,
    CandidateError,
    candidate_from_dict,
    normalize_path,
    severity_or_none,
)

ROOT = Path("/repo")


def test_minimal_record_gets_defaults() -> None:
    record = {"rule_id": "r1", "path": "src/a.py", "start_line": 3}
    assert candidate_from_dict(record, source="tool", root=ROOT) == Candidate(
        source="tool", rule_id="r1", path="src/a.py", start_line=3, end_line=3, message=""
    )


def test_full_record() -> None:
    record = {
        "rule_id": "r1",
        "path": "/repo/src/a.py",
        "start_line": 3,
        "end_line": 9,
        "message": "m",
        "prompt": "q?",
        "severity": "error",
    }
    assert candidate_from_dict(record, source="tool", root=ROOT) == Candidate(
        source="tool",
        rule_id="r1",
        path="src/a.py",
        start_line=3,
        end_line=9,
        message="m",
        prompt="q?",
        severity="error",
    )


def test_empty_prompt_means_no_prompt() -> None:
    record = {"rule_id": "r", "path": "a.py", "start_line": 1, "prompt": ""}
    assert candidate_from_dict(record, source="t", root=ROOT).prompt is None


@pytest.mark.parametrize(
    ("record", "error"),
    [
        ("nope", "expected an object, got str"),
        ({"rule_id": "r", "path": "a.py", "start_line": 1, "promt": "q"}, "unknown field(s) promt"),
        ({"path": "a.py", "start_line": 1}, "rule_id: expected a non-empty string"),
        ({"rule_id": "", "path": "a.py", "start_line": 1}, "rule_id: expected a non-empty string"),
        ({"rule_id": "r", "start_line": 1}, "path: expected a non-empty string"),
        ({"rule_id": "r", "path": "a.py"}, "start_line: expected a positive integer, got None"),
        ({"rule_id": "r", "path": "a.py", "start_line": 0}, "expected a positive integer, got 0"),
        ({"rule_id": "r", "path": "a.py", "start_line": True}, "got True"),
        ({"rule_id": "r", "path": "a.py", "start_line": "3"}, "got '3'"),
        (
            {"rule_id": "r", "path": "a.py", "start_line": 5, "end_line": 4},
            "end_line 4 is before start_line 5",
        ),
        (
            {"rule_id": "r", "path": "a.py", "start_line": 1, "message": 3},
            "message: expected a string",
        ),
        (
            {"rule_id": "r", "path": "a.py", "start_line": 1, "severity": "fatal"},
            "severity: expected one of error, warning, info, got 'fatal'",
        ),
    ],
)
def test_invalid_records_name_the_problem(record: object, error: str) -> None:
    with pytest.raises(CandidateError, match=re.escape(error)):
        _ = candidate_from_dict(record, source="t", root=ROOT)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("src/a.py", "src/a.py"),
        ("./src/a.py", "src/a.py"),
        ("/repo/src/a.py", "src/a.py"),
        ("file:///repo/my%20dir/a.py", "my dir/a.py"),
        ("/elsewhere/a.py", "/elsewhere/a.py"),
    ],
)
def test_normalize_path(raw: str, expected: str) -> None:
    assert normalize_path(raw, ROOT) == expected


def test_severity_or_none() -> None:
    assert severity_or_none("info") == "info"
    assert severity_or_none("INFO") is None


def test_unknown_fields_message_lists_what_is_allowed() -> None:
    record = {"rule_id": "r", "path": "a.py", "start_line": 1, "b": 1, "a": 2}
    with pytest.raises(CandidateError) as error:
        _ = candidate_from_dict(record, source="t", root=ROOT)
    assert str(error.value) == (
        "unknown field(s) a, b; allowed: end_line, message, path, prompt, rule_id, "
        "severity, start_line"
    )
