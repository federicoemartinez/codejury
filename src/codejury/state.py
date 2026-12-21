import json
from dataclasses import asdict
from pathlib import Path
from typing import cast

from codejury.model import verdict_or_none
from codejury.triage import Judgement


def cache_path(root: Path) -> Path:
    return root / ".codejury" / "cache.json"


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
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    payload = {key: asdict(judgement) for key, judgement in cache.items()}
    _ = temporary.write_text(json.dumps(payload, indent=1, sort_keys=True), encoding="utf-8")
    _ = temporary.replace(path)
