import sys
from pathlib import Path

import pytest

from codejury.backends import command_backend, make_judge
from codejury.config import TriageConfig
from codejury.triage import BackendError, Prompt, parse_verdicts

FAKE = (sys.executable, str(Path(__file__).parent / "fake_llm.py"))
PROMPT = Prompt(system="S", user="Candidates:\n- id: f1\n- id: f2\n")


def test_command_backend_pipes_the_prompt() -> None:
    reply = command_backend((*FAKE, "ok"))(PROMPT)
    assert set(parse_verdicts(reply, ["f1", "f2"])) == {"f1", "f2"}


def test_command_backend_failure_is_a_backend_error() -> None:
    with pytest.raises(BackendError) as excinfo:
        _ = command_backend((*FAKE, "fail"))(PROMPT)
    assert str(excinfo.value) == f"{FAKE[0]} exited with 3: quota exceeded"


def test_command_backend_joins_multiple_stderr_lines_with_newlines() -> None:
    cmd = (sys.executable, "-c", "import sys; sys.stderr.write('a\\nb\\n'); sys.exit(1)")
    with pytest.raises(BackendError) as excinfo:
        _ = command_backend(cmd)(PROMPT)
    assert str(excinfo.value) == f"{cmd[0]} exited with 1: a\nb"


def test_missing_command() -> None:
    with pytest.raises(BackendError, match=r"^cannot run no-such-llm-xyz: "):
        _ = command_backend(("no-such-llm-xyz",))(PROMPT)


def test_make_judge_for_command() -> None:
    judge = make_judge(TriageConfig(backend="command", command=(*FAKE, "ok")))
    assert judge.backend_id == "command:" + " ".join([*FAKE, "ok"])
