import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "check_mutation_score.py"


def run(tmp_path: Path, stats: dict[str, int]) -> subprocess.CompletedProcess[str]:
    stats_file = tmp_path / "stats.json"
    _ = stats_file.write_text(json.dumps(stats), encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(stats_file), "85"],
        capture_output=True,
        text=True,
        check=False,
    )


def test_passes_at_threshold(tmp_path: Path) -> None:
    result = run(tmp_path, {"killed": 85, "survived": 15, "total": 100, "skipped": 0})
    assert result.returncode == 0
    assert result.stdout == "mutation score: 85.0% (minimum 85%)\n"


def test_skipped_mutants_do_not_count(tmp_path: Path) -> None:
    result = run(tmp_path, {"killed": 80, "survived": 20, "total": 110, "skipped": 10})
    assert result.returncode == 1
    assert "80.0%" in result.stdout


def test_no_mutants_is_an_error(tmp_path: Path) -> None:
    result = run(tmp_path, {"killed": 0, "survived": 0, "total": 0, "skipped": 0})
    assert result.returncode == 1
    assert "no mutants" in result.stderr
