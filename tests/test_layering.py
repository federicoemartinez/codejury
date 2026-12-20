import json
import subprocess
import sys
from pathlib import Path
from typing import cast

SCRIPT = Path(__file__).parents[1] / ".codejury" / "scripts" / "layering.py"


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


def test_reports_imports_of_same_or_higher_layers(tmp_path: Path) -> None:
    files = {
        "model.py": "import json\nfrom codejury.cli import main\n",
        "config.py": "from codejury.model import Candidate\nimport codejury.parsers\n",
        "scope.py": "from codejury import sources, model\n",
        "report.py": "import codejury.forge\n",
        "notes.py": "from codejury.cli import main\n",
    }
    candidates = scan(tmp_path, files, *files)
    assert [(c["path"], c["start_line"], c["message"]) for c in candidates] == [
        ("model.py", 2, "model (layer 0) imports cli (layer 8)"),
        ("scope.py", 1, "scope (layer 3) imports sources (layer 4)"),
        ("report.py", 1, "report (layer 7) imports forge (layer 7)"),
    ]
    assert {c["rule_id"] for c in candidates} == {"layering"}
    assert {c["severity"] for c in candidates} == {"error"}
    assert all("TYPE_CHECKING" in str(c["prompt"]) for c in candidates)


def test_without_arguments_scans_the_package(tmp_path: Path) -> None:
    candidates = scan(tmp_path, {"src/codejury/model.py": "import codejury.cli\n"})
    assert [c["path"] for c in candidates] == ["src/codejury/model.py"]
