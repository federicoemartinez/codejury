import json
import shlex
import sys
from pathlib import Path
from typing import cast

import pytest
from gitrepo import commit

from codejury.cli import main
from codejury.state import cache_path, load_cache

TOOL = """\
import json
print(json.dumps([
    {"rule_id": "r", "path": "a.py", "start_line": 2, "prompt": "q?"},
    {"rule_id": "r", "path": "a.py", "start_line": 5, "prompt": "q?"},
    {"rule_id": "no-prompt", "path": "a.py", "start_line": 2},
]))
"""


def project(repo: Path, extra_source: str = "") -> str:
    _ = (repo / "tool.py").write_text(TOOL, encoding="utf-8")
    config = (
        "sources:\n"
        f"  fake: {{cmd: '{shlex.quote(sys.executable)} tool.py {{files}}', format: hc-json}}\n"
        f"{extra_source}"
    )
    return commit(repo, {".codejury.yml": config, "a.py": "1\n2\n3\n4\n5\n"})


def parse(out: str) -> tuple[list[dict[str, object]], dict[str, object]]:
    payload = cast("dict[str, object]", json.loads(out))
    findings = cast("list[dict[str, object]]", payload["findings"])
    return findings, cast("dict[str, object]", payload["summary"])


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        _ = main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == "codejury 0.1.0\n"


def test_scan_whole_project_as_text(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = project(repo)
    monkeypatch.chdir(repo)
    assert main(["scan"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("a.py\n  2-2  untriaged  warning  fake/r")
    assert out.endswith("2 findings: 2 untriaged; dropped without prompt: fake:no-prompt (1)\n")


def test_scan_diff_from_another_directory(
    repo: Path, tmp_path_factory: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    base = project(repo, "  php: {cmd: never-run, format: sarif, include: ['*.php']}\n")
    _ = commit(repo, {"a.py": "1\n2\n3\n4\nFIVE\n"})
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    argv = ["scan", "--config", str(repo / ".codejury.yml"), "--diff", base, "--format", "json"]
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(elsewhere)
        assert main(argv) == 0
    findings, summary = parse(capsys.readouterr().out)
    assert [f["start_line"] for f in findings] == [5]
    assert summary == {
        "counts": {"untriaged": 1},
        "out_of_scope": 2,
        "dropped_without_prompt": {},
        "skipped_sources": ["php"],
        "errors": [],
    }


def test_scan_paths(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = project(repo)
    (repo / "other").mkdir()
    monkeypatch.chdir(repo)
    assert main(["scan", "other", "--format", "json"]) == 0
    assert parse(capsys.readouterr().out)[1]["out_of_scope"] == 3


def test_source_error_still_reports(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = project(repo, "  broken: {cmd: no-such-tool-xyz, format: sarif}\n")
    monkeypatch.chdir(repo)
    assert main(["scan"]) == 2
    captured = capsys.readouterr()
    assert captured.out.endswith("; 1 source error(s)\n")
    assert captured.err.startswith("codejury: broken: cannot run no-such-tool-xyz")


def test_config_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["scan", "--config", str(tmp_path / "nope.yml")]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("codejury: cannot read config")


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["scan", "--format", "xml"],
        ["scan", "--triage", "bogus"],
        ["scan", "--triage", "command"],
        ["scan", "--fail-on", "bogus"],
    ],
)
def test_usage_errors(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        _ = main(argv)
    assert exit_info.value.code == 2
    assert "usage: codejury" in capsys.readouterr().err


FAKE_LLM = Path(__file__).parent / "fake_llm.py"


def judged_project(repo: Path, verdict: str, severity: str = "error", rule_extra: str = "") -> None:
    llm = f"{shlex.quote(sys.executable)} {shlex.quote(str(FAKE_LLM))} {verdict}"
    _ = project(repo)
    config = (repo / ".codejury.yml").read_text(encoding="utf-8")
    config += (
        "rules:\n"
        "  strict: {match: {source: fake, id: r}, prompt: q, "
        f"severity: {severity}{rule_extra}}}\n"
    )
    config += f"triage: {{default: one-shot, one-shot: {{backend: command, command: '{llm}'}}}}\n"
    _ = commit(repo, {".codejury.yml": config})


def test_violations_block_with_exit_1(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    judged_project(repo, "violation")
    monkeypatch.chdir(repo)
    assert main(["scan"]) == 1
    assert "violation  error  fake/r" in capsys.readouterr().out
    assert main(["scan", "--fail-on", "never"]) == 0


def test_fail_on_threshold(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    judged_project(repo, "violation", severity="warning")
    monkeypatch.chdir(repo)
    assert main(["scan"]) == 0
    assert main(["scan", "--fail-on", "warning"]) == 1


def test_a_source_error_wins_over_a_blocking_violation(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    llm = f"{shlex.quote(sys.executable)} {shlex.quote(str(FAKE_LLM))} violation"
    _ = project(repo, "  broken: {cmd: no-such-tool-xyz, format: sarif}\n")
    config = (repo / ".codejury.yml").read_text(encoding="utf-8")
    config += "rules:\n  strict: {match: {source: fake, id: r}, prompt: q, severity: error}\n"
    config += f"triage: {{default: one-shot, one-shot: {{backend: command, command: '{llm}'}}}}\n"
    _ = commit(repo, {".codejury.yml": config})
    monkeypatch.chdir(repo)
    assert main(["scan"]) == 2
    assert "violation  error  fake/r" in capsys.readouterr().out


def test_cache_avoids_a_second_call(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log = repo / "calls.log"
    judged_project(repo, f"ok {shlex.quote(str(log))}")
    monkeypatch.chdir(repo)
    assert main(["scan"]) == 0
    assert main(["scan"]) == 0
    assert log.read_text(encoding="utf-8").splitlines() == ["ok"]
    assert main(["scan", "--no-cache"]) == 0
    assert log.read_text(encoding="utf-8").splitlines() == ["ok", "ok"]


def test_backend_failure_exits_2(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    judged_project(repo, "fail")
    monkeypatch.chdir(repo)
    assert main(["scan"]) == 2
    assert "exited with 3: quota exceeded" in capsys.readouterr().err


FLAKY_LLM = """\
import json
import re
import sys

text = sys.stdin.read()
if "b.py" in text:
    sys.stderr.write("down\\n")
    raise SystemExit(3)
ids = re.findall(r"id: (f\\d+)", text)
verdicts = [{"id": i, "reason": "ok", "verdict": "ok", "missing": ""} for i in ids]
print(json.dumps({"verdicts": verdicts}))
"""


def test_backend_error_reports_partial_results_and_exits_2(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    llm = f"{shlex.quote(sys.executable)} flaky_llm.py"
    _ = (repo / "tool.py").write_text(TWO_FILES_TOOL, encoding="utf-8")
    config = (
        "sources:\n"
        f"  fake: {{cmd: '{shlex.quote(sys.executable)} tool.py {{files}}', format: hc-json}}\n"
        "triage: {default: one-shot, concurrency: 1, "
        f"one-shot: {{backend: command, command: '{llm}'}}}}\n"
    )
    _ = commit(
        repo, {".codejury.yml": config, "flaky_llm.py": FLAKY_LLM, "a.py": "1\n", "b.py": "1\n"}
    )
    monkeypatch.chdir(repo)
    assert main(["scan", "--format", "json"]) == 2
    captured = capsys.readouterr()
    findings, summary = parse(captured.out)
    statuses = {cast("str", f["path"]): cast("str", f["status"]) for f in findings}
    reasons = {cast("str", f["path"]): cast("str", f["reason"]) for f in findings}
    assert statuses == {"a.py": "ok", "b.py": "untriaged"}
    assert "backend error" in reasons["b.py"]
    errors = cast("list[str]", summary["errors"])
    assert errors
    assert "triage: " in errors[0]
    assert captured.err.startswith("codejury: triage: ")
    assert "exited with 3: down" in captured.err
    assert load_cache(cache_path(repo))  # the a.py verdict was still saved


def test_every_triage_call_failing_warns_without_changing_the_exit_code(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    judged_project(repo, "garbage")
    monkeypatch.chdir(repo)
    assert main(["scan"]) == 0
    err = capsys.readouterr().err
    assert err == "codejury: every triage call failed; findings stay untriaged\n"


def test_triage_override_and_budget(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    judged_project(repo, "violation")
    monkeypatch.chdir(repo)
    assert main(["scan", "--triage", "none"]) == 0
    _ = capsys.readouterr()
    # both findings live in one file, so they fit in the single allowed call
    assert main(["scan", "--max-calls", "1", "--no-cache"]) == 1


def test_a_forced_level_needs_its_block(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = project(repo)
    monkeypatch.chdir(repo)
    assert main(["scan", "--triage", "one-shot"]) == 2
    assert "--triage: one-shot needs a triage.one-shot block" in capsys.readouterr().err


def test_max_calls_must_be_positive(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        _ = main(["scan", "--max-calls", "0"])
    err = capsys.readouterr().err
    assert "--max-calls" in err
    assert err.endswith("argument --max-calls: must be at least 1\n")


TWO_FILES_TOOL = """\
import json
print(json.dumps([
    {"rule_id": "r", "path": "a.py", "start_line": 1, "prompt": "q?", "severity": "error"},
    {"rule_id": "r", "path": "b.py", "start_line": 1, "prompt": "q?", "severity": "warning"},
]))
"""


def host_project(repo: Path) -> None:
    _ = project(repo)
    config = (repo / ".codejury.yml").read_text(encoding="utf-8")
    config += "rules:\n  strict: {match: {source: fake, id: r}, prompt: q, severity: error}\n"
    _ = commit(repo, {".codejury.yml": config})


def test_host_mode_prints_json_regardless_of_format(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    host_project(repo)
    monkeypatch.chdir(repo)
    assert main(["scan", "--triage", "host", "--format", "text"]) == 0
    payload = cast("dict[str, object]", json.loads(capsys.readouterr().out))
    assert "Read each file yourself" in cast("str", payload["instructions"])
    assert payload["batches"] == [
        {
            "path": "a.py",
            "candidates": [
                {
                    "id": "f1",
                    "rule": "fake/r",
                    "lines": [2, 2],
                    "severity": "error",
                    "message": "",
                    "question": "q",
                },
                {
                    "id": "f2",
                    "rule": "fake/r",
                    "lines": [5, 5],
                    "severity": "error",
                    "message": "",
                    "question": "q",
                },
            ],
        }
    ]
    assert payload["summary"] == {
        "counts": {"untriaged": 2},
        "out_of_scope": 0,
        "dropped_without_prompt": {"fake:no-prompt": 1},
        "skipped_sources": [],
        "errors": [],
    }
    assert not cache_path(repo).exists()


def test_host_override_skips_the_configured_backend_and_the_cache(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    judged_project(repo, "fail")  # a command that would exit 2 if it were ever called
    monkeypatch.chdir(repo)
    assert main(["scan", "--triage", "host"]) == 0
    assert not cache_path(repo).exists()


def test_host_mode_exits_2_on_source_errors(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = project(repo, "  broken: {cmd: no-such-tool-xyz, format: sarif}\n")
    monkeypatch.chdir(repo)
    assert main(["scan", "--triage", "host"]) == 2
    payload = cast("dict[str, object]", json.loads(capsys.readouterr().out))
    assert cast("dict[str, object]", payload["summary"])["errors"] != []


def test_max_calls_limits_how_many_file_batches_are_judged(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    llm = f"{shlex.quote(sys.executable)} {shlex.quote(str(FAKE_LLM))} violation"
    _ = (repo / "tool.py").write_text(TWO_FILES_TOOL, encoding="utf-8")
    config = (
        "sources:\n"
        f"  fake: {{cmd: '{shlex.quote(sys.executable)} tool.py {{files}}', format: hc-json}}\n"
        f"triage: {{default: one-shot, one-shot: {{backend: command, command: '{llm}'}}}}\n"
    )
    _ = commit(repo, {".codejury.yml": config, "a.py": "1\n", "b.py": "1\n"})
    monkeypatch.chdir(repo)
    assert main(["scan", "--max-calls", "1", "--format", "json"]) == 1
    findings, _ = parse(capsys.readouterr().out)
    statuses = {cast("str", f["path"]): cast("str", f["status"]) for f in findings}
    reasons = {cast("str", f["path"]): cast("str", f["reason"]) for f in findings}
    assert statuses == {"a.py": "violation", "b.py": "untriaged"}
    assert reasons["b.py"] == "budget exhausted"


def test_a_rule_can_opt_out_of_triage(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    judged_project(repo, "violation", rule_extra=", triage: none")
    monkeypatch.chdir(repo)
    assert main(["scan"]) == 0
    assert "untriaged  error  fake/r" in capsys.readouterr().out


def test_triage_override_forces_one_shot_over_the_default(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    judged_project(repo, "violation", rule_extra=", triage: none")
    monkeypatch.chdir(repo)
    assert main(["scan", "--triage", "one-shot"]) == 1


def test_forcing_agent_session_needs_its_block(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = project(repo)
    monkeypatch.chdir(repo)
    assert main(["scan", "--triage", "agent-session"]) == 2
    assert "agent-session needs a triage.agent-session block" in capsys.readouterr().err


FAKE_AGENT = Path(__file__).parent / "fake_agent.py"


def agent_project(repo: Path, mode: str, extra: str = "") -> None:
    agent = f"{shlex.quote(sys.executable)} {shlex.quote(str(FAKE_AGENT))} {mode}"
    _ = project(repo)
    config = (repo / ".codejury.yml").read_text(encoding="utf-8")
    config += (
        "rules:\n"
        "  strict: {match: {source: fake, id: r}, prompt: q, severity: error,"
        " triage: agent-session}\n"
    )
    config += f"triage: {{agent-session: {{command: '{agent}'{extra}}}}}\n"
    _ = commit(repo, {".codejury.yml": config})


def test_agent_session_runs_in_the_project_root(
    repo: Path, tmp_path_factory: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    agent_project(repo, "violation")
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(elsewhere)
        assert main(["scan", "--config", str(repo / ".codejury.yml"), "--format", "json"]) == 1
    findings, _ = parse(capsys.readouterr().out)
    assert {(f["status"], f["reason"], f["triage"]) for f in findings} == {
        ("violation", str(repo), "agent-session")
    }


def test_agent_timeout_leaves_candidates_untriaged_without_failing(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    agent_project(repo, "sleep", extra=", timeout: 1")
    monkeypatch.chdir(repo)
    assert main(["scan", "--format", "json"]) == 0
    findings, summary = parse(capsys.readouterr().out)
    assert {(f["status"], f["reason"]) for f in findings} == {
        ("untriaged", "agent timed out after 1s")
    }
    assert summary["errors"] == []


def test_a_failing_agent_leaves_candidates_untriaged_without_failing(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    agent_project(repo, "fail")
    monkeypatch.chdir(repo)
    assert main(["scan", "--format", "json"]) == 0
    captured = capsys.readouterr()
    findings, _ = parse(captured.out)
    assert {f["status"] for f in findings} == {"untriaged"}
    assert all("exited with 1: budget limit reached" in cast("str", f["reason"]) for f in findings)
    assert "every triage call failed" in captured.err


def test_agent_verdicts_are_cached(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    agent_project(repo, "ok")
    monkeypatch.chdir(repo)
    assert main(["scan"]) == 0
    assert load_cache(cache_path(repo))
