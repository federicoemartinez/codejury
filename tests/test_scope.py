import os
import re
from pathlib import Path

import pytest
from gitrepo import commit, git

from codejury.model import Candidate
from codejury.scope import (
    Scope,
    ScopeError,
    changed_lines,
    files_for,
    in_scope,
    parse_diff,
    resolve_paths,
)

DIFF = r"""diff --git a/src/a.py b/src/a.py
index 1111111..2222222 100644
--- a/src/a.py
+++ b/src/a.py
@@ -3 +3 @@ def f():
-old
+new
@@ -10,0 +11,2 @@
+added
+++ added line whose content starts with "++ "
@@ -20,2 +21,0 @@
-gone
-gone
diff --git a/old.py b/old.py
deleted file mode 100644
--- a/old.py
+++ /dev/null
@@ -1 +0,0 @@
-x
diff --git "a/caf\303\251 \"q\".py" "b/caf\303\251 \"q\".py"
new file mode 100644
--- /dev/null
+++ "b/caf\303\251 \"q\".py"<TAB>
@@ -0,0 +1 @@
+print()
"""


def test_parse_diff() -> None:
    assert parse_diff(DIFF.replace("<TAB>", "\t")) == {
        "src/a.py": [(3, 3), (11, 12), (21, 22)],
        'café "q".py': [(1, 1)],
    }


def test_deletions_touch_the_lines_around_them(repo: Path) -> None:
    base = commit(repo, {"a.py": "1\n2\n3\n", "b.py": "1\n2\n", "gone.py": "x\n"})
    _ = commit(repo, {"a.py": "1\n3\n", "b.py": "2\n"})
    (repo / "gone.py").unlink()
    assert changed_lines(repo, base) == {"a.py": [(1, 2)], "b.py": [(1, 1)]}


def test_changed_lines_include_uncommitted_changes(repo: Path) -> None:
    base = commit(repo, {"a.py": "1\n2\n3\n4\n", "my file.py": "x\n"})
    _ = commit(repo, {"a.py": "1\nTWO\n3\n4\n"})
    _ = (repo / "my file.py").write_text("x\ny\n", encoding="utf-8")
    assert changed_lines(repo, base) == {"a.py": [(2, 2)], "my file.py": [(2, 2)]}


def test_changed_lines_are_relative_to_the_project_root(repo: Path) -> None:
    base = commit(repo, {"svc/src/a.py": "1\n", "other/b.py": "1\n"})
    _ = commit(repo, {"svc/src/a.py": "1\n2\n", "other/b.py": "1\n2\n"})
    assert changed_lines(repo / "svc", base) == {"src/a.py": [(2, 2)]}


def test_changed_lines_ignore_user_git_config(repo: Path) -> None:
    for key, value in [
        ("core.quotePath", "false"),
        ("diff.mnemonicPrefix", "true"),
        ("diff.external", "true"),
        ("color.ui", "always"),
    ]:
        _ = git(repo, "config", key, value)
    base = commit(repo, {'café "q".py': "1\n2\n"})
    _ = commit(repo, {'café "q".py': "1\nTWO\n"})
    assert changed_lines(repo, base) == {'café "q".py': [(2, 2)]}


def test_changed_lines_ignore_commits_on_the_base_branch(repo: Path) -> None:
    _ = commit(repo, {"a.py": "1\n2\n3\n"})
    _ = git(repo, "switch", "--quiet", "-c", "feature")
    _ = commit(repo, {"a.py": "1\nTWO\n3\n"})
    _ = git(repo, "switch", "--quiet", "main")
    _ = commit(repo, {"a.py": "1\n2\nTHREE\n"})
    _ = git(repo, "switch", "--quiet", "feature")
    assert changed_lines(repo, "main") == {"a.py": [(2, 2)]}


def test_non_utf8_file_names_round_trip(repo: Path) -> None:
    name = os.fsdecode(b"caf\xe9.py")
    base = commit(repo, {"a.py": "x\n"})
    _ = commit(repo, {name: "x\n"})
    changed = changed_lines(repo, base)
    assert changed == {name: [(1, 1)]}
    assert (repo / next(iter(changed))).exists()


def test_changed_lines_tolerate_non_utf8_content(repo: Path) -> None:
    base = commit(repo, {"a.php": b"<?php\n"})
    _ = commit(repo, {"a.php": b"<?php\n// caf\xe9\n"})
    assert changed_lines(repo, base) == {"a.php": [(2, 2)]}


def test_unknown_base_explains_fetch_depth(repo: Path) -> None:
    _ = commit(repo, {"a.py": "x\n"})
    hint = "In CI, fetch enough history for the base and its merge-base (e.g. fetch-depth: 0)."
    with pytest.raises(ScopeError, match=re.escape(hint) + "$"):
        _ = changed_lines(repo, "nope")
    with pytest.raises(
        ScopeError, match=r"^cannot diff against 'nope': fatal: bad revision 'nope'\n"
    ):
        _ = changed_lines(repo, "nope")


def test_base_that_looks_like_an_option_is_rejected(repo: Path) -> None:
    with pytest.raises(ScopeError, match=r"^--diff: base must be a revision, got '--output=x'$"):
        _ = changed_lines(repo, "--output=x")


def test_git_must_be_runnable(tmp_path: Path) -> None:
    with pytest.raises(ScopeError, match=r"^cannot diff against 'main': cannot run git: "):
        _ = changed_lines(tmp_path / "missing", "main")


def test_resolve_paths(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / "src" / "Billing").mkdir(parents=True)
    monkeypatch.chdir(repo / "src")
    assert resolve_paths(["Billing/", ".", ".."], repo) == ("src/Billing", "src", ".")


def test_resolve_paths_rejects_missing_and_outside(repo: Path) -> None:
    with pytest.raises(ScopeError, match=r"^path not found: nope$"):
        _ = resolve_paths(["nope"], repo)
    with pytest.raises(ScopeError, match=r"^path is outside the project root"):
        _ = resolve_paths([str(repo.parent)], repo)


def test_files_for_diff_mode() -> None:
    changed = {"src/a.py": [(1, 1)], "src/b.js": [(1, 1)], "x.py": [(1, 1)]}
    scope = Scope(paths=("src",), changed=changed)
    assert files_for(("*.py",), scope, Path()) == ["src/a.py"]
    assert files_for((), scope, Path()) == ["src/a.py", "src/b.js"]
    assert files_for(("*.php",), scope, Path()) is None


def test_files_for_whole_project_is_empty() -> None:
    assert files_for(("*.php",), Scope(), Path()) == []


def test_files_for_paths_mode_checks_tracked_files(repo: Path) -> None:
    _ = commit(repo, {"src/a.py": "x\n", "web/a.js": "x\n", "other/b.php": "x\n", "-x/c.md": ""})
    scope = Scope(paths=("src", "web"))
    assert files_for(("*.py",), scope, repo) == ["src", "web"]
    assert files_for((), scope, repo) == ["src", "web"]
    assert files_for(("*.php",), scope, repo) is None
    assert files_for(("*.md",), Scope(paths=("-x",)), repo) == ["-x"]


def test_files_for_paths_mode_sees_untracked_but_not_ignored_files(repo: Path) -> None:
    _ = commit(repo, {".gitignore": "build/\n"})
    (repo / "new").mkdir()
    _ = (repo / "new" / "a.py").write_text("x\n", encoding="utf-8")
    (repo / "build").mkdir()
    _ = (repo / "build" / "b.php").write_text("x\n", encoding="utf-8")
    assert files_for(("*.py",), Scope(paths=("new",)), repo) == ["new"]
    assert files_for(("*.php",), Scope(paths=("build",)), repo) is None


def found(path: str, start: int, end: int) -> Candidate:
    return Candidate(source="t", rule_id="r", path=path, start_line=start, end_line=end, message="")


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [(1, 9, False), (1, 10, True), (12, 14, True), (5, 30, True), (20, 22, True), (21, 25, False)],
)
def test_in_scope_intersects_ranges(start: int, end: int, expected: bool) -> None:
    scope = Scope(changed={"a.py": [(10, 12), (20, 20)]})
    assert in_scope(found("a.py", start, end), scope) is expected


def test_in_scope_by_paths() -> None:
    scope = Scope(paths=("src/a",))
    assert in_scope(found("src/a/x.py", 1, 1), scope)
    assert in_scope(found("src/a", 1, 1), scope)
    assert not in_scope(found("src/ab/x.py", 1, 1), scope)
    assert in_scope(found("anything.py", 1, 1), Scope(paths=(".",)))
    assert not in_scope(found("other.py", 1, 1), Scope(changed={"a.py": [(1, 1)]}))
