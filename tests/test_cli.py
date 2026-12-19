import json
import shlex
import sys
from pathlib import Path
from typing import cast

import pytest
from gitrepo import commit

from hybrid_check.cli import main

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
    return commit(repo, {".hybrid-check.yml": config, "a.py": "1\n2\n3\n4\n5\n"})


def parse(out: str) -> tuple[list[dict[str, object]], dict[str, object]]:
    payload = cast("dict[str, object]", json.loads(out))
    findings = cast("list[dict[str, object]]", payload["findings"])
    return findings, cast("dict[str, object]", payload["summary"])


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        _ = main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == "hybrid-check 0.1.0\n"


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
    argv = ["scan", "--config", str(repo / ".hybrid-check.yml"), "--diff", base, "--format", "json"]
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
    assert captured.err.startswith("hybrid-check: broken: cannot run no-such-tool-xyz")


def test_config_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["scan", "--config", str(tmp_path / "nope.yml")]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("hybrid-check: cannot read config")


@pytest.mark.parametrize("argv", [[], ["scan", "--format", "xml"]])
def test_usage_errors(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        _ = main(argv)
    assert exit_info.value.code == 2
    assert "usage: hybrid-check" in capsys.readouterr().err
