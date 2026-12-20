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


def test_cast_first_argument_is_ignored(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'from typing import cast\nA = cast("dict[str, object]", {})\n',
        "src/codejury/state.py": 'from typing import cast\nB = cast("dict[str, object]", {})\n',
    }
    candidates = scan(tmp_path, files, *files)
    assert candidates == []


def test_dict_display_keys_are_ignored(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'A = {"rule_id": 1}\n',
        "src/codejury/state.py": 'B = {"rule_id": 2}\n',
    }
    candidates = scan(tmp_path, files, *files)
    assert candidates == []


def test_subscript_keys_are_ignored(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'A = fields["rule_id"]\n',
        "src/codejury/state.py": 'B = fields["rule_id"]\n',
    }
    candidates = scan(tmp_path, files, *files)
    assert candidates == []


def test_get_and_pop_first_argument_is_ignored(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'A = fields.get("rule_id")\n',
        "src/codejury/state.py": 'B = fields.pop("rule_id")\n',
    }
    candidates = scan(tmp_path, files, *files)
    assert candidates == []


def test_keyword_argument_values_are_ignored(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'A = open("a", encoding="utf-8")\n',
        "src/codejury/state.py": 'B = open("b", encoding="utf-8")\n',
    }
    candidates = scan(tmp_path, files, *files)
    assert candidates == []


def test_string_annotations_are_ignored(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'def f(x: "Finding") -> "Finding":\n    return x\n',
        "src/codejury/state.py": 'def g(y: "Finding") -> "Finding":\n    return y\n',
    }
    candidates = scan(tmp_path, files, *files)
    assert candidates == []


def test_module_level_annotated_assignment_annotation_is_ignored(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'x: "Finding" = f()\n',
        "src/codejury/state.py": 'y: "Finding" = g()\n',
    }
    candidates = scan(tmp_path, files, *files)
    assert candidates == []


def test_membership_test_left_operand_is_ignored(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'if "python" in raw:\n    pass\n',
        "src/codejury/state.py": 'if "python" not in raw:\n    pass\n',
    }
    candidates = scan(tmp_path, files, *files)
    assert candidates == []


def test_membership_test_right_operand_elements_are_still_counted(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'A = x in ("closed", "open")\n',
        "src/codejury/state.py": 'B = ["closed"]\n',
    }
    candidates = scan(tmp_path, files, *files)
    assert [(c["path"], c["start_line"]) for c in candidates] == [
        ("src/codejury/model.py", 1),
        ("src/codejury/state.py", 1),
    ]


def test_comparisons_returns_and_default_values_are_still_counted(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": "A = status == 'closed'\ndef f():\n    return 'closed'\n",
        "src/codejury/state.py": "B = ['closed']\ndef g(x='closed'):\n    return x\n",
    }
    candidates = scan(tmp_path, files, *files)
    assert [(c["path"], c["start_line"]) for c in candidates] == [
        ("src/codejury/model.py", 1),
        ("src/codejury/model.py", 3),
        ("src/codejury/state.py", 1),
        ("src/codejury/state.py", 2),
    ]


def test_dict_values_and_positional_call_arguments_are_still_counted(tmp_path: Path) -> None:
    files = {
        "src/codejury/model.py": 'A = {"k": "closed"}\n',
        "src/codejury/state.py": 'B = str("closed")\n',
    }
    candidates = scan(tmp_path, files, *files)
    assert [(c["path"], c["start_line"]) for c in candidates] == [
        ("src/codejury/model.py", 1),
        ("src/codejury/state.py", 1),
    ]
