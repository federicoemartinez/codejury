import json
import sys
from pathlib import Path
from typing import cast


def main(stats_path: str, minimum: str) -> int:
    stats = cast("dict[str, int]", json.loads(Path(stats_path).read_text(encoding="utf-8")))
    considered = stats["total"] - stats["skipped"]
    if considered <= 0:
        _ = sys.stderr.write("no mutants were generated; check [tool.mutmut] source_paths\n")
        return 1
    score = 100 * stats["killed"] / considered
    _ = sys.stdout.write(f"mutation score: {score:.1f}% (minimum {float(minimum):.0f}%)\n")
    return 0 if score >= float(minimum) else 1


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:3]))
