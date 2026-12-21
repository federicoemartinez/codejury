import json
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from codejury.model import Verdict
from codejury.state import cache_path, load_cache, save_cache
from codejury.triage import Judgement


def test_round_trip_creates_the_directory(tmp_path: Path) -> None:
    path = cache_path(tmp_path)
    cache = {"k1": Judgement("r", Verdict.OK), "k2": Judgement("r2", Verdict.UNCERTAIN, "X")}
    save_cache(path, cache)
    assert path == tmp_path / ".codejury" / "cache" / "verdicts.json"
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
    assert load_cache(path) == {"good": Judgement("r", Verdict.OK)}


def test_entry_without_missing_field_defaults_to_empty(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    _ = path.write_text(json.dumps({"k": {"reason": "r", "verdict": "ok"}}), encoding="utf-8")
    assert load_cache(path) == {"k": Judgement("r", Verdict.OK)}


def test_save_cache_creates_nested_parent_directories(tmp_path: Path) -> None:
    path = tmp_path / "missing" / "deeper" / "cache.json"
    save_cache(path, {})
    assert load_cache(path) == {}


def test_save_cache_works_when_the_cache_directory_already_exists(tmp_path: Path) -> None:
    path = cache_path(tmp_path)
    save_cache(path, {"k1": Judgement("r", Verdict.OK)})
    save_cache(path, {"k2": Judgement("r2", Verdict.VIOLATION)})
    assert load_cache(path) == {"k2": Judgement("r2", Verdict.VIOLATION)}


def test_save_cache_writes_a_gitignore_for_the_cache_directory(tmp_path: Path) -> None:
    path = cache_path(tmp_path)
    save_cache(path, {})
    assert path.parent.joinpath(".gitignore").read_text(encoding="utf-8") == "*\n"


def test_save_cache_does_not_overwrite_an_existing_gitignore(tmp_path: Path) -> None:
    path = cache_path(tmp_path)
    path.parent.mkdir(parents=True)
    _ = path.parent.joinpath(".gitignore").write_text("custom\n", encoding="utf-8")
    save_cache(path, {})
    assert path.parent.joinpath(".gitignore").read_text(encoding="utf-8") == "custom\n"


def test_the_temporary_file_is_created_in_the_cache_directory(tmp_path: Path) -> None:
    path = cache_path(tmp_path)
    with patch.object(tempfile, "mkstemp", wraps=tempfile.mkstemp) as spy:
        save_cache(path, {})
    assert spy.call_args is not None
    assert spy.call_args.kwargs["dir"] == path.parent


def test_a_failed_save_warns_and_does_not_raise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(*_args: object, **_kwargs: object) -> tuple[int, str]:
        msg = "denied"
        raise PermissionError(msg)

    monkeypatch.setattr(tempfile, "mkstemp", boom)
    path = cache_path(tmp_path)
    save_cache(path, {"k": Judgement("r", Verdict.OK)})
    assert "cannot save cache" in capsys.readouterr().err
    assert not path.exists()


def test_a_failed_replace_cleans_up_the_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(_self: Path, _target: object) -> None:
        msg = "boom"
        raise OSError(msg)

    monkeypatch.setattr(Path, "replace", boom)
    path = cache_path(tmp_path)
    save_cache(path, {})
    assert "cannot save cache" in capsys.readouterr().err
    leftovers = [p for p in path.parent.iterdir() if p.name != ".gitignore"]
    assert leftovers == []


def test_concurrent_saves_do_not_collide_on_the_temporary_file(tmp_path: Path) -> None:
    path = cache_path(tmp_path)
    errors: list[BaseException] = []

    def write(n: int) -> None:
        try:
            save_cache(path, {"k": Judgement(str(n), Verdict.OK)})
        except OSError as exc:  # pragma: no cover - only runs if the fix regresses
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert load_cache(path)["k"].reason in {str(n) for n in range(8)}
