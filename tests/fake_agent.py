import json
import re
import sys
import time
from pathlib import Path

mode = sys.argv[1]
text = sys.stdin.read()
if mode == "sleep":
    time.sleep(30)
if mode == "fail":
    _ = sys.stderr.write("budget limit reached\nmore detail\n")
    raise SystemExit(1)
ids: list[str] = re.findall(r"^- id: (f\d+)$", text, flags=re.MULTILINE)
verdicts = [{"id": i, "reason": str(Path.cwd()), "verdict": mode, "missing": ""} for i in ids]
_ = sys.stdout.write("I read the callers first.\n" + json.dumps({"verdicts": verdicts}) + "\n")
