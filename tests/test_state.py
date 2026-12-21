import json
from pathlib import Path

from codejury.state import cache_path, load_cache, save_cache
from codejury.triage import Judgement


def test_round_trip_creates_the_directory(tmp_path: Path) -> None:
    path = cache_path(tmp_path)
    cache = {"k1": Judgement("r", "ok"), "k2": Judgement("r2", "uncertain", "X")}
    save_cache(path, cache)
    assert path == tmp_path / ".codejury" / "cache.json"
    assert load_cache(path) == cache


def test_missing_or_corrupt_cache_is_empty(tmp_path: Path) -> None:
    assert load_cache(tmp_path / "missing.json") == {}
    broken = tmp_path / "broken.json"
    _ = broken.write_text("{not json", encoding="utf-8")
    assert load_cache(broken) == {}
    _ = broken.write_text("[1]", encoding="utf-8")
    assert load_cache(broken) == {}


def test_invalid_entries_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    data = {
        "good": {"reason": "r", "verdict": "ok", "missing": ""},
        "bad": {"reason": "r", "verdict": "maybe"},
        "worse": 3,
    }
    _ = path.write_text(json.dumps(data), encoding="utf-8")
    assert load_cache(path) == {"good": Judgement("r", "ok")}


def test_entry_without_missing_field_defaults_to_empty(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    _ = path.write_text(json.dumps({"k": {"reason": "r", "verdict": "ok"}}), encoding="utf-8")
    assert load_cache(path) == {"k": Judgement("r", "ok")}


def test_save_cache_creates_nested_parent_directories(tmp_path: Path) -> None:
    path = tmp_path / "missing" / "deeper" / "cache.json"
    save_cache(path, {})
    assert load_cache(path) == {}
