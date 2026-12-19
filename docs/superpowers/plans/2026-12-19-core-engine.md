# hybrid-check core engine (plan 1 of 4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A working `hybrid-check scan` that runs configured sources, normalizes their output into candidates, filters them by scope (paths / diff), attaches rules and reports them untriaged, with the full quality pipeline and dogfood rules from day one.

**Architecture:** Layered modules under `src/hybrid_check/` (model → parsers → config → scope → sources → cli; report sits under cli). Everything a source produces is a list of hc-json dicts validated in one place (`model.candidate_from_dict`). Triage, SARIF/Code Quality, MR comments, the agent skill and the eval are plans 2–4.

**Tech Stack:** Python ≥ 3.12, uv (uv_build backend), PyYAML, pytest, coverage, ruff 0.17.8, basedpyright 1.40.2, mutmut 3.10.0, pip-audit 2.10.1, zizmor 1.33.1, gitleaks 8.30.1, opengrep 2.2.0, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-19-hybrid-check-design.md`

## Global Constraints

- Code, comments, commit messages and identifiers in English. Comments only for non-obvious decisions, one line. No attribution trailers in commits.
- `requires-python = ">=3.12"`; runtime dependencies: `pyyaml` only (plan 2 adds `anthropic`).
- Never `shell=True`; commands are `shlex.split` and `{files}` must be a standalone token (spec §4.4).
- A tool's exit code never decides success; parse failure does (spec §4.4).
- No candidate disappears silently: out-of-scope and prompt-less candidates are counted in the summary (spec §4.5).
- Exit codes: `0` ok, `2` tool error (plan 2 adds `1` for blocking violations).
- Gates: `ruff format --check`, `ruff check` with `select = ["ALL"]`, `basedpyright` in `recommended` mode, 100% branch coverage of `hybrid_check`, mutation score `killed / (total − skipped)` ≥ 85%, pip-audit, gitleaks, zizmor.
- basedpyright bans `Any`: wrap `json.loads`, `yaml.safe_load`, `runpy` results and `getattr` in `cast("object", ...)` and narrow with `isinstance` (verified: `x: object = json.loads(s)` fails the gate, `cast("object", json.loads(s))` passes).
- Unused call results must be assigned to `_` (basedpyright `reportUnusedCallResult`).
- Layering (lower may not import higher): model, parsers, config, scope, sources, triage, state, report/forge, cli.

## Review Focus

- opengrep exits 0 with `results: []` and the failure in `errors[]` when a rule is invalid → must be a source error, not "no findings" (Task 5).
- MR file names are attacker-controlled: a changed file named `--config=x.py` must reach tools as `./--config=x.py`, and a `--diff` base starting with `-` must be rejected (Tasks 4, 6).
- phpstan prints `"files": []` (PHP's empty array) when nothing is found → zero candidates, not a parse error (Task 5).
- Tools report absolute paths and percent-encoded `file://` URIs; they must become repo-relative or every candidate falls out of `--diff` scope silently (Task 2).
- A typo in an optional hc-json field (`"promt"`) must be rejected, otherwise the candidate is silently dropped for lack of prompt (Task 2).

---

### Task 1: Project skeleton and quality pipeline

**Files:**
- Create: `pyproject.toml`, `.python-version`, `.gitignore`, `README.md`, `Makefile`, `.github/workflows/ci.yml`, `scripts/check_mutation_score.py`, `src/hybrid_check/__init__.py`, `src/hybrid_check/cli.py`, `tests/test_cli.py`, `tests/test_check_mutation_score.py`

**Interfaces:**
- Produces: `hybrid_check.cli.main(argv: Sequence[str] | None = None) -> int`, `hybrid_check.cli.build_parser() -> argparse.ArgumentParser`; Make targets `check`, `mutation`, `dogfood`, `tools`.

- [ ] **Step 1: Initialize the repository and project files**

```bash
git init --initial-branch=main
```

`.python-version`:
```
3.12
```

`.gitignore`:
```
.venv/
__pycache__/
.coverage
.tools/
mutants/
.hybrid-check/cache.json
```

`README.md`:
```markdown
# hybrid-check

Static heuristics find candidates; an LLM triages them against project-specific rules.

Design: [docs/superpowers/specs/2026-12-19-hybrid-check-design.md](docs/superpowers/specs/2026-12-19-hybrid-check-design.md)

## Development

    make check      # format, lint, types, tests (100% branch coverage), audit, secrets, workflows
    make mutation   # mutation score >= 85%
    make dogfood    # runs hybrid-check on itself (downloads pinned opengrep into .tools/)
```

`pyproject.toml`:
```toml
[project]
name = "hybrid-check"
version = "0.1.0"
description = "Static heuristics find candidates; an LLM triages them against project rules."
readme = "README.md"
requires-python = ">=3.12"
dependencies = []

[project.scripts]
hybrid-check = "hybrid_check.cli:main"

[build-system]
requires = ["uv_build>=0.9.9,<0.10.0"]
build-backend = "uv_build"

[tool.ruff]
target-version = "py312"
line-length = 100
extend-exclude = [".hybrid-check/rules"]  # opengrep rule tests: deliberate violations

[tool.ruff.lint]
select = ["ALL"]
ignore = [
    "D1",      # docstrings are optional
    "D203",    # conflicts with D211
    "D213",    # conflicts with D212
    "COM812",  # conflicts with the formatter
    "S603",    # every subprocess call is argv-based; audited by the shell-injection dogfood rule
    "S607",    # tools are resolved from PATH by design
]

[tool.ruff.lint.per-file-ignores]
"tests/**" = ["S101", "PLR2004", "INP001"]
"scripts/**" = ["INP001"]
".hybrid-check/scripts/**" = ["INP001"]

[tool.ruff.lint.mccabe]
max-complexity = 10

[tool.basedpyright]
typeCheckingMode = "recommended"
pythonVersion = "3.12"
include = ["src", "tests", "scripts", ".hybrid-check/scripts"]
exclude = ["**/__pycache__", ".hybrid-check/rules"]
extraPaths = ["tests"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = ["--strict-markers", "-ra"]

[tool.coverage.run]
branch = true
source = ["hybrid_check"]

[tool.coverage.report]
fail_under = 100
show_missing = true
skip_covered = true

[tool.mutmut]
source_paths = ["src/"]
pytest_add_cli_args_test_selection = ["tests/"]
```

```bash
uv add --dev basedpyright==1.40.2 coverage mutmut==3.10.0 pytest ruff==0.17.8
```

`src/hybrid_check/__init__.py`: empty file.

- [ ] **Step 2: Write the failing CLI test**

`tests/test_cli.py`:
```python
import pytest

from hybrid_check.cli import main


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        _ = main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == "hybrid-check 0.1.0\n"


def test_no_arguments_does_nothing() -> None:
    assert main([]) == 0
```

Run: `uv run pytest tests/test_cli.py -v` → FAIL (`ModuleNotFoundError: hybrid_check.cli`).

- [ ] **Step 3: Implement the CLI stub**

`src/hybrid_check/cli.py`:
```python
import argparse
from collections.abc import Sequence
from importlib.metadata import version


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hybrid-check",
        description="Static heuristics find candidates; an LLM triages them against project rules.",
    )
    _ = parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('hybrid-check')}"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _ = build_parser().parse_args(argv)
    return 0
```

Run: `uv run pytest tests/test_cli.py -v` → PASS.

- [ ] **Step 4: Mutation score gate script, test first**

`tests/test_check_mutation_score.py`:
```python
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "check_mutation_score.py"


def run(tmp_path: Path, stats: dict[str, int]) -> subprocess.CompletedProcess[str]:
    stats_file = tmp_path / "stats.json"
    _ = stats_file.write_text(json.dumps(stats), encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(stats_file), "85"],
        capture_output=True,
        text=True,
        check=False,
    )


def test_passes_at_threshold(tmp_path: Path) -> None:
    result = run(tmp_path, {"killed": 85, "survived": 15, "total": 100, "skipped": 0})
    assert result.returncode == 0
    assert result.stdout == "mutation score: 85.0% (minimum 85%)\n"


def test_skipped_mutants_do_not_count(tmp_path: Path) -> None:
    result = run(tmp_path, {"killed": 80, "survived": 20, "total": 110, "skipped": 10})
    assert result.returncode == 1
    assert "80.0%" in result.stdout


def test_no_mutants_is_an_error(tmp_path: Path) -> None:
    result = run(tmp_path, {"killed": 0, "survived": 0, "total": 0, "skipped": 0})
    assert result.returncode == 1
    assert "no mutants" in result.stderr
```

Run: `uv run pytest tests/test_check_mutation_score.py -v` → FAIL (script missing).

`scripts/check_mutation_score.py`:
```python
import json
import sys
from pathlib import Path
from typing import cast


def main(stats_path: str, minimum: str) -> int:
    stats = cast("dict[str, int]", json.loads(Path(stats_path).read_text(encoding="utf-8")))
    considered = stats["total"] - stats["skipped"]
    if considered <= 0:
        _ = sys.stderr.write("no mutants were generated; check [tool.mutmut] source_paths\n")
        return 1
    score = 100 * stats["killed"] / considered
    _ = sys.stdout.write(f"mutation score: {score:.1f}% (minimum {float(minimum):.0f}%)\n")
    return 0 if score >= float(minimum) else 1


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:3]))
```

Run: `uv run pytest tests/test_check_mutation_score.py -v` → PASS.

- [ ] **Step 5: Makefile**

`Makefile`:
```make
OPENGREP_VERSION := 2.2.0
OPENGREP_SHA256 := c5c4eaa125fb86348107e90faedee4fb8dfcd69b02eede3d035a7dd798e73a74
GITLEAKS_VERSION := 8.30.1
GITLEAKS_SHA256 := 551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb
TOOLS := $(CURDIR)/.tools
export PATH := $(TOOLS):$(PATH)

.PHONY: check lint types test audit secrets workflows tools mutation dogfood

check: lint types test audit secrets workflows

lint:
	uv run ruff format --check
	uv run ruff check

types:
	uv run basedpyright

test:
	uv run coverage run -m pytest
	uv run coverage report

audit:
	mkdir -p $(TOOLS)
	uv export --frozen --no-emit-project --format requirements-txt --output-file $(TOOLS)/audit.txt
	uvx pip-audit@2.10.1 --strict --require-hashes --disable-pip -r $(TOOLS)/audit.txt

secrets: $(TOOLS)/gitleaks
	gitleaks git --no-banner --redact .

workflows:
	uvx zizmor@1.33.1 --offline .github/workflows

tools: $(TOOLS)/opengrep $(TOOLS)/gitleaks

$(TOOLS)/opengrep:
	mkdir -p $(TOOLS)
	curl -fsSL -o $@.tmp https://github.com/opengrep/opengrep/releases/download/v$(OPENGREP_VERSION)/opengrep_linux_x86
	echo "$(OPENGREP_SHA256)  $@.tmp" | sha256sum -c -
	chmod +x $@.tmp && mv $@.tmp $@

$(TOOLS)/gitleaks:
	mkdir -p $(TOOLS)
	curl -fsSL -o $(TOOLS)/gitleaks.tar.gz https://github.com/gitleaks/gitleaks/releases/download/v$(GITLEAKS_VERSION)/gitleaks_$(GITLEAKS_VERSION)_linux_x64.tar.gz
	echo "$(GITLEAKS_SHA256)  $(TOOLS)/gitleaks.tar.gz" | sha256sum -c -
	tar -xzf $(TOOLS)/gitleaks.tar.gz -C $(TOOLS) gitleaks
	rm $(TOOLS)/gitleaks.tar.gz

mutation:
	uv run mutmut run
	uv run mutmut export-cicd-stats
	uv run python scripts/check_mutation_score.py mutants/mutmut-cicd-stats.json 85

dogfood: $(TOOLS)/opengrep
	opengrep test .hybrid-check/rules
	uv run hybrid-check scan
```

(`dogfood` becomes runnable in Task 9; `mutation` in Task 2, once there is code to mutate.)

- [ ] **Step 6: CI workflow**

`.github/workflows/ci.yml`:
```yaml
name: ci

on:
  push:
    branches: [main]
  pull_request:

permissions: {}

jobs:
  check:
    runs-on: ubuntu-24.04
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
      - run: uv sync --locked
      - run: make check
      - run: make dogfood

  mutation:
    runs-on: ubuntu-24.04
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
      - run: uv sync --locked
      - run: make mutation
```

- [ ] **Step 7: Run the gates**

Run: `make check`
Expected: every target passes. Fix lint/type findings in the files of this task until it does (zizmor findings are fixed in the workflow, not suppressed).

- [ ] **Step 8: Commit**

```bash
git add -A
git commit -m "Add project skeleton and quality pipeline"
```

---

### Task 2: Candidate model and hc-json validation

**Files:**
- Create: `src/hybrid_check/model.py`, `tests/test_model.py`

**Interfaces:**
- Produces:
  - `type Severity = Literal["error", "warning", "info"]`, `type Status = Literal["violation", "ok", "uncertain", "untriaged", "dismissed"]`
  - `SEVERITIES: tuple[Severity, ...]`, `STATUSES: tuple[Status, ...]` (report order)
  - `class CandidateError(ValueError)`
  - `@dataclass(frozen=True) Candidate(source, rule_id, path, start_line, end_line, message, prompt: str | None = None, severity: Severity | None = None)`
  - `@dataclass(frozen=True) Finding(candidate: Candidate, prompt: str, severity: Severity, status: Status, reason: str)`
  - `severity_or_none(value: str) -> Severity | None`
  - `normalize_path(raw: str, root: Path) -> str`
  - `candidate_from_dict(record: object, *, source: str, root: Path) -> Candidate`

- [ ] **Step 1: Write the failing tests**

`tests/test_model.py`:
```python
import re
from pathlib import Path

import pytest

from hybrid_check.model import (
    Candidate,
    CandidateError,
    candidate_from_dict,
    normalize_path,
    severity_or_none,
)

ROOT = Path("/repo")


def test_minimal_record_gets_defaults() -> None:
    record = {"rule_id": "r1", "path": "src/a.py", "start_line": 3}
    assert candidate_from_dict(record, source="tool", root=ROOT) == Candidate(
        source="tool", rule_id="r1", path="src/a.py", start_line=3, end_line=3, message=""
    )


def test_full_record() -> None:
    record = {
        "rule_id": "r1",
        "path": "/repo/src/a.py",
        "start_line": 3,
        "end_line": 9,
        "message": "m",
        "prompt": "q?",
        "severity": "error",
    }
    assert candidate_from_dict(record, source="tool", root=ROOT) == Candidate(
        source="tool",
        rule_id="r1",
        path="src/a.py",
        start_line=3,
        end_line=9,
        message="m",
        prompt="q?",
        severity="error",
    )


def test_empty_prompt_means_no_prompt() -> None:
    record = {"rule_id": "r", "path": "a.py", "start_line": 1, "prompt": ""}
    assert candidate_from_dict(record, source="t", root=ROOT).prompt is None


@pytest.mark.parametrize(
    ("record", "error"),
    [
        ("nope", "expected an object, got str"),
        ({"rule_id": "r", "path": "a.py", "start_line": 1, "promt": "q"}, "unknown field(s) promt"),
        ({"path": "a.py", "start_line": 1}, "rule_id: expected a non-empty string"),
        ({"rule_id": "", "path": "a.py", "start_line": 1}, "rule_id: expected a non-empty string"),
        ({"rule_id": "r", "start_line": 1}, "path: expected a non-empty string"),
        ({"rule_id": "r", "path": "a.py"}, "start_line: expected a positive integer, got None"),
        ({"rule_id": "r", "path": "a.py", "start_line": 0}, "start_line: expected a positive integer, got 0"),
        ({"rule_id": "r", "path": "a.py", "start_line": True}, "got True"),
        ({"rule_id": "r", "path": "a.py", "start_line": "3"}, "got '3'"),
        ({"rule_id": "r", "path": "a.py", "start_line": 5, "end_line": 4}, "end_line 4 is before start_line 5"),
        ({"rule_id": "r", "path": "a.py", "start_line": 1, "message": 3}, "message: expected a string"),
        (
            {"rule_id": "r", "path": "a.py", "start_line": 1, "severity": "fatal"},
            "severity: expected one of error, warning, info, got 'fatal'",
        ),
    ],
)
def test_invalid_records_name_the_problem(record: object, error: str) -> None:
    with pytest.raises(CandidateError, match=re.escape(error)):
        _ = candidate_from_dict(record, source="t", root=ROOT)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("src/a.py", "src/a.py"),
        ("./src/a.py", "src/a.py"),
        ("/repo/src/a.py", "src/a.py"),
        ("file:///repo/my%20dir/a.py", "my dir/a.py"),
        ("/elsewhere/a.py", "/elsewhere/a.py"),
    ],
)
def test_normalize_path(raw: str, expected: str) -> None:
    assert normalize_path(raw, ROOT) == expected


def test_severity_or_none() -> None:
    assert severity_or_none("info") == "info"
    assert severity_or_none("INFO") is None
```

Run: `uv run pytest tests/test_model.py -v` → FAIL (module missing).

- [ ] **Step 2: Implement**

`src/hybrid_check/model.py`:
```python
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast
from urllib.parse import unquote, urlparse

type Severity = Literal["error", "warning", "info"]
type Status = Literal["violation", "ok", "uncertain", "untriaged", "dismissed"]

SEVERITIES: tuple[Severity, ...] = ("error", "warning", "info")
STATUSES: tuple[Status, ...] = ("violation", "uncertain", "untriaged", "ok", "dismissed")
_FIELDS = frozenset(
    {"rule_id", "path", "start_line", "end_line", "message", "prompt", "severity"}
)


class CandidateError(ValueError):
    pass


@dataclass(frozen=True)
class Candidate:
    source: str
    rule_id: str
    path: str
    start_line: int
    end_line: int
    message: str
    prompt: str | None = None
    severity: Severity | None = None


@dataclass(frozen=True)
class Finding:
    candidate: Candidate
    prompt: str
    severity: Severity
    status: Status
    reason: str


def severity_or_none(value: str) -> Severity | None:
    for severity in SEVERITIES:
        if severity == value:
            return severity
    return None


def normalize_path(raw: str, root: Path) -> str:
    if raw.startswith("file://"):
        raw = unquote(urlparse(raw).path)
    path = Path(raw)
    if path.is_absolute() and path.is_relative_to(root):
        path = path.relative_to(root)
    return path.as_posix()


def candidate_from_dict(record: object, *, source: str, root: Path) -> Candidate:
    if not isinstance(record, dict):
        msg = f"expected an object, got {type(record).__name__}"
        raise CandidateError(msg)
    fields = cast("dict[str, object]", record)
    unknown = sorted(set(fields) - _FIELDS)
    if unknown:
        msg = f"unknown field(s) {', '.join(unknown)}; allowed: {', '.join(sorted(_FIELDS))}"
        raise CandidateError(msg)
    start = _line(fields, "start_line", None)
    end = _line(fields, "end_line", start)
    if end < start:
        msg = f"end_line {end} is before start_line {start}"
        raise CandidateError(msg)
    severity = _text(fields, "severity", required=False)
    if severity and severity_or_none(severity) is None:
        msg = f"severity: expected one of {', '.join(SEVERITIES)}, got {severity!r}"
        raise CandidateError(msg)
    return Candidate(
        source=source,
        rule_id=_text(fields, "rule_id", required=True),
        path=normalize_path(_text(fields, "path", required=True), root),
        start_line=start,
        end_line=end,
        message=_text(fields, "message", required=False),
        prompt=_text(fields, "prompt", required=False) or None,
        severity=severity_or_none(severity),
    )


def _text(fields: dict[str, object], name: str, *, required: bool) -> str:
    value = fields.get(name)
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value):
        expected = "a non-empty string" if required else "a string"
        msg = f"{name}: expected {expected}"
        raise CandidateError(msg)
    return value


def _line(fields: dict[str, object], name: str, default: int | None) -> int:
    value = fields.get(name)
    if value is None and default is not None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        msg = f"{name}: expected a positive integer, got {value!r}"
        raise CandidateError(msg)
    return value
```

Run: `uv run pytest tests/test_model.py -v` → PASS.

- [ ] **Step 3: First mutation run**

Run: `make mutation`
Expected: `mutation score: ... (minimum 85%)` and exit 0. Surviving mutants in `model.py` mean a missing assertion: add the test that kills them (`uv run mutmut results` lists them, `uv run mutmut show <name>` shows the diff).

- [ ] **Step 4: Gates and commit**

Run: `make check` → PASS.

```bash
git add -A
git commit -m "Add candidate model and hc-json validation"
```

---

### Task 3: Built-in parsers

**Files:**
- Create: `src/hybrid_check/parsers.py`, `tests/test_parsers.py`, `tests/fixtures/opengrep.json`, `tests/fixtures/opengrep-invalid-rule.json`, `tests/fixtures/ruff.sarif`, `tests/fixtures/phpstan.json`, `tests/fixtures/phpstan-clean.json`, `tests/fixtures/eslint.json`

**Interfaces:**
- Produces: `type Parser = Callable[[str], object]`; `PARSERS: dict[str, Parser]` with keys `hc-json`, `opengrep-json`, `sarif`, `phpstan-json`, `eslint-json`. Each parser returns hc-json shaped dicts with raw paths (normalization happens in `model.candidate_from_dict`) and raises `ValueError`/`TypeError`/`KeyError` on unexpected input.

- [ ] **Step 1: Fixtures**

`tests/fixtures/opengrep.json` (shape captured from opengrep 2.2.0):
```json
{
  "version": "2.2.0",
  "results": [
    {
      "check_id": "hybrid-check.rules.no-silent-drop",
      "path": "src/a.py",
      "start": {"line": 2, "col": 12, "offset": 30},
      "end": {"line": 4, "col": 43, "offset": 61},
      "extra": {
        "message": "Candidates or findings are filtered here",
        "metadata": {"triage": "Is a candidate dropped silently?"},
        "severity": "WARNING",
        "lines": "..."
      }
    },
    {
      "check_id": "plain-rule",
      "path": "src/b.py",
      "start": {"line": 7, "col": 1, "offset": 0},
      "end": {"line": 7, "col": 9, "offset": 8},
      "extra": {"message": "no metadata", "metadata": {}, "severity": "ERROR"}
    }
  ],
  "errors": [{"level": "warn", "type": "PartialParsing", "message": "ignored"}],
  "paths": {"scanned": ["src/a.py", "src/b.py"]}
}
```

`tests/fixtures/opengrep-invalid-rule.json` (opengrep exits 0 for this):
```json
{
  "version": "2.2.0",
  "results": [],
  "errors": [
    {"code": 4, "level": "error", "type": "InvalidRuleSchemaError", "message": "Invalid rule schema: missing languages"}
  ]
}
```

`tests/fixtures/ruff.sarif` (shape from ruff 0.17.8):
```json
{
  "version": "2.1.0",
  "runs": [
    {
      "tool": {"driver": {"name": "ruff"}},
      "results": [
        {
          "level": "error",
          "locations": [
            {
              "physicalLocation": {
                "artifactLocation": {"uri": "file:///repo/src/a.py"},
                "region": {"startLine": 4, "endLine": 4, "startColumn": 5, "endColumn": 6}
              }
            }
          ],
          "message": {"text": "`f` is too complex (7 > 6)"},
          "ruleId": "C901"
        },
        {
          "level": "note",
          "locations": [
            {"physicalLocation": {"artifactLocation": {"uri": "src/b.py"}, "region": {"startLine": 2}}}
          ],
          "message": {"text": "no end line"},
          "rule": {"id": "X1"}
        }
      ]
    }
  ]
}
```

`tests/fixtures/phpstan.json`:
```json
{
  "totals": {"errors": 0, "file_errors": 2},
  "files": {
    "/repo/src/Handler.php": {
      "errors": 2,
      "messages": [
        {"message": "Parameter $cmd has object type.", "line": 12, "ignorable": true, "identifier": "app.handlerScalars"},
        {"message": "File-level problem.", "line": null, "ignorable": true}
      ]
    }
  },
  "errors": []
}
```

`tests/fixtures/phpstan-clean.json`:
```json
{"totals": {"errors": 0, "file_errors": 0}, "files": [], "errors": []}
```

`tests/fixtures/eslint.json`:
```json
[
  {
    "filePath": "/repo/web/a.js",
    "messages": [
      {"ruleId": "no-restricted-syntax", "severity": 2, "message": "Banned", "line": 3, "endLine": 5},
      {"ruleId": "max-depth", "severity": 1, "message": "Too deep", "line": 8, "endLine": null},
      {"ruleId": null, "fatal": true, "severity": 2, "message": "Parsing error"}
    ]
  },
  {"filePath": "/repo/web/clean.js", "messages": []}
]
```

- [ ] **Step 2: Write the failing tests**

`tests/test_parsers.py`:
```python
import json
from pathlib import Path

import pytest

from hybrid_check.parsers import PARSERS

FIXTURES = Path(__file__).parent / "fixtures"


def parse(fmt: str, fixture: str) -> object:
    return PARSERS[fmt]((FIXTURES / fixture).read_text(encoding="utf-8"))


def test_opengrep_strips_path_prefix_and_reads_metadata() -> None:
    assert parse("opengrep-json", "opengrep.json") == [
        {
            "rule_id": "no-silent-drop",
            "path": "src/a.py",
            "start_line": 2,
            "end_line": 4,
            "message": "Candidates or findings are filtered here",
            "prompt": "Is a candidate dropped silently?",
            "severity": "warning",
        },
        {
            "rule_id": "plain-rule",
            "path": "src/b.py",
            "start_line": 7,
            "end_line": 7,
            "message": "no metadata",
            "severity": "error",
        },
    ]


def test_opengrep_errors_fail_even_with_exit_code_zero() -> None:
    with pytest.raises(ValueError, match="opengrep reported 1 error"):
        _ = parse("opengrep-json", "opengrep-invalid-rule.json")


def test_sarif() -> None:
    assert parse("sarif", "ruff.sarif") == [
        {
            "rule_id": "C901",
            "path": "file:///repo/src/a.py",
            "start_line": 4,
            "end_line": 4,
            "message": "`f` is too complex (7 > 6)",
            "severity": "error",
        },
        {
            "rule_id": "X1",
            "path": "src/b.py",
            "start_line": 2,
            "end_line": 2,
            "message": "no end line",
            "severity": "info",
        },
    ]


def test_sarif_result_without_location_is_an_error() -> None:
    log = {"runs": [{"results": [{"ruleId": "R", "locations": [], "message": {"text": "m"}}]}]}
    with pytest.raises(ValueError, match="'R' has no location"):
        _ = PARSERS["sarif"](json.dumps(log))


def test_phpstan() -> None:
    assert parse("phpstan-json", "phpstan.json") == [
        {
            "rule_id": "app.handlerScalars",
            "path": "/repo/src/Handler.php",
            "start_line": 12,
            "message": "Parameter $cmd has object type.",
        },
        {
            "rule_id": "phpstan",
            "path": "/repo/src/Handler.php",
            "start_line": 1,
            "message": "File-level problem.",
        },
    ]


def test_phpstan_empty_files_array_means_no_findings() -> None:
    assert parse("phpstan-json", "phpstan-clean.json") == []


def test_phpstan_general_errors_fail() -> None:
    with pytest.raises(ValueError, match="phpstan reported 1 error"):
        _ = PARSERS["phpstan-json"](json.dumps({"files": [], "errors": ["Config not found"]}))


def test_eslint() -> None:
    assert parse("eslint-json", "eslint.json") == [
        {
            "rule_id": "no-restricted-syntax",
            "path": "/repo/web/a.js",
            "start_line": 3,
            "end_line": 5,
            "message": "Banned",
            "severity": "error",
        },
        {
            "rule_id": "max-depth",
            "path": "/repo/web/a.js",
            "start_line": 8,
            "end_line": 8,
            "message": "Too deep",
            "severity": "warning",
        },
        {
            "rule_id": "eslint-fatal",
            "path": "/repo/web/a.js",
            "start_line": 1,
            "end_line": 1,
            "message": "Parsing error",
            "severity": "error",
        },
    ]


def test_hc_json_is_passed_through() -> None:
    assert PARSERS["hc-json"]('[{"rule_id": "r"}]') == [{"rule_id": "r"}]


@pytest.mark.parametrize(
    ("fmt", "text", "error"),
    [
        ("opengrep-json", "[]", "opengrep output: expected a JSON object, got list"),
        ("opengrep-json", '{"results": {}}', "results: expected a JSON array, got dict"),
        ("opengrep-json", '{"results": [{"check_id": 3}]}', "check_id: expected a string, got int"),
        ("sarif", "{}", "runs: expected a JSON array, got NoneType"),
        ("eslint-json", "{}", "eslint output: expected a JSON array, got dict"),
        ("hc-json", "not json", "Expecting value"),
    ],
)
def test_unexpected_shapes_raise(fmt: str, text: str, error: str) -> None:
    with pytest.raises((TypeError, ValueError), match=error):
        _ = PARSERS[fmt](text)
```

Run: `uv run pytest tests/test_parsers.py -v` → FAIL (module missing).

- [ ] **Step 3: Implement**

`src/hybrid_check/parsers.py`:
```python
import json
from collections.abc import Callable
from typing import cast

type Parser = Callable[[str], object]
type Record = dict[str, object]

_ESLINT_ERROR = 2
_SEVERITY_WORDS = {
    "critical": "error",
    "error": "error",
    "high": "error",
    "medium": "warning",
    "warning": "warning",
    "info": "info",
    "low": "info",
    "note": "info",
}


def parse_hc_json(stdout: str) -> object:
    return _json(stdout)


def parse_opengrep(stdout: str) -> list[Record]:
    report = _object(_json(stdout), "opengrep output")
    errors = [
        error
        for error in _array(report.get("errors", []), "errors")
        if _object(error, "error").get("level") == "error"
    ]
    if errors:
        first = _object(errors[0], "error")
        msg = f"opengrep reported {len(errors)} error(s), first: {first.get('message')}"
        raise ValueError(msg)
    records: list[Record] = []
    for item in _array(report.get("results"), "results"):
        result = _object(item, "result")
        extra = _object(result.get("extra", {}), "extra")
        record: Record = {
            # opengrep prefixes ids with the rule file's directory: "hybrid-check.rules.<id>"
            "rule_id": _string(result.get("check_id"), "check_id").rsplit(".", 1)[-1],
            "path": result.get("path"),
            "start_line": _object(result.get("start"), "start").get("line"),
            "end_line": _object(result.get("end"), "end").get("line"),
            "message": extra.get("message", ""),
        }
        prompt = _object(extra.get("metadata", {}), "metadata").get("triage")
        if prompt is not None:
            record["prompt"] = prompt
        _add_severity(record, extra.get("severity"))
        records.append(record)
    return records


def parse_sarif(stdout: str) -> list[Record]:
    log = _object(_json(stdout), "sarif log")
    records: list[Record] = []
    for run in _array(log.get("runs"), "runs"):
        for item in _array(_object(run, "run").get("results", []), "results"):
            result = _object(item, "result")
            locations = _array(result.get("locations"), "locations")
            if not locations:
                msg = f"result {result.get('ruleId')!r} has no location"
                raise ValueError(msg)
            physical = _object(
                _object(locations[0], "location").get("physicalLocation"), "physicalLocation"
            )
            region = _object(physical.get("region", {}), "region")
            start = region.get("startLine", 1)
            record: Record = {
                "rule_id": result.get("ruleId") or _object(result.get("rule"), "rule").get("id"),
                "path": _object(physical.get("artifactLocation"), "artifactLocation").get("uri"),
                "start_line": start,
                "end_line": region.get("endLine", start),
                "message": _object(result.get("message", {}), "message").get("text", ""),
            }
            _add_severity(record, result.get("level"))
            records.append(record)
    return records


def parse_phpstan(stdout: str) -> list[Record]:
    report = _object(_json(stdout), "phpstan output")
    general = _array(report.get("errors", []), "errors")
    if general:
        msg = f"phpstan reported {len(general)} error(s), first: {general[0]}"
        raise ValueError(msg)
    raw_files = report.get("files", {})
    # PHP encodes an empty map as [], which is what phpstan prints when there are no errors
    files: dict[str, object] = {} if raw_files == [] else _object(raw_files, "files")
    records: list[Record] = []
    for path, entry in files.items():
        for item in _array(_object(entry, "file").get("messages"), "messages"):
            message = _object(item, "message")
            records.append(
                {
                    "rule_id": message.get("identifier") or "phpstan",
                    "path": path,
                    "start_line": message.get("line") or 1,
                    "message": message.get("message", ""),
                }
            )
    return records


def parse_eslint(stdout: str) -> list[Record]:
    records: list[Record] = []
    for item in _array(_json(stdout), "eslint output"):
        file = _object(item, "file result")
        for entry in _array(file.get("messages", []), "messages"):
            message = _object(entry, "message")
            line = message.get("line") or 1
            records.append(
                {
                    "rule_id": message.get("ruleId") or "eslint-fatal",
                    "path": file.get("filePath"),
                    "start_line": line,
                    "end_line": message.get("endLine") or line,
                    "message": message.get("message", ""),
                    "severity": "error" if message.get("severity") == _ESLINT_ERROR else "warning",
                }
            )
    return records


PARSERS: dict[str, Parser] = {
    "hc-json": parse_hc_json,
    "opengrep-json": parse_opengrep,
    "sarif": parse_sarif,
    "phpstan-json": parse_phpstan,
    "eslint-json": parse_eslint,
}


def _add_severity(record: Record, word: object) -> None:
    severity = _SEVERITY_WORDS.get(word.lower()) if isinstance(word, str) else None
    if severity is not None:
        record["severity"] = severity


def _json(text: str) -> object:
    return cast("object", json.loads(text))


def _object(value: object, what: str) -> dict[str, object]:
    if not isinstance(value, dict):
        msg = f"{what}: expected a JSON object, got {type(value).__name__}"
        raise TypeError(msg)
    return cast("dict[str, object]", value)


def _array(value: object, what: str) -> list[object]:
    if not isinstance(value, list):
        msg = f"{what}: expected a JSON array, got {type(value).__name__}"
        raise TypeError(msg)
    return cast("list[object]", value)


def _string(value: object, what: str) -> str:
    if not isinstance(value, str):
        msg = f"{what}: expected a string, got {type(value).__name__}"
        raise TypeError(msg)
    return value
```

Run: `uv run pytest tests/test_parsers.py -v` → PASS.

- [ ] **Step 4: Gates and commit**

Run: `make check` → PASS.

```bash
git add -A
git commit -m "Add built-in parsers for opengrep, SARIF, phpstan, eslint and hc-json"
```

---

### Task 4: Configuration and rule matching

**Files:**
- Create: `src/hybrid_check/config.py`, `tests/test_config.py`
- Modify: `pyproject.toml` (runtime dependency)

**Interfaces:**
- Consumes: `model.Candidate`, `model.Finding`, `model.Severity`, `model.SEVERITIES`, `model.severity_or_none`.
- Produces:
  - `FILES_TOKEN = "{files}"`, `class ConfigError(ValueError)`
  - `@dataclass(frozen=True) SourceConfig(name: str, cmd: tuple[str, ...] = (), parser: str = "", python: str = "", include: tuple[str, ...] = (), options: dict[str, object] = {})` — `parser` holds the YAML `format` (built-in name or `file.py:fn` / `module:fn`); exactly one of `cmd`/`python` is set.
  - `@dataclass(frozen=True) RuleConfig(rule_id, source, match_id, prompt, severity: Severity)`
  - `@dataclass(frozen=True) Config(root: Path, context: str, sources: tuple[SourceConfig, ...], rules: tuple[RuleConfig, ...])`
  - `load_config(path: Path) -> Config`
  - `apply_rules(candidates: list[Candidate], rules: tuple[RuleConfig, ...]) -> tuple[list[Finding], Counter[str]]` — findings are `untriaged` with reason `no-triage`; the counter is keyed `source:rule_id`.

- [ ] **Step 1: Runtime dependency**

```bash
uv add pyyaml
uv add --dev types-pyyaml
```

- [ ] **Step 2: Write the failing tests**

`tests/test_config.py`:
```python
import re
from pathlib import Path

import pytest

from hybrid_check.config import (
    Config,
    ConfigError,
    RuleConfig,
    SourceConfig,
    apply_rules,
    load_config,
)
from hybrid_check.model import Candidate, Finding

VALID = """
context: |
  Hexagonal architecture.
sources:
  opengrep:
    cmd: "opengrep scan --json --config '.hybrid-check/rules' {files}"
    format: opengrep-json
    include: ["*.php"]
  layers:
    python: "checks/layers.py:run"
    options: {root: src}
rules:
  no-query-in-loop:
    match: {source: opengrep, id: query-in-loop}
    prompt: "Is it a real query?"
  strict:
    match: {source: layers, id: layering}
    severity: error
    prompt: "Wrong layer?"
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".hybrid-check.yml"
    _ = path.write_text(text, encoding="utf-8")
    return path


def test_valid_config(tmp_path: Path) -> None:
    assert load_config(write(tmp_path, VALID)) == Config(
        root=tmp_path.resolve(),
        context="Hexagonal architecture.\n",
        sources=(
            SourceConfig(
                name="opengrep",
                cmd=("opengrep", "scan", "--json", "--config", ".hybrid-check/rules", "{files}"),
                parser="opengrep-json",
                include=("*.php",),
            ),
            SourceConfig(name="layers", python="checks/layers.py:run", options={"root": "src"}),
        ),
        rules=(
            RuleConfig(
                rule_id="no-query-in-loop",
                source="opengrep",
                match_id="query-in-loop",
                prompt="Is it a real query?",
                severity="warning",
            ),
            RuleConfig(
                rule_id="strict",
                source="layers",
                match_id="layering",
                prompt="Wrong layer?",
                severity="error",
            ),
        ),
    )


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read config"):
        _ = load_config(tmp_path / "missing.yml")


def test_invalid_yaml(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="invalid YAML"):
        _ = load_config(write(tmp_path, "sources: [unclosed"))


SOURCE = "sources:\n  t:\n    "


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("", "config: required"),
        ("- a", "config: expected a mapping"),
        ("sources: {}", "sources: define at least one source"),
        ("extra: 1\nsources: {}", "config: unknown key(s) extra"),
        ("context: 3\n" + SOURCE + "{cmd: x, format: sarif}", "context: expected a string"),
        ("sources: {1: {cmd: x, format: sarif}}", "sources: keys must be strings, got 1"),
        (SOURCE + "{cmd: x, python: 'a.py:f'}", "sources.t: set exactly one of 'cmd' or 'python'"),
        (SOURCE + "{format: sarif}", "sources.t: set exactly one of 'cmd' or 'python'"),
        (SOURCE + "{cmd: x, format: sarif, typo: 1}", "sources.t: unknown key(s) typo"),
        (SOURCE + "{cmd: x}", "sources.t.format: required with 'cmd'"),
        (SOURCE + "{cmd: 'x --f={files}', format: sarif}", "{files} must be a separate argument"),
        (SOURCE + "{cmd: 'x \"open', format: sarif}", "sources.t.cmd: No closing quotation"),
        (SOURCE + "{cmd: '  ', format: sarif}", "sources.t.cmd: must not be empty"),
        (SOURCE + "{cmd: [x], format: sarif}", "sources.t.cmd: expected a string"),
        (SOURCE + "{cmd: x, format: sarif, include: '*.py'}", "sources.t.include: expected a list"),
        (SOURCE + "{cmd: x, format: sarif, include: [3]}", "sources.t.include[0]: expected a string"),
        (SOURCE + "{cmd: x, format: sarif, options: {}}", "sources.t.options: only allowed with 'python'"),
        (SOURCE + "{python: nofunction}", "sources.t.python: expected 'path/to/file.py:function'"),
        (SOURCE + "{python: 'a.py:'}", "sources.t.python: expected 'path/to/file.py:function'"),
        (SOURCE + "{python: 'a.py:f', format: sarif}", "sources.t.format: not allowed with 'python'"),
        (SOURCE + "{python: 'a.py:f', options: [1]}", "sources.t.options: expected a mapping"),
    ],
)
def test_invalid_sources(tmp_path: Path, text: str, error: str) -> None:
    with pytest.raises(ConfigError, match=re.escape(error)):
        _ = load_config(write(tmp_path, text))


RULES = SOURCE + "{cmd: x, format: sarif}\nrules:\n  r:\n    "


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (RULES + "{prompt: q}", "rules.r.match: required"),
        (RULES + "{match: {source: t, id: x, extra: 1}, prompt: q}", "rules.r.match: unknown key(s) extra"),
        (RULES + "{match: {source: nope, id: x}, prompt: q}", "rules.r.match.source: unknown source 'nope'; defined: t"),
        (RULES + "{match: {source: t}, prompt: q}", "rules.r.match.id: required"),
        (RULES + "{match: {source: t, id: x}}", "rules.r.prompt: required"),
        (RULES + "{match: {source: t, id: x}, prompt: ' '}", "rules.r.prompt: must not be empty"),
        (RULES + "{match: {source: t, id: x}, prompt: q, severity: fatal}", "rules.r.severity: expected one of error, warning, info, got 'fatal'"),
        (RULES + "{match: {source: t, id: x}, prompt: q, sev: error}", "rules.r: unknown key(s) sev"),
        (
            RULES + "{match: {source: t, id: x}, prompt: q}\n  r2:\n    {match: {source: t, id: x}, prompt: q}",
            "rules.r2.match: same source and id as rules.r",
        ),
    ],
)
def test_invalid_rules(tmp_path: Path, text: str, error: str) -> None:
    with pytest.raises(ConfigError, match=re.escape(error)):
        _ = load_config(write(tmp_path, text))


def candidate(source: str, rule_id: str, **extra: str) -> Candidate:
    return Candidate(
        source=source,
        rule_id=rule_id,
        path="a.py",
        start_line=1,
        end_line=1,
        message="m",
        prompt=extra.get("prompt"),
        severity="error" if extra.get("severity") == "error" else None,
    )


RULE = RuleConfig(rule_id="r", source="tool", match_id="x", prompt="rule?", severity="info")


def test_rule_overrides_candidate_prompt_and_severity() -> None:
    found = candidate("tool", "x", prompt="own?", severity="error")
    findings, dropped = apply_rules([found], (RULE,))
    assert findings == [
        Finding(candidate=found, prompt="rule?", severity="info", status="untriaged", reason="no-triage")
    ]
    assert not dropped


def test_candidate_prompt_and_severity_are_used_without_rule() -> None:
    with_severity = candidate("tool", "y", prompt="own?", severity="error")
    without_severity = candidate("tool", "z", prompt="own?")
    findings, _ = apply_rules([with_severity, without_severity], (RULE,))
    assert [(f.prompt, f.severity) for f in findings] == [("own?", "error"), ("own?", "warning")]


def test_candidates_without_prompt_are_counted() -> None:
    other_source = candidate("other", "x")
    findings, dropped = apply_rules([other_source, other_source, candidate("tool", "q")], (RULE,))
    assert findings == []
    assert dropped == {"other:x": 2, "tool:q": 1}
```

Run: `uv run pytest tests/test_config.py -v` → FAIL (module missing).

- [ ] **Step 3: Implement**

`src/hybrid_check/config.py`:
```python
import shlex
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import yaml

from hybrid_check.model import SEVERITIES, Candidate, Finding, Severity, severity_or_none

FILES_TOKEN = "{files}"
_TOP_KEYS = frozenset({"context", "sources", "rules"})
_SOURCE_KEYS = frozenset({"cmd", "format", "python", "include", "options"})
_RULE_KEYS = frozenset({"match", "severity", "prompt"})
_MATCH_KEYS = frozenset({"source", "id"})


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class SourceConfig:
    name: str
    cmd: tuple[str, ...] = ()
    parser: str = ""
    python: str = ""
    include: tuple[str, ...] = ()
    options: dict[str, object] = field(default_factory=dict[str, object])


@dataclass(frozen=True)
class RuleConfig:
    rule_id: str
    source: str
    match_id: str
    prompt: str
    severity: Severity


@dataclass(frozen=True)
class Config:
    root: Path
    context: str
    sources: tuple[SourceConfig, ...]
    rules: tuple[RuleConfig, ...]


def load_config(path: Path) -> Config:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        msg = f"cannot read config: {exc}"
        raise ConfigError(msg) from exc
    try:
        data = cast("object", yaml.safe_load(text))
    except yaml.YAMLError as exc:
        msg = f"{path}: invalid YAML: {exc}"
        raise ConfigError(msg) from exc
    top = _mapping(data, "config")
    _check_keys(top, _TOP_KEYS, "config")
    sources = tuple(
        _source(name, value) for name, value in _mapping(top.get("sources"), "sources").items()
    )
    if not sources:
        msg = "sources: define at least one source"
        raise ConfigError(msg)
    names = frozenset(source.name for source in sources)
    rules = tuple(
        _rule(rule_id, value, names)
        for rule_id, value in _mapping(top.get("rules", {}), "rules").items()
    )
    _check_unique_matches(rules)
    return Config(
        root=path.resolve().parent,
        context=_text(top.get("context", ""), "context", required=False),
        sources=sources,
        rules=rules,
    )


def apply_rules(
    candidates: list[Candidate], rules: tuple[RuleConfig, ...]
) -> tuple[list[Finding], Counter[str]]:
    by_match = {(rule.source, rule.match_id): rule for rule in rules}
    findings: list[Finding] = []
    dropped: Counter[str] = Counter()
    for candidate in candidates:
        rule = by_match.get((candidate.source, candidate.rule_id))
        prompt = rule.prompt if rule else candidate.prompt
        if not prompt:
            dropped[f"{candidate.source}:{candidate.rule_id}"] += 1
            continue
        severity = rule.severity if rule else candidate.severity or "warning"
        findings.append(
            Finding(
                candidate=candidate,
                prompt=prompt,
                severity=severity,
                status="untriaged",
                reason="no-triage",
            )
        )
    return findings, dropped


def _source(name: str, value: object) -> SourceConfig:
    where = f"sources.{name}"
    raw = _mapping(value, where)
    _check_keys(raw, _SOURCE_KEYS, where)
    if ("cmd" in raw) == ("python" in raw):
        msg = f"{where}: set exactly one of 'cmd' or 'python'"
        raise ConfigError(msg)
    include = _text_list(raw.get("include", []), f"{where}.include")
    if "python" in raw:
        if "format" in raw:
            msg = f"{where}.format: not allowed with 'python'"
            raise ConfigError(msg)
        return SourceConfig(
            name=name,
            python=_ref(raw["python"], f"{where}.python"),
            include=include,
            options=_mapping(raw.get("options", {}), f"{where}.options"),
        )
    if "options" in raw:
        msg = f"{where}.options: only allowed with 'python'"
        raise ConfigError(msg)
    if "format" not in raw:
        msg = f"{where}.format: required with 'cmd'"
        raise ConfigError(msg)
    return SourceConfig(
        name=name,
        cmd=_argv(raw["cmd"], f"{where}.cmd"),
        parser=_text(raw["format"], f"{where}.format", required=True),
        include=include,
    )


def _argv(value: object, where: str) -> tuple[str, ...]:
    command = _text(value, where, required=True)
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        msg = f"{where}: {exc}"
        raise ConfigError(msg) from exc
    misplaced = [token for token in argv if FILES_TOKEN in token and token != FILES_TOKEN]
    if misplaced:
        msg = f"{where}: {FILES_TOKEN} must be a separate argument, found in {misplaced[0]!r}"
        raise ConfigError(msg)
    return tuple(argv)


def _ref(value: object, where: str) -> str:
    ref = _text(value, where, required=True)
    module, _, function = ref.rpartition(":")
    if not module or not function:
        msg = f"{where}: expected 'path/to/file.py:function' or 'package.module:function'"
        raise ConfigError(msg)
    return ref


def _rule(rule_id: str, value: object, sources: frozenset[str]) -> RuleConfig:
    where = f"rules.{rule_id}"
    raw = _mapping(value, where)
    _check_keys(raw, _RULE_KEYS, where)
    match = _mapping(raw.get("match"), f"{where}.match")
    _check_keys(match, _MATCH_KEYS, f"{where}.match")
    source = _text(match.get("source"), f"{where}.match.source", required=True)
    if source not in sources:
        defined = ", ".join(sorted(sources))
        msg = f"{where}.match.source: unknown source {source!r}; defined: {defined}"
        raise ConfigError(msg)
    severity_text = _text(raw.get("severity", "warning"), f"{where}.severity", required=True)
    severity = severity_or_none(severity_text)
    if severity is None:
        expected = ", ".join(SEVERITIES)
        msg = f"{where}.severity: expected one of {expected}, got {severity_text!r}"
        raise ConfigError(msg)
    return RuleConfig(
        rule_id=rule_id,
        source=source,
        match_id=_text(match.get("id"), f"{where}.match.id", required=True),
        prompt=_text(raw.get("prompt"), f"{where}.prompt", required=True),
        severity=severity,
    )


def _check_unique_matches(rules: tuple[RuleConfig, ...]) -> None:
    seen: dict[tuple[str, str], str] = {}
    for rule in rules:
        key = (rule.source, rule.match_id)
        if key in seen:
            msg = f"rules.{rule.rule_id}.match: same source and id as rules.{seen[key]}"
            raise ConfigError(msg)
        seen[key] = rule.rule_id


def _mapping(value: object, where: str) -> dict[str, object]:
    if value is None:
        msg = f"{where}: required"
        raise ConfigError(msg)
    if not isinstance(value, dict):
        msg = f"{where}: expected a mapping"
        raise ConfigError(msg)
    mapping = cast("dict[object, object]", value)
    for key in mapping:
        if not isinstance(key, str):
            msg = f"{where}: keys must be strings, got {key!r}"
            raise ConfigError(msg)
    return cast("dict[str, object]", mapping)


def _check_keys(raw: dict[str, object], allowed: frozenset[str], where: str) -> None:
    unknown = sorted(set(raw) - allowed)
    if unknown:
        msg = f"{where}: unknown key(s) {', '.join(unknown)}; allowed: {', '.join(sorted(allowed))}"
        raise ConfigError(msg)


def _text(value: object, where: str, *, required: bool) -> str:
    if value is None:
        msg = f"{where}: required"
        raise ConfigError(msg)
    if not isinstance(value, str):
        msg = f"{where}: expected a string"
        raise ConfigError(msg)
    if required and not value.strip():
        msg = f"{where}: must not be empty"
        raise ConfigError(msg)
    return value


def _text_list(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        msg = f"{where}: expected a list of strings"
        raise ConfigError(msg)
    items = cast("list[object]", value)
    return tuple(_text(item, f"{where}[{index}]", required=True) for index, item in enumerate(items))
```

Run: `uv run pytest tests/test_config.py -v` → PASS.

- [ ] **Step 4: Gates and commit**

Run: `make check && make mutation` → PASS.

```bash
git add -A
git commit -m "Add configuration loading and rule matching"
```

---

### Task 5: Scope (paths and diff)

**Files:**
- Create: `src/hybrid_check/scope.py`, `tests/gitrepo.py`, `tests/conftest.py`, `tests/test_scope.py`

**Interfaces:**
- Consumes: `model.Candidate`.
- Produces:
  - `type LineRanges = dict[str, list[tuple[int, int]]]`, `class ScopeError(ValueError)`
  - `@dataclass(frozen=True) Scope(paths: tuple[str, ...] = (), changed: LineRanges | None = None)`
  - `resolve_paths(raw_paths: list[str], root: Path) -> tuple[str, ...]` (resolved against the cwd, returned relative to root)
  - `changed_lines(root: Path, base: str) -> LineRanges`, `parse_diff(diff: str) -> LineRanges`
  - `files_for(include: tuple[str, ...], scope: Scope, root: Path) -> list[str] | None` (`None` = skip the source)
  - `in_scope(candidate: Candidate, scope: Scope) -> bool`, `in_paths(path, paths) -> bool`, `matches(path, include) -> bool`
- Test helpers: `tests/gitrepo.py` exposes `git(repo: Path, *args: str) -> str` and `commit(repo: Path, files: dict[str, str | bytes]) -> str` (returns the commit sha); `tests/conftest.py` provides the `repo` fixture (an initialized repository, resolved path).

- [ ] **Step 1: Test helpers**

`tests/gitrepo.py`:
```python
import subprocess
from pathlib import Path


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


def commit(repo: Path, files: dict[str, str | bytes]) -> str:
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            _ = path.write_bytes(content)
        else:
            _ = path.write_text(content, encoding="utf-8")
    _ = git(repo, "add", "--all")
    _ = git(repo, "commit", "--quiet", "--message", "change")
    return git(repo, "rev-parse", "HEAD").strip()
```

`tests/conftest.py`:
```python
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
```

- [ ] **Step 2: Write the failing tests**

`tests/test_scope.py`:
```python
from pathlib import Path

import pytest
from gitrepo import commit

from hybrid_check.model import Candidate
from hybrid_check.scope import (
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
+++ "b/caf\303\251 \"q\".py"
@@ -0,0 +1 @@
+print()
"""


def test_parse_diff() -> None:
    assert parse_diff(DIFF) == {"src/a.py": [(3, 3), (11, 12)], 'café "q".py': [(1, 1)]}


def test_changed_lines_include_uncommitted_changes(repo: Path) -> None:
    base = commit(repo, {"a.py": "1\n2\n3\n4\n", "b.py": "x\n"})
    _ = commit(repo, {"a.py": "1\nTWO\n3\n4\n"})
    _ = (repo / "b.py").write_text("x\ny\n", encoding="utf-8")
    assert changed_lines(repo, base) == {"a.py": [(2, 2)], "b.py": [(2, 2)]}


def test_changed_lines_tolerate_non_utf8_content(repo: Path) -> None:
    base = commit(repo, {"a.php": b"<?php\n"})
    _ = commit(repo, {"a.php": b"<?php\n// caf\xe9\n"})
    assert changed_lines(repo, base) == {"a.php": [(2, 2)]}


def test_unknown_base_explains_fetch_depth(repo: Path) -> None:
    _ = commit(repo, {"a.py": "x\n"})
    with pytest.raises(ScopeError, match="fetch-depth"):
        _ = changed_lines(repo, "does-not-exist")


def test_base_that_looks_like_an_option_is_rejected(repo: Path) -> None:
    with pytest.raises(ScopeError, match="base must be a revision"):
        _ = changed_lines(repo, "--output=/tmp/x")


def test_resolve_paths(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / "src" / "Billing").mkdir(parents=True)
    monkeypatch.chdir(repo / "src")
    assert resolve_paths(["Billing/", ".", ".."], repo) == ("src/Billing", "src", ".")


def test_resolve_paths_rejects_missing_and_outside(repo: Path) -> None:
    with pytest.raises(ScopeError, match="path not found: nope"):
        _ = resolve_paths(["nope"], repo)
    with pytest.raises(ScopeError, match="outside the project root"):
        _ = resolve_paths([str(repo.parent)], repo)


def test_files_for_diff_mode() -> None:
    scope = Scope(paths=("src",), changed={"src/a.py": [(1, 1)], "src/b.js": [(1, 1)], "x.py": [(1, 1)]})
    assert files_for(("*.py",), scope, Path()) == ["src/a.py"]
    assert files_for((), scope, Path()) == ["src/a.py", "src/b.js"]
    assert files_for(("*.php",), scope, Path()) is None


def test_files_for_whole_project_is_empty() -> None:
    assert files_for(("*.php",), Scope(), Path()) == []


def test_files_for_paths_mode_checks_tracked_files(repo: Path) -> None:
    _ = commit(repo, {"src/a.py": "x\n", "web/a.js": "x\n"})
    scope = Scope(paths=("src", "web"))
    assert files_for(("*.py",), scope, repo) == ["src", "web"]
    assert files_for((), scope, repo) == ["src", "web"]
    assert files_for(("*.php",), scope, repo) is None


def found(path: str, start: int, end: int) -> Candidate:
    return Candidate(source="t", rule_id="r", path=path, start_line=start, end_line=end, message="")


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [(1, 9, False), (1, 10, True), (12, 14, True), (5, 30, True), (20, 22, True), (21, 25, False)],
)
def test_in_scope_intersects_ranges(start: int, end: int, expected: bool) -> None:  # noqa: FBT001
    scope = Scope(changed={"a.py": [(10, 12), (20, 20)]})
    assert in_scope(found("a.py", start, end), scope) is expected


def test_in_scope_by_paths() -> None:
    scope = Scope(paths=("src/a",))
    assert in_scope(found("src/a/x.py", 1, 1), scope)
    assert in_scope(found("src/a", 1, 1), scope)
    assert not in_scope(found("src/ab/x.py", 1, 1), scope)
    assert in_scope(found("anything.py", 1, 1), Scope(paths=(".",)))
    assert not in_scope(found("other.py", 1, 1), Scope(changed={"a.py": [(1, 1)]}))
```

Run: `uv run pytest tests/test_scope.py -v` → FAIL (module missing).

- [ ] **Step 3: Implement**

`src/hybrid_check/scope.py`:
```python
import re
import subprocess
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import cast

from hybrid_check.model import Candidate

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
            "--merge-base",
            base,
            "--unified=0",
            "--no-color",
            "--no-ext-diff",
            "--src-prefix=a/",
            "--dst-prefix=b/",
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
            path = _diff_path(line[4:])
        elif match := _HUNK.match(line):
            in_header = False
            start = int(match[1])
            count = int(cast("str | None", match[2]) or "1")
            if path is not None and count:
                changed.setdefault(path, []).append((start, start + count - 1))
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
        # git C-quotes unusual names; with core.quotePath=true the quoted form is pure ASCII
        raw = raw[1:-1].encode("ascii").decode("unicode_escape").encode("latin-1").decode()
    return raw.removeprefix("b/")


def _tracked(root: Path, paths: tuple[str, ...]) -> list[str]:
    return [path for path in _git(root, "ls-files", "-z", "--", *paths).split("\0") if path]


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
```

Run: `uv run pytest tests/test_scope.py -v` → PASS.

- [ ] **Step 4: Gates and commit**

Run: `make check && make mutation` → PASS.

```bash
git add -A
git commit -m "Add scope resolution for paths and diffs"
```

---

### Task 6: Running sources

**Files:**
- Create: `src/hybrid_check/sources.py`, `tests/test_sources.py`

**Interfaces:**
- Consumes: `config.Config`, `config.SourceConfig`, `config.FILES_TOKEN`, `parsers.PARSERS`, `model.candidate_from_dict`, `model.CandidateError`, `scope.Scope`, `scope.files_for`.
- Produces:
  - `class SourceError(Exception)` (message starts with the source name)
  - `@dataclass(frozen=True) Prepared(source: SourceConfig, function: Callable[..., object])`
  - `@dataclass Collected(candidates: list[Candidate], errors: list[str], skipped: list[str])`
  - `prepare(config: Config) -> list[Prepared]` (raises `SourceError` for unknown formats and bad references before anything runs)
  - `collect(prepared: list[Prepared], scope: Scope, root: Path) -> Collected` (per-source failures go to `errors`; the others still run)
  - `expand(cmd: tuple[str, ...], files: list[str]) -> list[str]`

- [ ] **Step 1: Write the failing tests**

`tests/test_sources.py`:
```python
import json
import sys
import textwrap
from pathlib import Path

import pytest

from hybrid_check.config import Config, SourceConfig
from hybrid_check.model import Candidate
from hybrid_check.scope import Scope
from hybrid_check.sources import SourceError, collect, expand, prepare


def config(root: Path, *sources: SourceConfig) -> Config:
    return Config(root=root, context="", sources=sources, rules=())


def tool(root: Path, name: str, body: str) -> tuple[str, ...]:
    script = root / f"{name}.py"
    _ = script.write_text(textwrap.dedent(body), encoding="utf-8")
    return (sys.executable, str(script))


ECHO_ARGS = """
    import json, os, sys
    print(json.dumps([
        {"rule_id": "r", "path": os.path.join(os.getcwd(), arg), "start_line": 1}
        for arg in sys.argv[1:]
    ]))
    sys.exit(1)
"""


def test_expand() -> None:
    assert expand(("t", "{files}", "--x"), ["a.py", "-rf.py"]) == ["t", "a.py", "./-rf.py", "--x"]
    assert expand(("t", "{files}"), []) == ["t"]
    assert expand(("t", "."), ["a.py"]) == ["t", "."]


def test_command_source_runs_in_root_and_ignores_exit_code(tmp_path: Path) -> None:
    source = SourceConfig(name="echo", cmd=(*tool(tmp_path, "echo", ECHO_ARGS), "{files}"), parser="hc-json")
    scope = Scope(changed={"a.py": [(1, 1)], "-x.py": [(1, 1)]})
    collected = collect(prepare(config(tmp_path, source)), scope, tmp_path)
    assert collected.errors == []
    assert [c.path for c in collected.candidates] == ["-x.py", "a.py"]
    assert collected.candidates[0] == Candidate(
        source="echo", rule_id="r", path="-x.py", start_line=1, end_line=1, message=""
    )


def test_broken_source_does_not_stop_the_others(tmp_path: Path) -> None:
    broken = SourceConfig(
        name="broken",
        cmd=tool(tmp_path, "broken", "import sys\nsys.stderr.write('boom\\n')\nprint('not json')"),
        parser="hc-json",
    )
    good = SourceConfig(name="good", cmd=(*tool(tmp_path, "good", ECHO_ARGS), "x.py"), parser="hc-json")
    collected = collect(prepare(config(tmp_path, broken, good)), Scope(), tmp_path)
    assert [c.path for c in collected.candidates] == ["x.py"]
    assert len(collected.errors) == 1
    assert collected.errors[0].startswith("broken: cannot parse output (JSONDecodeError")
    assert collected.errors[0].endswith("stderr:\nboom")


def test_parse_error_without_stderr(tmp_path: Path) -> None:
    quiet = SourceConfig(name="quiet", cmd=tool(tmp_path, "quiet", "print('{}')"), parser="eslint-json")
    collected = collect(prepare(config(tmp_path, quiet)), Scope(), tmp_path)
    assert collected.errors == [
        "quiet: cannot parse output (TypeError: eslint output: expected a JSON array, got dict)"
    ]


def test_missing_command(tmp_path: Path) -> None:
    missing = SourceConfig(name="m", cmd=("no-such-tool-xyz",), parser="sarif")
    collected = collect(prepare(config(tmp_path, missing)), Scope(), tmp_path)
    assert collected.errors[0].startswith("m: cannot run no-such-tool-xyz:")


def test_invalid_candidate_names_source_index_and_field(tmp_path: Path) -> None:
    bad = SourceConfig(
        name="bad",
        cmd=tool(tmp_path, "bad", 'print(\'[{"rule_id": "r", "path": "a", "start_line": 0}]\')'),
        parser="hc-json",
    )
    collected = collect(prepare(config(tmp_path, bad)), Scope(), tmp_path)
    assert collected.errors == ["bad: candidate [0]: start_line: expected a positive integer, got 0"]


def test_output_that_is_not_a_list(tmp_path: Path) -> None:
    source = SourceConfig(name="obj", cmd=tool(tmp_path, "obj", "print('{}')"), parser="hc-json")
    collected = collect(prepare(config(tmp_path, source)), Scope(), tmp_path)
    assert collected.errors == ["obj: expected a list of candidates, got dict"]


def test_sources_without_files_in_scope_are_skipped(tmp_path: Path) -> None:
    php = SourceConfig(name="php", cmd=("never-run",), parser="sarif", include=("*.php",))
    collected = collect(prepare(config(tmp_path, php)), Scope(changed={"a.py": [(1, 1)]}), tmp_path)
    assert collected.skipped == ["php"]
    assert collected.errors == []


PLUGIN = """
    from dataclasses import dataclass

    @dataclass
    class Hit:
        path: str

    def run(files, options):
        return [{"rule_id": options["rule"], "path": Hit(f).path, "start_line": 1} for f in files]

    def parse(stdout):
        return [{"rule_id": "custom", "path": stdout.strip(), "start_line": 2}]

    def explode(files, options):
        raise RuntimeError("kaboom")

    not_callable = 3
"""


def test_python_source_and_custom_parser(tmp_path: Path) -> None:
    _ = (tmp_path / "plugin.py").write_text(textwrap.dedent(PLUGIN), encoding="utf-8")
    sources = (
        SourceConfig(name="py", python="plugin.py:run", options={"rule": "layer"}),
        SourceConfig(name="custom", cmd=(sys.executable, "-c", "print('b.py')"), parser="plugin.py:parse"),
        SourceConfig(name="stdlib", cmd=(sys.executable, "-c", "print('[]')"), parser="json:loads"),
    )
    collected = collect(prepare(config(tmp_path, *sources)), Scope(paths=("a.py",)), tmp_path)
    assert collected.errors == []
    assert [(c.source, c.rule_id, c.path, c.start_line) for c in collected.candidates] == [
        ("py", "layer", "a.py", 1),
        ("custom", "custom", "b.py", 2),
    ]


def test_plugin_exception_becomes_source_error(tmp_path: Path) -> None:
    _ = (tmp_path / "plugin.py").write_text(textwrap.dedent(PLUGIN), encoding="utf-8")
    boom = SourceConfig(name="boom", python="plugin.py:explode")
    collected = collect(prepare(config(tmp_path, boom)), Scope(), tmp_path)
    assert collected.errors == ["boom: plugin raised RuntimeError: kaboom"]


@pytest.mark.parametrize(
    ("source", "error"),
    [
        (SourceConfig(name="s", cmd=("t",), parser="nope"), "s: unknown format 'nope'; built-in formats: eslint-json, hc-json"),
        (SourceConfig(name="s", python="missing.py:run"), "s: cannot import 'missing.py'"),
        (SourceConfig(name="s", python="no_such_module_xyz:run"), "s: cannot import 'no_such_module_xyz'"),
        (SourceConfig(name="s", python="plugin.py:absent"), "s: 'plugin.py:absent' is not callable"),
        (SourceConfig(name="s", python="plugin.py:not_callable"), "s: 'plugin.py:not_callable' is not callable"),
    ],
)
def test_prepare_fails_before_running_anything(tmp_path: Path, source: SourceConfig, error: str) -> None:
    _ = (tmp_path / "plugin.py").write_text(textwrap.dedent(PLUGIN), encoding="utf-8")
    with pytest.raises(SourceError, match=error):
        _ = prepare(config(tmp_path, source))


def test_hc_json_records_round_trip(tmp_path: Path) -> None:
    record = {"rule_id": "r", "path": "a.py", "start_line": 3, "end_line": 4, "message": "m", "prompt": "q", "severity": "info"}
    source = SourceConfig(name="s", cmd=(sys.executable, "-c", f"print({json.dumps(json.dumps([record]))})"), parser="hc-json")
    collected = collect(prepare(config(tmp_path, source)), Scope(), tmp_path)
    assert collected.candidates == [
        Candidate(source="s", rule_id="r", path="a.py", start_line=3, end_line=4, message="m", prompt="q", severity="info")
    ]
```

Run: `uv run pytest tests/test_sources.py -v` → FAIL (module missing).

- [ ] **Step 2: Implement**

`src/hybrid_check/sources.py`:
```python
import importlib
import runpy
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from hybrid_check.config import FILES_TOKEN, Config, SourceConfig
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
        if token == FILES_TOKEN:
            # a changed file named "--config=x" must not become an option of the tool
            argv.extend(f"./{name}" if name.startswith("-") else name for name in files)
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
            found = cast("object", runpy.run_path(str(root / module)).get(attribute))
        else:
            found = cast("object", getattr(importlib.import_module(module), attribute, None))
    except Exception as exc:
        msg = f"{source}: cannot import {module!r}: {exc}"
        raise SourceError(msg) from exc
    if not callable(found):
        msg = f"{source}: {ref!r} is not callable"
        raise SourceError(msg)
    return cast("Callable[..., object]", found)


def _run(item: Prepared, files: list[str], root: Path) -> list[Candidate]:
    name = item.source.name
    if item.source.python:
        try:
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
```

`runpy.run_path` is used instead of a module spec so that plugin dataclasses work (runpy registers a temporary module while the file executes) and there is no unreachable "no loader" branch.

Run: `uv run pytest tests/test_sources.py -v` → PASS.

- [ ] **Step 3: Gates and commit**

Run: `make check && make mutation` → PASS.

```bash
git add -A
git commit -m "Run command and Python sources into validated candidates"
```

---

### Task 7: Text and JSON reports

**Files:**
- Create: `src/hybrid_check/report.py`, `tests/test_report.py`

**Interfaces:**
- Consumes: `model.Finding`, `model.STATUSES`.
- Produces:
  - `@dataclass(frozen=True) Summary(findings: list[Finding], dropped_without_prompt: Counter[str], out_of_scope: int, skipped_sources: list[str], errors: list[str])`
  - `render_text(summary: Summary) -> str`, `render_json(summary: Summary) -> str`

- [ ] **Step 1: Write the failing tests**

`tests/test_report.py`:
```python
import json
from collections import Counter

from hybrid_check.model import Candidate, Finding, Status
from hybrid_check.report import Summary, render_json, render_text


def finding(path: str, line: int, status: Status) -> Finding:
    candidate = Candidate(
        source="opengrep", rule_id="r", path=path, start_line=line, end_line=line + 1, message="msg"
    )
    return Finding(candidate=candidate, prompt="q?", severity="error", status=status, reason="why")


SUMMARY = Summary(
    findings=[
        finding("b.py", 9, "untriaged"),
        finding("b.py", 3, "untriaged"),
        finding("a.py", 1, "ok"),
        finding("c.py", 5, "violation"),
    ],
    dropped_without_prompt=Counter({"ruff:F401": 2, "phpstan:x": 1}),
    out_of_scope=4,
    skipped_sources=["eslint"],
    errors=["phpstan: boom"],
)


def test_text_groups_by_file_with_worst_status_first() -> None:
    assert render_text(SUMMARY) == (
        "c.py\n"
        "  5-6  violation  error  opengrep/r  msg\n"
        "      why\n"
        "\n"
        "b.py\n"
        "  3-4  untriaged  error  opengrep/r  msg\n"
        "      why\n"
        "  9-10  untriaged  error  opengrep/r  msg\n"
        "      why\n"
        "\n"
        "a.py\n"
        "  1-2  ok  error  opengrep/r  msg\n"
        "      why\n"
        "\n"
        "4 findings: 1 violation, 2 untriaged, 1 ok; 4 out of scope; "
        "dropped without prompt: phpstan:x (1), ruff:F401 (2); "
        "skipped (no files in scope): eslint; 1 source error(s)\n"
    )


def test_text_for_an_empty_run() -> None:
    empty = Summary(findings=[], dropped_without_prompt=Counter(), out_of_scope=0, skipped_sources=[], errors=[])
    assert render_text(empty) == "0 findings\n"


def test_json() -> None:
    payload = json.loads(render_json(SUMMARY))
    assert payload["findings"][0] == {
        "source": "opengrep",
        "rule_id": "r",
        "path": "b.py",
        "start_line": 9,
        "end_line": 10,
        "message": "msg",
        "prompt": "q?",
        "severity": "error",
        "status": "untriaged",
        "reason": "why",
    }
    assert payload["summary"] == {
        "counts": {"untriaged": 2, "ok": 1, "violation": 1},
        "out_of_scope": 4,
        "dropped_without_prompt": {"phpstan:x": 1, "ruff:F401": 2},
        "skipped_sources": ["eslint"],
        "errors": ["phpstan: boom"],
    }
```

Run: `uv run pytest tests/test_report.py -v` → FAIL (module missing).

- [ ] **Step 2: Implement**

`src/hybrid_check/report.py`:
```python
import json
from collections import Counter
from dataclasses import dataclass

from hybrid_check.model import STATUSES, Finding


@dataclass(frozen=True)
class Summary:
    findings: list[Finding]
    dropped_without_prompt: Counter[str]
    out_of_scope: int
    skipped_sources: list[str]
    errors: list[str]


def render_text(summary: Summary) -> str:
    by_path: dict[str, list[Finding]] = {}
    for finding in summary.findings:
        by_path.setdefault(finding.candidate.path, []).append(finding)
    lines: list[str] = []
    for path in sorted(by_path, key=lambda p: (min(map(_rank, by_path[p])), p)):
        lines.append(path)
        for finding in sorted(by_path[path], key=lambda f: (_rank(f), f.candidate.start_line)):
            c = finding.candidate
            lines.append(
                f"  {c.start_line}-{c.end_line}  {finding.status}  {finding.severity}"
                f"  {c.source}/{c.rule_id}  {c.message}"
            )
            lines.append(f"      {finding.reason}")
        lines.append("")
    lines.append(_summary_line(summary))
    return "\n".join(lines) + "\n"


def render_json(summary: Summary) -> str:
    findings = [
        {
            "source": f.candidate.source,
            "rule_id": f.candidate.rule_id,
            "path": f.candidate.path,
            "start_line": f.candidate.start_line,
            "end_line": f.candidate.end_line,
            "message": f.candidate.message,
            "prompt": f.prompt,
            "severity": f.severity,
            "status": f.status,
            "reason": f.reason,
        }
        for f in summary.findings
    ]
    payload = {
        "findings": findings,
        "summary": {
            "counts": dict(Counter(f.status for f in summary.findings)),
            "out_of_scope": summary.out_of_scope,
            "dropped_without_prompt": dict(sorted(summary.dropped_without_prompt.items())),
            "skipped_sources": summary.skipped_sources,
            "errors": summary.errors,
        },
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _rank(finding: Finding) -> int:
    return STATUSES.index(finding.status)


def _summary_line(summary: Summary) -> str:
    counts = Counter(f.status for f in summary.findings)
    head = f"{len(summary.findings)} findings"
    if counts:
        head += ": " + ", ".join(f"{counts[s]} {s}" for s in STATUSES if counts[s])
    parts = [head]
    if summary.out_of_scope:
        parts.append(f"{summary.out_of_scope} out of scope")
    if summary.dropped_without_prompt:
        dropped = ", ".join(f"{k} ({v})" for k, v in sorted(summary.dropped_without_prompt.items()))
        parts.append(f"dropped without prompt: {dropped}")
    if summary.skipped_sources:
        parts.append(f"skipped (no files in scope): {', '.join(summary.skipped_sources)}")
    if summary.errors:
        parts.append(f"{len(summary.errors)} source error(s)")
    return "; ".join(parts)
```

Run: `uv run pytest tests/test_report.py -v` → PASS.

- [ ] **Step 3: Gates and commit**

Run: `make check && make mutation` → PASS.

```bash
git add -A
git commit -m "Add text and JSON reports"
```

---

### Task 8: `scan` command

**Files:**
- Modify: `src/hybrid_check/cli.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `config.load_config`, `config.apply_rules`, `config.ConfigError`, `scope.*`, `sources.prepare`, `sources.collect`, `sources.SourceError`, `report.*`.
- Produces: `hybrid-check scan [PATHS...] [--diff BASE] [--config PATH] [--format text|json]`; exit `0`, or `2` on config/scope errors (nothing printed to stdout) and on source errors (report still printed).

- [ ] **Step 1: Replace the CLI tests**

`tests/test_cli.py`:
```python
import json
import shlex
import sys
from pathlib import Path

import pytest
from gitrepo import commit

from hybrid_check.cli import main

TOOL = """\
import json
print(json.dumps([
    {"rule_id": "r", "path": "a.py", "start_line": 2, "prompt": "q?"},
    {"rule_id": "r", "path": "a.py", "start_line": 5, "prompt": "q?"},
    {"rule_id": "no-prompt", "path": "a.py", "start_line": 2},
]))
"""


def project(repo: Path, extra_source: str = "") -> str:
    _ = (repo / "tool.py").write_text(TOOL, encoding="utf-8")
    config = (
        "sources:\n"
        f"  fake: {{cmd: '{shlex.quote(sys.executable)} tool.py {{files}}', format: hc-json}}\n"
        f"{extra_source}"
    )
    return commit(repo, {".hybrid-check.yml": config, "a.py": "1\n2\n3\n4\n5\n"})


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        _ = main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == "hybrid-check 0.1.0\n"


def test_scan_whole_project_as_text(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = project(repo)
    monkeypatch.chdir(repo)
    assert main(["scan"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("a.py\n  2-2  untriaged  warning  fake/r")
    assert out.endswith("2 findings: 2 untriaged; dropped without prompt: fake:no-prompt (1)\n")


def test_scan_diff_as_json(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = project(repo)
    _ = commit(repo, {"a.py": "1\n2\n3\n4\nFIVE\n"})
    monkeypatch.chdir(repo)
    assert main(["scan", "--diff", base, "--format", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [f["start_line"] for f in payload["findings"]] == [5]
    assert payload["summary"]["out_of_scope"] == 2


def test_scan_paths(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = project(repo)
    (repo / "other").mkdir()
    monkeypatch.chdir(repo)
    assert main(["scan", "other", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["summary"]["out_of_scope"] == 3


def test_source_error_still_reports(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = project(repo, "  broken: {cmd: no-such-tool-xyz, format: sarif}\n")
    monkeypatch.chdir(repo)
    assert main(["scan"]) == 2
    captured = capsys.readouterr()
    assert "2 findings" in captured.out
    assert captured.err.startswith("hybrid-check: broken: cannot run no-such-tool-xyz")


def test_config_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["scan", "--config", str(tmp_path / "nope.yml")]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("hybrid-check: cannot read config")
```

Run: `uv run pytest tests/test_cli.py -v` → FAIL (no `scan` command).

- [ ] **Step 2: Implement**

`src/hybrid_check/cli.py`:
```python
import argparse
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

from hybrid_check.config import ConfigError, apply_rules, load_config
from hybrid_check.report import Summary, render_json, render_text
from hybrid_check.scope import Scope, ScopeError, changed_lines, in_scope, resolve_paths
from hybrid_check.sources import SourceError, collect, prepare

EXIT_OK = 0
EXIT_ERROR = 2


class ScanArgs(argparse.Namespace):
    command: str = ""
    paths: Sequence[str] = ()
    diff: str | None = None
    config: Path = Path(".hybrid-check.yml")
    output_format: str = "text"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hybrid-check",
        description="Static heuristics find candidates; an LLM triages them against project rules.",
    )
    _ = parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('hybrid-check')}"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    scan_parser = commands.add_parser("scan", help="run the sources and report findings")
    _ = scan_parser.add_argument("paths", nargs="*", help="limit the scan to these paths")
    _ = scan_parser.add_argument(
        "--diff", metavar="BASE", help="only lines changed since the merge-base with BASE"
    )
    _ = scan_parser.add_argument("--config", type=Path, default=Path(".hybrid-check.yml"))
    _ = scan_parser.add_argument(
        "--format", dest="output_format", choices=("text", "json"), default="text"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv, namespace=ScanArgs())
    try:
        return scan(args)
    except (ConfigError, ScopeError, SourceError) as exc:
        _ = sys.stderr.write(f"hybrid-check: {exc}\n")
        return EXIT_ERROR


def scan(args: ScanArgs) -> int:
    config = load_config(args.config)
    scope = Scope(
        paths=resolve_paths(list(args.paths), config.root),
        changed=None if args.diff is None else changed_lines(config.root, args.diff),
    )
    collected = collect(prepare(config), scope, config.root)
    kept = [candidate for candidate in collected.candidates if in_scope(candidate, scope)]
    findings, dropped = apply_rules(kept, config.rules)
    summary = Summary(
        findings=findings,
        dropped_without_prompt=dropped,
        out_of_scope=len(collected.candidates) - len(kept),
        skipped_sources=collected.skipped,
        errors=collected.errors,
    )
    render = render_json if args.output_format == "json" else render_text
    _ = sys.stdout.write(render(summary))
    for error in collected.errors:
        _ = sys.stderr.write(f"hybrid-check: {error}\n")
    return EXIT_ERROR if collected.errors else EXIT_OK
```

Run: `uv run pytest -v` → PASS.

- [ ] **Step 3: Gates and commit**

Run: `make check && make mutation` → PASS.

```bash
git add -A
git commit -m "Add scan command"
```

---

### Task 9: Dogfood rules

**Files:**
- Create: `.hybrid-check.yml`, `.semgrepignore`, `.hybrid-check/rules/{no-silent-drop,shell-injection,exit-code-as-failure,forge-logic-vs-transport}.{yml,py}`, `.hybrid-check/scripts/layering.py`, `tests/test_layering.py`

**Interfaces:**
- Consumes: the `scan` command; `opengrep` from `.tools/` (Make adds it to `PATH`).
- Produces: `make dogfood` (rule tests + self-scan), green in CI.

- [ ] **Step 1: opengrep rules with annotated tests**

Rules and tests below were validated with `opengrep test` (2.2.0). Each `.py` next to a rule marks expected matches with `# ruleid:` and non-matches with `# ok:`.

`.hybrid-check/rules/no-silent-drop.yml`:
```yaml
rules:
  - id: no-silent-drop
    languages: [python]
    severity: WARNING
    message: Candidates or findings are filtered here
    metadata:
      triage: >-
        Does this code discard a candidate or finding without marking it as
        untriaged or counting it in the run summary? Filtering is fine when the
        removed items stay accounted for (a dropped counter, a list that is reported).
    patterns:
      - pattern-either:
          - pattern: "[$E for $X in $COLL if $COND]"
          - pattern: filter($F, $COLL)
          - patterns:
              - pattern-inside: |
                  for $X in $COLL:
                      ...
              - pattern: continue
      - metavariable-regex:
          metavariable: $COLL
          regex: (?i).*(candidate|finding).*
```

`.hybrid-check/rules/no-silent-drop.py`:
```python
def a(candidates):
    # ruleid: no-silent-drop
    return [c for c in candidates if c.prompt]


def b(findings):
    # ruleid: no-silent-drop
    return list(filter(lambda f: f.ok, findings))


def c(self):
    for cand in self.candidates:
        if not cand.prompt:
            # ruleid: no-silent-drop
            continue
        print(cand)


def d(items):
    # ok: no-silent-drop
    return [i for i in items if i]
```

`.hybrid-check/rules/shell-injection.yml`:
```yaml
rules:
  - id: shell-injection
    languages: [python]
    severity: ERROR
    message: Command executed through a shell or built from interpolated strings
    metadata:
      triage: >-
        Can untrusted input (paths from a merge request diff, file names, config
        values) reach a shell or be split into unintended arguments here? A fixed
        argv list with each untrusted value as its own element is safe.
    pattern-either:
      - pattern: subprocess.$FN(..., shell=True, ...)
      - pattern: subprocess.$FN(f"...", ...)
      - pattern: subprocess.$FN($A + $B, ...)
      - pattern: subprocess.$FN($S.format(...), ...)
      - pattern: subprocess.$FN($S.split(), ...)
      - pattern: os.system(...)
```

`.hybrid-check/rules/shell-injection.py`:
```python
import os
import subprocess


def bad(path, cmd):
    # ruleid: shell-injection
    subprocess.run(cmd, shell=True)
    # ruleid: shell-injection
    subprocess.run(f"ruff {path}")
    # ruleid: shell-injection
    subprocess.run("ruff " + path)
    # ruleid: shell-injection
    subprocess.run("ruff {}".format(path).split())
    # ruleid: shell-injection
    os.system("ls")


def good(argv):
    # ok: shell-injection
    subprocess.run(argv, capture_output=True, check=False)
```

`.hybrid-check/rules/exit-code-as-failure.yml`:
```yaml
rules:
  - id: exit-code-as-failure
    languages: [python]
    severity: WARNING
    message: A process exit code is inspected
    metadata:
      triage: >-
        Is the exit code of an analysis tool used to decide whether that tool
        failed? Linters exit non-zero when they find issues, so a source counts as
        failed only when its output cannot be parsed. Exit codes of git or other
        non-analysis commands are fine.
    pattern-either:
      - pattern: $P.returncode
      - pattern: subprocess.run(..., check=True, ...)
      - pattern: subprocess.check_output(...)
      - pattern: subprocess.check_call(...)
```

`.hybrid-check/rules/exit-code-as-failure.py`:
```python
import subprocess


def a(argv):
    proc = subprocess.run(argv, capture_output=True, check=False)
    # ruleid: exit-code-as-failure
    if proc.returncode != 0:
        raise RuntimeError
    # ruleid: exit-code-as-failure
    subprocess.run(argv, check=True)
    # ok: exit-code-as-failure
    return subprocess.run(argv, capture_output=True, check=False).stdout
```

`.hybrid-check/rules/forge-logic-vs-transport.yml`:
```yaml
rules:
  - id: forge-logic-vs-transport
    languages: [python]
    severity: WARNING
    message: HTTP call site
    metadata:
      triage: >-
        Does the function containing this HTTP call also decide what to post, edit
        or resolve (inspects fingerprints, verdicts or comment state)? Transport
        functions must only send requests and return data; decisions belong in state.py.
    pattern-either:
      - pattern: urlopen(...)
      - pattern: $M.urlopen(...)
```

`.hybrid-check/rules/forge-logic-vs-transport.py`:
```python
import urllib.request
from urllib.request import urlopen


def a(req):
    # ruleid: forge-logic-vs-transport
    return urllib.request.urlopen(req, timeout=30)


def b(req):
    # ruleid: forge-logic-vs-transport
    return urlopen(req, timeout=30)
```

`.semgrepignore` (opengrep only reads it when walking directories; explicit `{files}` are restricted by `include` instead):
```
.hybrid-check/rules/
tests/
scripts/
```

Run: `make .tools/opengrep && .tools/opengrep test .hybrid-check/rules`
Expected: `4/4: ✓ All tests passed`.

- [ ] **Step 2: Layering script, test first**

`tests/test_layering.py`:
```python
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / ".hybrid-check" / "scripts" / "layering.py"


def scan(tmp_path: Path, files: dict[str, str]) -> object:
    for name, source in files.items():
        _ = (tmp_path / name).write_text(source, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), *files], cwd=tmp_path, capture_output=True, text=True, check=True
    )
    return json.loads(result.stdout)


def test_reports_imports_of_same_or_higher_layers(tmp_path: Path) -> None:
    candidates = scan(
        tmp_path,
        {
            "model.py": "import json\nfrom hybrid_check.cli import main\n",
            "config.py": "from hybrid_check.model import Candidate\nimport hybrid_check.parsers\n",
            "scope.py": "from hybrid_check import sources, model\n",
            "notes.py": "from hybrid_check.cli import main\n",
        },
    )
    assert isinstance(candidates, list)
    assert [(c["path"], c["start_line"], c["message"]) for c in candidates] == [
        ("model.py", 2, "model (layer 0) imports cli (layer 8)"),
        ("scope.py", 1, "scope (layer 3) imports sources (layer 4)"),
    ]
    assert candidates[0]["rule_id"] == "layering"
    assert "TYPE_CHECKING" in candidates[0]["prompt"]


def test_same_layer_counts(tmp_path: Path) -> None:
    candidates = scan(tmp_path, {"report.py": "from hybrid_check.forge import post\n"})
    assert candidates == [
        {
            "rule_id": "layering",
            "path": "report.py",
            "start_line": 1,
            "message": "report (layer 7) imports forge (layer 7)",
            "prompt": candidates[0]["prompt"] if isinstance(candidates, list) else "",
            "severity": "error",
        }
    ]
```

Run: `uv run pytest tests/test_layering.py -v` → FAIL (script missing).

`.hybrid-check/scripts/layering.py`:
```python
import ast
import json
import sys
from pathlib import Path

PACKAGE = Path("src/hybrid_check")
LAYERS = {
    "model": 0,
    "parsers": 1,
    "config": 2,
    "scope": 3,
    "sources": 4,
    "triage": 5,
    "state": 6,
    "report": 7,
    "forge": 7,
    "cli": 8,
}
PROMPT = (
    "Does this import make a module depend on one from the same or a higher layer "
    "(model, parsers, config, scope, sources, triage, state, report/forge, cli)? "
    "Imports under `if TYPE_CHECKING:` create no runtime dependency."
)


def imports(tree: ast.Module) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "hybrid_check":
            found.extend((alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("hybrid_check."):
            found.append(((node.module or "").split(".")[1], node.lineno))
        elif isinstance(node, ast.Import):
            found.extend(
                (alias.name.split(".")[1], node.lineno)
                for alias in node.names
                if alias.name.startswith("hybrid_check.")
            )
    return found


def check(path: Path) -> list[dict[str, object]]:
    layer = LAYERS.get(path.stem)
    if layer is None:
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return [
        {
            "rule_id": "layering",
            "path": path.as_posix(),
            "start_line": line,
            "message": f"{path.stem} (layer {layer}) imports {module} (layer {LAYERS[module]})",
            "prompt": PROMPT,
            "severity": "error",
        }
        for module, line in sorted(imports(tree), key=lambda item: item[1])
        if module != path.stem and LAYERS.get(module, -1) >= layer
    ]


if __name__ == "__main__":
    files = [Path(arg) for arg in sys.argv[1:]] or sorted(PACKAGE.glob("*.py"))
    _ = sys.stdout.write(json.dumps([c for f in files for c in check(f)]) + "\n")
```

Run: `uv run pytest tests/test_layering.py -v` → PASS.

- [ ] **Step 3: Project config**

`.hybrid-check.yml`:
```yaml
context: |
  hybrid-check is a Python CLI. It runs static analysis tools ("sources"), normalizes
  their output into candidates and asks an LLM to triage each candidate against the
  question of its rule. Stages: run sources, parse, filter by scope, attach rules,
  triage, report. Layers, bottom to top: model, parsers, config, scope, sources,
  triage, state, report/forge, cli; a module only imports lower layers.

sources:
  opengrep:
    cmd: "opengrep scan --json --quiet --config .hybrid-check/rules {files}"
    format: opengrep-json
    include: ["src/*.py"]
  complexity:
    # below the lint gate (10) on purpose: these are candidates, not failures
    cmd: >-
      ruff check --select C901 --config lint.mccabe.max-complexity=6
      --output-format sarif --force-exclude {files}
    format: sarif
    include: ["src/*.py"]
  layering:
    cmd: "python .hybrid-check/scripts/layering.py {files}"
    format: hc-json
    include: ["src/*.py"]

rules:
  pipeline-stage-mixing:
    match: {source: complexity, id: C901}
    severity: warning
    prompt: >-
      Does this function mix more than one pipeline stage (running tools, parsing
      output, filtering by scope, attaching rules, triage, reporting)? Long
      single-purpose functions, such as a parser walking one output format, are fine.
```

- [ ] **Step 4: Run it**

Run: `make dogfood`
Expected: rule tests pass, then a report listing untriaged candidates. At least these (they are the intended triage examples; an LLM should judge them `ok`):
- `src/hybrid_check/config.py` `opengrep/no-silent-drop` on the `continue` in `apply_rules` (the drop is counted).
- `src/hybrid_check/cli.py` `opengrep/no-silent-drop` on the in-scope comprehension (counted as `out_of_scope`).
- `src/hybrid_check/scope.py` `opengrep/exit-code-as-failure` on `result.returncode` (git, not an analysis tool).

The summary line must show no source errors and the command must exit 0.

- [ ] **Step 5: Gates and commit**

Run: `make check` → PASS.

```bash
git add -A
git commit -m "Add dogfood rules and self-scan"
```

---

## Next plans

2. Triage: backends (`api`, `command`, `host`, `none`), batching, prompt, cache, fingerprints, exit `1`, `--fail-on`, dogfood judge in CI (Gemini via `llm`).
3. Output and MR integration: SARIF, Code Quality, sticky state, inline comments, reactions, forge adapters.
4. Agent skill, `examples/php-demo/` eval.
