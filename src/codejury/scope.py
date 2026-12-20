import os
import re
import subprocess
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import cast

from codejury.model import Candidate

type LineRanges = dict[str, list[tuple[int, int]]]

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


class ScopeError(ValueError):
    pass


@dataclass(frozen=True)
class Scope:
    paths: tuple[str, ...] = ()
    changed: LineRanges | None = None


def resolve_paths(raw_paths: list[str], root: Path) -> tuple[str, ...]:
    resolved: list[str] = []
    for raw in raw_paths:
        path = Path(raw).resolve()
        if not path.exists():
            msg = f"path not found: {raw}"
            raise ScopeError(msg)
        if not path.is_relative_to(root):
            msg = f"path is outside the project root {root}: {raw}"
            raise ScopeError(msg)
        resolved.append(path.relative_to(root).as_posix())
    return tuple(resolved)


def changed_lines(root: Path, base: str) -> LineRanges:
    if base.startswith("-"):
        msg = f"--diff: base must be a revision, got {base!r}"
        raise ScopeError(msg)
    try:
        diff = _git(
            root,
            "-c",
            "core.quotePath=true",
            "diff",
            "--relative",
            "--merge-base",
            base,
            "--unified=0",
            "--no-color",
            "--no-ext-diff",
            "--dst-prefix=b/",
            "--",
        )
    except ScopeError as exc:
        msg = (
            f"cannot diff against {base!r}: {exc}\n"
            "In CI, fetch enough history for the base and its merge-base (e.g. fetch-depth: 0)."
        )
        raise ScopeError(msg) from exc
    return parse_diff(diff)


def parse_diff(diff: str) -> LineRanges:
    changed: LineRanges = {}
    path: str | None = None
    in_header = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            path, in_header = None, True
        elif in_header and line.startswith("+++ "):
            # git ends the header with a tab when the name contains a space
            path = _diff_path(line[4:].removesuffix("\t"))
        elif match := _HUNK.match(line):
            in_header = False
            start = int(match[1])
            count = int(cast("str | None", match[2]) or "1")
            # a pure deletion after new line N changes what lines N and N+1 surround
            lines = (start, start + count - 1) if count else (max(start, 1), start + 1)
            if path is not None:
                changed.setdefault(path, []).append(lines)
    return changed


def files_for(include: tuple[str, ...], scope: Scope, root: Path) -> list[str] | None:
    if scope.changed is not None:
        files = [
            path
            for path in sorted(scope.changed)
            if in_paths(path, scope.paths) and matches(path, include)
        ]
        return files or None
    if not scope.paths:
        return []
    if include and not any(matches(path, include) for path in _tracked(root, scope.paths)):
        return None
    return list(scope.paths)


def in_scope(candidate: Candidate, scope: Scope) -> bool:
    if not in_paths(candidate.path, scope.paths):
        return False
    if scope.changed is None:
        return True
    return any(
        start <= candidate.end_line and candidate.start_line <= end
        for start, end in scope.changed.get(candidate.path, [])
    )


def in_paths(path: str, paths: tuple[str, ...]) -> bool:
    return not paths or any(p in {".", path} or path.startswith(f"{p}/") for p in paths)


def matches(path: str, include: tuple[str, ...]) -> bool:
    return not include or any(fnmatchcase(path, pattern) for pattern in include)


def _diff_path(raw: str) -> str | None:
    if raw == "/dev/null":
        return None
    if raw.startswith('"'):
        # git C-quotes unusual names; with core.quotePath=true the quoted form is pure ASCII.
        # fsdecode keeps undecodable bytes, so the name still reaches the tools unchanged.
        raw = os.fsdecode(raw[1:-1].encode("ascii").decode("unicode_escape").encode("latin-1"))
    return raw.removeprefix("b/")


def _tracked(root: Path, paths: tuple[str, ...]) -> list[str]:
    # new files count before they are added; ignored files do not
    listing = _git(
        root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *paths
    )
    return [path for path in listing.split("\0") if path]


def _git(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        msg = f"cannot run git: {exc}"
        raise ScopeError(msg) from exc
    if result.returncode != 0:
        msg = result.stderr.strip()
        raise ScopeError(msg)
    return result.stdout
