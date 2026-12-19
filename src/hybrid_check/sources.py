import contextlib
import importlib
import runpy
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from hybrid_check.config import FILES_PLACEHOLDER, Config, SourceConfig
from hybrid_check.model import Candidate, CandidateError, candidate_from_dict
from hybrid_check.parsers import PARSERS
from hybrid_check.scope import Scope, files_for

_STDERR_LINES = 5


class SourceError(Exception):
    pass


@dataclass(frozen=True)
class Prepared:
    source: SourceConfig
    function: Callable[..., object]


@dataclass
class Collected:
    candidates: list[Candidate] = field(default_factory=list[Candidate])
    errors: list[str] = field(default_factory=list[str])
    skipped: list[str] = field(default_factory=list[str])


def prepare(config: Config) -> list[Prepared]:
    return [Prepared(source, _resolve(source, config.root)) for source in config.sources]


def collect(prepared: list[Prepared], scope: Scope, root: Path) -> Collected:
    collected = Collected()
    for item in prepared:
        files = files_for(item.source.include, scope, root)
        if files is None:
            collected.skipped.append(item.source.name)
            continue
        try:
            collected.candidates.extend(_run(item, files, root))
        except SourceError as exc:
            collected.errors.append(str(exc))
    return collected


def expand(cmd: tuple[str, ...], files: list[str]) -> list[str]:
    argv: list[str] = []
    for token in cmd:
        if token == FILES_PLACEHOLDER:
            # a changed file named "--config=x" or "@args" must not become an option of the tool
            argv.extend(f"./{name}" if name.startswith(("-", "@")) else name for name in files)
        else:
            argv.append(token)
    return argv


def _resolve(source: SourceConfig, root: Path) -> Callable[..., object]:
    ref = source.python or source.parser
    if ":" in ref:
        return _load(ref, source.name, root)
    parser = PARSERS.get(ref)
    if parser is None:
        known = ", ".join(sorted(PARSERS))
        msg = f"{source.name}: unknown format {ref!r}; built-in formats: {known}"
        raise SourceError(msg)
    return parser


def _load(ref: str, source: str, root: Path) -> Callable[..., object]:
    module, _, attribute = ref.rpartition(":")
    try:
        if module.endswith(".py"):
            with contextlib.chdir(root):
                found = cast("object", runpy.run_path(module).get(attribute))
        else:
            found = cast("object", getattr(importlib.import_module(module), attribute, None))
    except Exception as exc:
        msg = f"{source}: cannot import {module!r}: {exc}"
        raise SourceError(msg) from exc
    if not callable(found):
        msg = f"{source}: {ref!r} is not callable"
        raise SourceError(msg)
    return found


def _run(item: Prepared, files: list[str], root: Path) -> list[Candidate]:
    name = item.source.name
    if item.source.python:
        try:
            with contextlib.chdir(root):
                records = item.function(files, dict(item.source.options))
        except Exception as exc:
            msg = f"{name}: plugin raised {type(exc).__name__}: {exc}"
            raise SourceError(msg) from exc
    else:
        records = _parse(item, _execute(item.source, files, root))
    return _candidates(records, name, root)


def _execute(
    source: SourceConfig, files: list[str], root: Path
) -> subprocess.CompletedProcess[str]:
    argv = expand(source.cmd, files)
    try:
        return subprocess.run(
            argv, cwd=root, capture_output=True, encoding="utf-8", errors="replace", check=False
        )
    except OSError as exc:
        msg = f"{source.name}: cannot run {argv[0]}: {exc}"
        raise SourceError(msg) from exc


def _parse(item: Prepared, process: subprocess.CompletedProcess[str]) -> object:
    try:
        return item.function(process.stdout)
    except Exception as exc:
        stderr = "\n".join(process.stderr.strip().splitlines()[:_STDERR_LINES])
        detail = f"\nstderr:\n{stderr}" if stderr else ""
        msg = f"{item.source.name}: cannot parse output ({type(exc).__name__}: {exc}){detail}"
        raise SourceError(msg) from exc


def _candidates(records: object, source: str, root: Path) -> list[Candidate]:
    if not isinstance(records, list):
        msg = f"{source}: expected a list of candidates, got {type(records).__name__}"
        raise SourceError(msg)
    candidates: list[Candidate] = []
    for index, record in enumerate(cast("list[object]", records)):
        try:
            candidates.append(candidate_from_dict(record, source=source, root=root))
        except CandidateError as exc:
            msg = f"{source}: candidate [{index}]: {exc}"
            raise SourceError(msg) from exc
    return candidates
