import json
import subprocess
import sys
from pathlib import Path
from typing import cast

SCRIPT = Path(__file__).parents[1] / ".codejury" / "scripts" / "repeated_strings.py"


def scan(cwd: Path, files: dict[str, str], *args: str) -> list[dict[str, object]]:
    for name, source in files.items():
        path = cwd / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(source, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return cast("list[dict[str, object]]", json.loads(result.stdout))


def test_repeated_literal_reports_every_occurrence(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'A = "closed"\nB = "closed"\n',
        "src/codejury/state.py": 'C = "closed"\n',
    }
    candidates = scan(tmp_path, files, *files)
    assert [(c["path"], c["start_line"]) for c in candidates] == [
        ("src/codejury/model.py", 1),
        ("src/codejury/model.py", 2),
        ("src/codejury/state.py", 1),
    ]
    assert {c["rule_id"] for c in candidates} == {"repeated-string"}
    assert {c["severity"] for c in candidates} == {"warning"}
    first = cast("str", candidates[0]["message"])
    assert "src/codejury/model.py:2" in first
    assert "src/codejury/state.py:1" in first
    assert "src/codejury/model.py:1" not in first


def test_docstrings_fstring_parts_and_punctuation_are_ignored(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": (
            '"""module docstring"""\n'
            "\n"
            "\n"
            "def f():\n"
            '    """func docstring"""\n'
            '    x = f"prefix-{1}"\n'
            '    y = "---"\n'
        ),
        "src/codejury/state.py": (
            '"""module docstring"""\n'
            "\n"
            "\n"
            "def f():\n"
            '    """func docstring"""\n'
            '    z = f"prefix-{2}"\n'
            '    w = "---"\n'
        ),
    }
    candidates = scan(tmp_path, files, *files)
    assert candidates == []


def test_single_occurrence_produces_no_candidate(tmp_path: Path) -> None:
    files = {"src/codejury/model.py": 'A = "only-once"\n'}
    candidates = scan(tmp_path, files, *files)
    assert candidates == []


def test_only_the_requested_files_get_candidates(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'A = "closed"\n',
        "src/codejury/state.py": 'B = "closed"\n',
    }
    candidates = scan(tmp_path, files, "src/codejury/model.py")
    assert [c["path"] for c in candidates] == ["src/codejury/model.py"]


def test_without_arguments_scans_the_package(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'A = "closed"\n',
        "src/codejury/state.py": 'B = "closed"\n',
    }
    candidates = scan(tmp_path, files)
    assert {c["path"] for c in candidates} == {"src/codejury/model.py", "src/codejury/state.py"}
