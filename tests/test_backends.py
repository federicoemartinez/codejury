import shlex
import sys
from pathlib import Path

import anthropic
import httpx2
import pytest
from anthropic.types.beta import BetaMessage, BetaTextBlock

from codejury.backends import (
    VERDICTS_SCHEMA,
    agent_backend,
    api_backend,
    command_backend,
    make_agent_judge,
    make_judge,
)
from codejury.config import AgentConfig, Backend, OneShotConfig
from codejury.triage import BackendError, Prompt, SessionFailure, TriageError, parse_verdicts

FAKE = (sys.executable, str(Path(__file__).parent / "fake_llm.py"))
PROMPT = Prompt(system="S", user="Candidates:\n- id: f1\n- id: f2\n")


def message(text: str, stop_reason: str = "end_turn") -> BetaMessage:
    return BetaMessage.model_construct(
        id="msg_1",
        type="message",
        role="assistant",
        model="claude-opus-5",
        content=[BetaTextBlock(type="text", text=text)],
        stop_reason=stop_reason,
        stop_sequence=None,
    )


class Recorder:
    def __init__(self, reply: BetaMessage) -> None:
        self.reply: BetaMessage = reply
        self.kwargs: dict[str, object] = {}

    def __call__(self, **kwargs: object) -> BetaMessage:
        self.kwargs = kwargs
        return self.reply


def test_api_request_shape_with_server_side_fallbacks() -> None:
    recorder = Recorder(message('{"verdicts": []}'))
    assert api_backend("claude-opus-5", recorder)(PROMPT) == '{"verdicts": []}'
    kwargs = recorder.kwargs
    assert kwargs["model"] == "claude-opus-5"
    assert kwargs["max_tokens"] == 16000
    assert kwargs["system"] == "S"
    assert kwargs["messages"] == [{"role": "user", "content": PROMPT.user}]
    assert kwargs["output_config"] == {"format": {"type": "json_schema", "schema": VERDICTS_SCHEMA}}
    assert kwargs["fallbacks"] == "default"
    assert kwargs["betas"] == ["server-side-fallback-2026-07-01"]


def test_only_text_blocks_are_joined_with_no_separator() -> None:
    reply = BetaMessage.model_construct(
        id="msg_1",
        type="message",
        role="assistant",
        model="claude-opus-5",
        content=[BetaTextBlock(type="text", text="ab"), BetaTextBlock(type="text", text="cd")],
        stop_reason="end_turn",
        stop_sequence=None,
    )
    assert api_backend("claude-opus-5", Recorder(reply))(PROMPT) == "abcd"


def test_other_models_get_no_fallbacks() -> None:
    recorder = Recorder(message("{}"))
    _ = api_backend("claude-sonnet-5", recorder)(PROMPT)
    assert "fallbacks" not in recorder.kwargs


def test_refusal_is_a_triage_error() -> None:
    with pytest.raises(TriageError, match=r"^the model declined to review this code$"):
        _ = api_backend("claude-opus-5", Recorder(message("", "refusal")))(PROMPT)


def test_api_errors_are_backend_errors() -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")

    def down(**_: object) -> BetaMessage:
        raise anthropic.APIConnectionError(request=request)

    with pytest.raises(BackendError, match="Anthropic API"):
        _ = api_backend("claude-opus-5", down)(PROMPT)


def test_a_bad_request_leaves_the_batch_untriaged_instead_of_aborting() -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(400, request=request, json={"error": {"message": "too long"}})

    def oversized(**_: object) -> BetaMessage:
        msg = "prompt too long"
        raise anthropic.BadRequestError(msg, response=response, body=None)

    with pytest.raises(TriageError, match="Anthropic API"):
        _ = api_backend("claude-opus-5", oversized)(PROMPT)


def test_default_client_is_built_lazily_without_a_network_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    assert callable(api_backend("claude-opus-5"))


def test_no_credentials_at_all_is_a_backend_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_PROFILE",
        "ANTHROPIC_FEDERATION_RULE_ID",
        "ANTHROPIC_ORGANIZATION_ID",
        "ANTHROPIC_SERVICE_ACCOUNT_ID",
        "ANTHROPIC_IDENTITY_TOKEN_FILE",
        "ANTHROPIC_IDENTITY_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(BackendError, match="no Anthropic credentials"):
        _ = api_backend("claude-opus-5")(PROMPT)


def test_unrelated_type_errors_are_not_swallowed() -> None:
    def broken(**_: object) -> BetaMessage:
        msg = "boom"
        raise TypeError(msg)

    with pytest.raises(TypeError, match=r"^boom$"):
        _ = api_backend("claude-opus-5", broken)(PROMPT)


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
    judge = make_judge(OneShotConfig(backend=Backend.COMMAND, command=(*FAKE, "ok")))
    assert judge.backend_id == "command:" + " ".join([*FAKE, "ok"])


def test_make_judge_for_api(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = Recorder(message("{}"))

    class FakeMessages:
        create: Recorder = recorder

    class FakeBeta:
        messages: FakeMessages = FakeMessages()

    class FakeClient:
        beta: FakeBeta = FakeBeta()

    monkeypatch.setattr(anthropic, "Anthropic", FakeClient)
    judge = make_judge(OneShotConfig(backend=Backend.API, model="claude-opus-5"))
    assert judge.backend_id == "api:claude-opus-5"
    _ = judge.call(PROMPT)
    assert recorder.kwargs["model"] == "claude-opus-5"


FAKE_AGENT = (sys.executable, str(Path(__file__).parent / "fake_agent.py"))


def test_agent_backend_runs_in_the_given_directory(tmp_path: Path) -> None:
    out = agent_backend((*FAKE_AGENT, "ok"), tmp_path, 30)(PROMPT)
    verdicts = parse_verdicts(out, ["f1", "f2"])
    assert verdicts["f1"].reason == str(tmp_path.resolve())


def test_agent_timeout_is_a_failure_but_not_an_error(tmp_path: Path) -> None:
    with pytest.raises(SessionFailure, match=r"^agent timed out after 1s$") as excinfo:
        _ = agent_backend((*FAKE_AGENT, "sleep"), tmp_path, 1)(PROMPT)
    assert excinfo.value.error is False


def test_agent_exit_code_is_a_failure_with_the_stderr_head_but_not_an_error(
    tmp_path: Path,
) -> None:
    with pytest.raises(SessionFailure) as excinfo:
        _ = agent_backend((*FAKE_AGENT, "fail"), tmp_path, 30)(PROMPT)
    assert str(excinfo.value).endswith("exited with 1: budget limit reached\nmore detail")
    assert excinfo.value.error is False


def test_agent_that_cannot_start_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(SessionFailure, match=r"^cannot run no-such-agent-xyz: ") as excinfo:
        _ = agent_backend(("no-such-agent-xyz",), tmp_path, 30)(PROMPT)
    assert excinfo.value.error is True


def test_make_agent_judge(tmp_path: Path) -> None:
    judge = make_agent_judge(AgentConfig(command=(*FAKE_AGENT, "ok")), tmp_path)
    assert judge.backend_id == "agent:" + shlex.join((*FAKE_AGENT, "ok"))
    assert parse_verdicts(judge.call(PROMPT), ["f1", "f2"])["f2"].verdict == "ok"
