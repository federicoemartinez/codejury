import shlex
import subprocess

from codejury.config import TriageConfig
from codejury.triage import BackendError, Call, Judge, Prompt

_STDERR_LINES = 5


def make_judge(triage: TriageConfig) -> Judge:
    return Judge(command_backend(triage.command), "command:" + shlex.join(triage.command))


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
            stderr = "\n".join(result.stderr.strip().splitlines()[:_STDERR_LINES])
            msg = f"{argv[0]} exited with {result.returncode}: {stderr}"
            raise BackendError(msg)
        return result.stdout

    return call
