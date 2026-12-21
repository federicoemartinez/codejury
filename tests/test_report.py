import json
from collections import Counter
from dataclasses import replace
from typing import cast

from codejury.model import Candidate, Finding, Severity, Status, TriageLevel
from codejury.report import Summary, render_host, render_json, render_text


def finding(path: str, line: int, status: Status) -> Finding:
    candidate = Candidate(
        source="opengrep", rule_id="r", path=path, start_line=line, end_line=line + 1, message="msg"
    )
    return Finding(
        candidate=candidate, prompt="q?", severity=Severity.ERROR, status=status, reason="why"
    )


SUMMARY = Summary(
    findings=[
        finding("b.py", 9, Status.UNTRIAGED),
        finding("b.py", 3, Status.UNTRIAGED),
        finding("a.py", 1, Status.OK),
        finding("c.py", 5, Status.VIOLATION),
    ],
    dropped_without_prompt=Counter({"ruff:F401": 2, "phpstan:x": 1}),
    out_of_scope=4,
    skipped_sources=["eslint", "phpstan"],
    errors=["phpstan: boom"],
)


def test_text_groups_by_file_with_worst_status_first() -> None:
    assert render_text(SUMMARY) == (
        "c.py\n"
        "  5-6  violation  error  opengrep/r  msg\n"
        "      why\n"
        "\n"
        "b.py\n"
        "  3-4  untriaged  error  opengrep/r  msg\n"
        "      why\n"
        "  9-10  untriaged  error  opengrep/r  msg\n"
        "      why\n"
        "\n"
        "a.py\n"
        "  1-2  ok  error  opengrep/r  msg\n"
        "      why\n"
        "\n"
        "4 findings: 1 violation, 2 untriaged, 1 ok; 4 out of scope; "
        "dropped without prompt: phpstan:x (1), ruff:F401 (2); "
        "skipped (no files in scope): eslint, phpstan; 1 source error(s)\n"
    )


def test_files_with_equal_rank_are_sorted_by_path() -> None:
    summary = Summary(
        findings=[finding("z.py", 1, Status.OK), finding("m.py", 1, Status.OK)],
        dropped_without_prompt=Counter(),
        out_of_scope=0,
        skipped_sources=[],
        errors=[],
    )
    assert render_text(summary).splitlines()[0] == "m.py"


def test_text_for_an_empty_run() -> None:
    empty = Summary(
        findings=[], dropped_without_prompt=Counter(), out_of_scope=0, skipped_sources=[], errors=[]
    )
    assert render_text(empty) == "0 findings\n"


def test_json() -> None:
    payload = cast("dict[str, object]", json.loads(render_json(SUMMARY)))
    assert cast("list[object]", payload["findings"])[0] == {
        "source": "opengrep",
        "rule_id": "r",
        "path": "b.py",
        "start_line": 9,
        "end_line": 10,
        "message": "msg",
        "prompt": "q?",
        "severity": "error",
        "triage": "none",
        "status": "untriaged",
        "reason": "why",
    }
    assert payload["summary"] == {
        "counts": {"untriaged": 2, "ok": 1, "violation": 1},
        "out_of_scope": 4,
        "dropped_without_prompt": {"phpstan:x": 1, "ruff:F401": 2},
        "skipped_sources": ["eslint", "phpstan"],
        "errors": ["phpstan: boom"],
    }


def test_render_host_json_layout() -> None:
    empty = Summary(
        findings=[], dropped_without_prompt=Counter(), out_of_scope=0, skipped_sources=[], errors=[]
    )
    assert render_host("Judge carefully, café.", [], empty) == (
        "{\n"
        '  "instructions": "Judge carefully, café.",\n'
        '  "batches": [],\n'
        '  "summary": {\n'
        '    "counts": {},\n'
        '    "out_of_scope": 0,\n'
        '    "dropped_without_prompt": {},\n'
        '    "skipped_sources": [],\n'
        '    "errors": []\n'
        "  }\n"
        "}\n"
    )


def test_render_host_shares_the_same_summary_object_as_render_json() -> None:
    batches: list[dict[str, object]] = [{"path": "a.py", "candidates": [{"id": "f1"}]}]
    payload = cast("dict[str, object]", json.loads(render_host("inst", batches, SUMMARY)))
    assert payload["instructions"] == "inst"
    assert payload["batches"] == batches
    expected_summary = cast("dict[str, object]", json.loads(render_json(SUMMARY)))["summary"]
    assert payload["summary"] == expected_summary


def test_json_layout_for_an_empty_run() -> None:
    summary = Summary(
        findings=[],
        dropped_without_prompt=Counter(),
        out_of_scope=0,
        skipped_sources=["café"],
        errors=[],
    )
    assert render_json(summary) == (
        "{\n"
        '  "findings": [],\n'
        '  "summary": {\n'
        '    "counts": {},\n'
        '    "out_of_scope": 0,\n'
        '    "dropped_without_prompt": {},\n'
        '    "skipped_sources": [\n'
        '      "café"\n'
        "    ],\n"
        '    "errors": []\n'
        "  }\n"
        "}\n"
    )


def test_text_shows_the_level_of_judged_rules() -> None:
    judged = replace(finding("a.py", 1, Status.OK), level=TriageLevel.ONE_SHOT)
    summary = Summary(
        findings=[judged],
        dropped_without_prompt=Counter(),
        out_of_scope=0,
        skipped_sources=[],
        errors=[],
    )
    assert "  1-2  ok  error  opengrep/r (one-shot)  msg\n" in render_text(summary)
    assert '"triage": "one-shot"' in render_json(summary)
