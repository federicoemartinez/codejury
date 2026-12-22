import shlex
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import assert_never, cast

import anthropic
from anthropic.types.beta import BetaMessage

from codejury.config import DEFAULT_MODEL, AgentConfig, Backend, OneShotConfig
from codejury.model import Verdict
from codejury.triage import BackendError, Call, Judge, Prompt, SessionFailure, TriageError

_STDERR_LINES = 5

type Create = Callable[..., BetaMessage]


def _stderr_head(stderr: str) -> str:
    return "\n".join(stderr.strip().splitlines()[:_STDERR_LINES])


VERDICTS_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "reason": {"type": "string"},
                    "verdict": {"type": "string", "enum": [member.value for member in Verdict]},
                    "missing": {"type": "string"},
                },
                "required": ["id", "reason", "verdict", "missing"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["verdicts"],
    "additionalProperties": False,
}


def make_judge(one_shot: OneShotConfig) -> Judge:
    match one_shot.backend:
        case Backend.API:
            return Judge(api_backend(one_shot.model), f"api:{one_shot.model}")
        case Backend.COMMAND:
            command = one_shot.command
            return Judge(command_backend(command), "command:" + shlex.join(command))
        case _:
            assert_never(one_shot.backend)


def api_backend(model: str, create: Create | None = None) -> Call:
    # cast: basedpyright narrows the default client method to its real overloaded signature
    # otherwise, rejecting the dict-splat call below even though Call accepts any kwargs
    send = create or cast("Create", anthropic.Anthropic().beta.messages.create)
    # server-side fallback is only known to work for the default model; others are sent as is
    extra: dict[str, object] = (
        {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        if model == DEFAULT_MODEL
        else {}
    )

    def call(prompt: Prompt) -> str:
        try:
            message = send(
                model=model,
                max_tokens=16000,
                system=prompt.system,
                messages=[{"role": "user", "content": prompt.user}],
                output_config={"format": {"type": "json_schema", "schema": VERDICTS_SCHEMA}},
                **extra,
            )
        except TypeError as exc:
            # the SDK raises a plain TypeError, not an APIError, when no credential source resolves
            if "authentication method" not in str(exc):
                raise
            msg = f"no Anthropic credentials: {exc}"
            raise BackendError(msg) from exc
        except anthropic.BadRequestError as exc:
            # a 400 (e.g. the prompt is too long for the model) only breaks this one batch
            msg = f"Anthropic API error: {exc}"
            raise TriageError(msg) from exc
        except anthropic.APIError as exc:
            msg = f"Anthropic API error: {exc}"
            raise BackendError(msg) from exc
        if message.stop_reason == "refusal":
            msg = "the model declined to review this code"
            raise TriageError(msg)
        return "".join(block.text for block in message.content if block.type == "text")

    return call


def command_backend(argv: tuple[str, ...]) -> Call:
    def call(prompt: Prompt) -> str:
        text = f"{prompt.system}\n\n{prompt.user}"
        try:
            result = subprocess.run(
                list(argv),
                input=text,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except OSError as exc:
            msg = f"cannot run {argv[0]}: {exc}"
            raise BackendError(msg) from exc
        # unlike analysis tools, an LLM client that exits non-zero produced no answer
        if result.returncode != 0:
            msg = f"{argv[0]} exited with {result.returncode}: {_stderr_head(result.stderr)}"
            raise BackendError(msg)
        return result.stdout

    return call


def agent_backend(argv: tuple[str, ...], cwd: Path, timeout: int) -> Call:
    def call(prompt: Prompt) -> str:
        try:
            result = subprocess.run(
                list(argv),
                input=f"{prompt.system}\n\n{prompt.user}",
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                cwd=cwd,
                timeout=timeout,
                check=False,
            )
        # ponytail: a wrapper's (uvx, sh) child outlives a timeout; kill the process group if needed
        except subprocess.TimeoutExpired:
            msg = f"agent timed out after {timeout}s"
            raise SessionFailure(msg, error=False) from None
        except OSError as exc:
            msg = f"cannot run {argv[0]}: {exc}"
            raise SessionFailure(msg, error=True) from exc
        # `claude -p` exits 1 on --max-turns, a routine cap: lose the batch, not the run
        if result.returncode != 0:
            msg = f"{argv[0]} exited with {result.returncode}: {_stderr_head(result.stderr)}"
            raise SessionFailure(msg, error=False)
        return result.stdout

    return call


def make_agent_judge(agent: AgentConfig, root: Path) -> Judge:
    command = agent.command
    return Judge(agent_backend(command, root, agent.timeout), "agent:" + shlex.join(command))
