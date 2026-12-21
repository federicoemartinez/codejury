import json
import re
import sys
from pathlib import Path

mode = sys.argv[1]
ids: list[str] = re.findall(r"^- id: (f\d+)$", sys.stdin.read(), flags=re.MULTILINE)
if len(sys.argv) > 2:  # optional call log, one line per invocation
    with Path(sys.argv[2]).open("a", encoding="utf-8") as log:
        _ = log.write(f"{mode}\n")
if mode == "fail":
    _ = sys.stderr.write("quota exceeded\n")
    raise SystemExit(3)
if mode == "garbage":
    _ = sys.stdout.write("I would rather not.\n")
else:
    verdicts = [{"id": i, "reason": f"fake {mode}", "verdict": mode, "missing": ""} for i in ids]
    _ = sys.stdout.write("```json\n" + json.dumps({"verdicts": verdicts}) + "\n```\n")
