from pathlib import Path

import pytest
from gitrepo import git


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _ = git(tmp_path, "init", "--quiet", "--initial-branch=main")
    _ = git(tmp_path, "config", "user.email", "test@example.com")
    _ = git(tmp_path, "config", "user.name", "Test")
    _ = git(tmp_path, "config", "commit.gpgsign", "false")
    return tmp_path.resolve()
