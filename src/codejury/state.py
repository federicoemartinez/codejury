import json
import os
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import cast

from codejury.model import verdict_or_none
from codejury.triage import Judgement


def cache_path(root: Path) -> Path:
    return root / ".codejury" / "cache" / "verdicts.json"


def load_cache(path: Path) -> dict[str, Judgement]:
    try:
        data = cast("object", json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        # a missing or broken cache only costs recomputation
        return {}
    entries = cast("dict[str, object]", data) if isinstance(data, dict) else {}
    cache: dict[str, Judgement] = {}
    for key, value in entries.items():
        fields = cast("dict[str, object]", value) if isinstance(value, dict) else {}
        reason, missing = fields.get("reason"), fields.get("missing", "")
        verdict = verdict_or_none(fields.get("verdict"))
        if verdict and isinstance(reason, str) and isinstance(missing, str):
            cache[key] = Judgement(reason, verdict, missing)
    return cache


def save_cache(path: Path, cache: dict[str, Judgement]) -> None:
    payload = {key: asdict(judgement) for key, judgement in cache.items()}
    text = json.dumps(payload, indent=1, sort_keys=True)
    try:
        _write(path, text)
    except OSError as exc:
        # a cache write only costs recomputation next time; it must never fail the run
        _ = sys.stderr.write(f"codejury: cannot save cache: {exc}\n")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    gitignore = path.parent / ".gitignore"
    if not gitignore.exists():
        _ = gitignore.write_text("*\n", encoding="utf-8")
    descriptor, raw_name = tempfile.mkstemp(dir=path.parent, prefix=".verdicts-", suffix=".tmp")
    temporary = Path(raw_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            _ = handle.write(text)
        _ = temporary.replace(path)
    except OSError:
        temporary.unlink()
        raise
