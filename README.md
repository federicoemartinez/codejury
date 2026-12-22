<p align="center"><img src="docs/logo-wordmark.svg" alt="codejury" width="360"></p>

codejury checks the rules that are specific to your project: design, architecture,
conventions. A static check finds the places where a rule might be broken, and an LLM
decides, place by place, whether it actually is.

## Why

Most projects have rules that linters can't enforce and reviewers forget:

- Don't make HTTP calls while a database transaction is open.
- Don't run a query inside a loop.
- Handlers take scalars or value objects, never entities.

A static check can find every place one of these rules *might* apply: every call inside a
loop, every HTTP request, every handler signature. It can't tell which of them break the
rule, because that depends on what the code means. So you end up choosing between a
narrow pattern that misses cases and a broad one that floods you with false positives
until people stop reading it.

An LLM review can judge what code means, but it has no direction. Ask it to "review this
diff" and it comments on whatever stands out, differently on each run. Nothing makes it
look at the line that breaks your transaction rule, and it doesn't know the rule exists
unless you tell it.

codejury splits the work between the two:

1. **A static check decides where to look.** Any tool you can run: an
   [opengrep](https://github.com/opengrep/opengrep) pattern, a linter you already use, a
   short script. Each place it reports is a *candidate*. The check can be as noisy as you
   like, which makes rules cheap to write.
2. **An LLM decides whether each candidate breaks the rule.** It gets the code and one
   question you wrote for that rule, and answers `violation`, `ok` or `uncertain`, with a
   reason. This step is called *triage*.

What gets checked doesn't depend on the model: every candidate the static check finds is
either judged or reported as not judged. The model only makes a narrow judgement, and
you can audit its reason afterwards.

### Example

This rule flags every `.get()`, `.filter()` or `.execute()` call inside a `for` loop.
That's far too broad on its own, since `.get()` also matches every dictionary lookup:

```yaml
# .codejury/rules/query-in-loop.yml
rules:
  - id: query-in-loop
    languages: [python]
    severity: ERROR
    message: Possible database query inside a loop
    metadata:
      triage: >-
        Does this call run a database query on every iteration? Calls on data
        already in memory (a dict, a list, objects loaded before the loop) are fine.
    patterns:
      - pattern-inside: |
          for $X in $ITEMS:
              ...
      - pattern-either:
          - pattern: $OBJ.get(...)
          - pattern: $OBJ.filter(...)
          - pattern: $OBJ.execute(...)
```

Here is `app/orders.py`:

```python
from app.models import Customer


def total_price(orders, prices):
    total = 0
    for order in orders:
        total += prices.get(order.sku, 0)
    return total


def load_customers(ids):
    customers = []
    for customer_id in ids:
        customers.append(Customer.objects.get(id=customer_id))
    return customers
```

The pattern matches both lines. The judge separates them:

```
$ codejury scan
app/orders.py
  14-14  violation  error  opengrep/query-in-loop  Possible database query inside a loop
      `Customer` is imported from `app.models`, and `Customer.objects.get(id=customer_id)` is a Django ORM manager call, so it runs one SELECT on each iteration over `ids` (an N+1 pattern). Nothing is loaded before the loop. A single `Customer.objects.filter(id__in=ids)` or `in_bulk(ids)` would do the same work in one query.
  7-7  ok  error  opengrep/query-in-loop  Possible database query inside a loop
      `prices` is a function parameter, and `.get(key, 0)` with a positional default is the dict signature. A Django QuerySet/Manager `.get()` does not take a positional default like that, so the call reads data already in memory and runs no query per iteration. `order.sku` looks like a plain field name, not a related-object lookup.

2 findings: 1 violation, 1 ok
```

The exit code is 1 because there is a violation of severity `error`.

## Install

codejury needs Python 3.12 or later. It isn't on PyPI yet, so run it from GitHub with
[uv](https://docs.astral.sh/uv/):

    uvx --from git+https://github.com/federicoemartinez/codejury codejury scan

Or install it as a tool:

    uv tool install git+https://github.com/federicoemartinez/codejury

In CI, pin a commit by adding `@<commit>` to the URL.

codejury runs your analysis tools but doesn't install them. If your config uses opengrep,
ruff or phpstan, they must be on the `PATH`.

## Quick start

Put a `.codejury.yml` at the root of the repository:

```yaml
context: |
  Django 5 app. Models live in app/models.py.

sources:
  opengrep:
    cmd: "opengrep scan --json --quiet --config .codejury/rules {files}"
    format: opengrep-json

triage:
  default: one-shot
  one-shot:
    backend: api   # reads ANTHROPIC_API_KEY
```

Put rules like the one above in `.codejury/rules/`. Start without an LLM to see what your
patterns catch:

    codejury scan --triage none

Every candidate is listed as `untriaged`. Once the patterns catch what you expect, drop
`--triage none` and let the configured judge decide.

## Using it in your pipeline

codejury is a review aid, not a replacement for your other checks. Keep the hard gates
(formatter, linter, type checker, security scanners) deterministic, and run codejury next
to them for the rules that need judgement.

### Locally

    codejury scan --diff origin/main

`--diff` compares the working tree with the merge base, so uncommitted changes count. A
candidate is kept when its line range touches a changed line. A rule that flags a whole
function still fires when you change one line in the middle of an old function.

You can also pass paths (`codejury scan src/billing`), alone or combined with `--diff`.

If you work with a coding agent such as Claude Code, the agent can do the triage itself:

    codejury scan --diff origin/main --triage host

This calls no LLM. It prints the candidates, their questions and instructions for judging
them as JSON. Ask your agent to run it and work through the result. The agent reads the
files itself and can follow calls into other files when a question needs more context.

### In CI

GitHub Actions:

```yaml
name: codejury
on: pull_request
permissions:
  contents: read
jobs:
  codejury:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0 # --diff needs the merge base
          persist-credentials: false
      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
      # install the tools your sources run (opengrep, phpstan, ...) here
      - run: uvx --from git+https://github.com/federicoemartinez/codejury codejury scan --diff "origin/$GITHUB_BASE_REF"
        env:
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
```

On GitLab, run it in a merge request pipeline with `GIT_DEPTH: 0` and
`--diff "$CI_MERGE_REQUEST_DIFF_BASE_SHA"`.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | Nothing blocking. |
| 1 | At least one `violation` with severity at or above `--fail-on` (`error` by default). |
| 2 | Something failed: invalid config, a tool whose output couldn't be parsed, a backend error. When one source or LLM call fails, the rest are still reported. |

`uncertain` and `untriaged` never fail the build. While you tune new rules, run with
`--fail-on never` and read the report.

Things to set up:

- **Cache.** Verdicts are stored in `.codejury/cache/`, which writes its own
  `.gitignore`. A verdict is reused as long as the code sent (for `agent-session`, the
  candidate's own lines), the rule's question, the `context` and the backend stay the
  same, so a re-run only pays for what changed. Keep that directory between runs with
  your CI cache.
- **Budget.** `triage.max_calls` (default 50) caps LLM calls per run. Whatever doesn't fit
  is reported as `untriaged`, with the reason.
- **Pull requests from forks.** They don't get secrets. Run them with `--triage none`: the
  candidates are listed and the job doesn't fail.

## Reading the report

Each finding has one of these statuses:

| Status | Meaning |
|---|---|
| `violation` | The judge says the code breaks the rule. |
| `uncertain` | The judge couldn't decide from the code it saw. The reason says what it would need. |
| `ok` | Not a violation. The reason stays in the report, so you can check it. |
| `untriaged` | No verdict, and the reason says why: triage is off, the budget ran out, the model answered with invalid output (twice for one-shot, once for an agent session), or an agent session timed out or failed. |

Each finding also shows the level it was assigned (`one-shot` or `agent-session` in parentheses after the rule;
`triage` in the JSON output).

The last line counts the findings by status. It also reports candidates outside the scope,
candidates dropped because their rule has no question (see below), and sources skipped
because none of their files were in scope. Use `--format json` for the same data in
machine-readable form.

## Configuration

`.codejury.yml` has four keys: `context`, `sources`, `rules` and `triage`. Unknown keys
are an error.

### `context`

Facts the judge needs for every rule: framework, architecture, conventions. They go into
the prompt of every call, so you don't have to repeat them in each question.

### `sources`

A source is a command or Python function whose output becomes candidates.

| You have | Configure |
|---|---|
| opengrep, phpstan, eslint, or any tool that prints SARIF (such as ruff) | `cmd` and `format: opengrep-json`, `phpstan-json`, `eslint-json` or `sarif` |
| A script in any language | `cmd` and `format: hc-json`. The script prints codejury's JSON format (below). |
| A tool with some other output format | `cmd` and `format: path/to/file.py:parse`, where `parse(stdout: str) -> list[dict]` returns the JSON format as Python dicts |
| Python code that finds candidates itself | `python: path/to/file.py:run`, where `run(files: list[str], options: dict) -> list[dict]`. `options` comes from the source's `options` key. |

Python references can also be `package.module:function`. Plugins don't import codejury;
they just return dicts.

`{files}` in `cmd` is replaced by the files in scope, each as a separate argument. On a
full scan it expands to nothing, and the tool scans whatever its own config says. With
paths or `--diff`, it becomes those paths or the changed files. codejury also drops
out-of-scope candidates afterwards, so a tool that ignores `{files}` still works, just
more slowly.

`include` is a list of glob patterns that limits which files a source receives. A source
is skipped when none of its files are in scope. Note that `*` also matches `/`, so
`src/*.py` matches every `.py` file under `src/`.

Commands are split into arguments the way a shell would, but they never run through a
shell, so pipes, globs and `$VARIABLES` don't work. Wrap those in a script.

The JSON format (`hc-json`) is an array of objects:

```json
[
  {
    "rule_id": "layering",
    "path": "src/app/model.py",
    "start_line": 3,
    "end_line": 3,
    "message": "model imports cli",
    "prompt": "Does this import make a lower layer depend on a higher one?",
    "severity": "error"
  }
]
```

`rule_id`, `path` and `start_line` are required. `end_line` defaults to `start_line`, and
`severity` is `error`, `warning` or `info`. Paths are relative to the directory that holds
`.codejury.yml`. Unknown fields are rejected.

### `rules`

Every candidate needs a question for the judge. codejury looks for it in this order:

1. A `rules:` entry whose `match` names the candidate's source and rule id. Its `prompt`
   and `severity` win when set; an entry can leave either out and keep the candidate's own.
2. The candidate itself: `metadata.triage` in an opengrep rule, or `prompt` in the JSON
   format.

A candidate without a question is dropped, and the summary counts it under its rule. That
lets you point codejury at a linter that has hundreds of checks and triage only the ones
you wrote a question for. This example from codejury's own config runs ruff's complexity
check at a threshold of 6, below the lint limit of 10, and asks about each function over
it:

```yaml
sources:
  complexity:
    cmd: >-
      ruff check --select C901 --config lint.mccabe.max-complexity=6
      --output-format sarif --force-exclude {files}
    format: sarif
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

When neither the rule nor the tool sets a severity, it defaults to `warning`.

A `rules:` entry can also set `triage`, the level its candidates are judged at (see below).

### `triage`

Each candidate is judged at one of these levels:

| Level | What happens |
|---|---|
| `none` | No LLM. The candidate is listed as `untriaged`. |
| `one-shot` | One LLM call per batch of candidates from the same file, with the file (or windows of it) in the prompt. |
| `agent-session` | A coding agent judges a batch of candidates from the same file in its own session. It gets no code: it reads the files, follows calls and looks up whatever the question needs. |

A rule picks its level with the `triage` key of its `rules:` entry, and every other rule gets
`triage.default`. `--triage` on the command line sets the level of every candidate for one
run, or `--triage host` hands them all to your coding agent.

```yaml
triage:
  default: one-shot
  one-shot:
    backend: api
```

| Key | Default | Meaning |
|---|---|---|
| `default` | `none` | Level for rules that don't set one. |
| `max_calls` | `50` | LLM calls per run, all levels together. |
| `concurrency` | `4` | Calls in flight at once. |
| `one-shot` | | The one-shot judge, below. Required when `default`, a rule or `--triage` uses `one-shot`. |
| `agent-session` | | The agent judge, below. Required when `default`, a rule or `--triage` uses `agent-session`. |

`one-shot`:

| Key | Default | Meaning |
|---|---|---|
| `backend` | | Required. `api`: the Anthropic API, using `ANTHROPIC_API_KEY`. `command`: any CLI that reads a prompt on stdin, such as `claude -p` or [`llm`](https://llm.datasette.io/). |
| `model` | `claude-opus-5` | Model for `api`. |
| `command` | | Command for `command`. codejury finds the JSON answer anywhere in its output, so text around it is fine. |
| `max_candidates_per_call` | `15` | Candidates from the same file judged in one call. |
| `max_file_lines` | `800` | Files up to this length are sent whole. Longer files are sent as windows around each candidate. |
| `context_lines` | `20` | Lines on each side of a candidate in those windows. |

`agent-session`:

| Key | Default | Meaning |
|---|---|---|
| `command` | | Required. The agent CLI. It reads the prompt on stdin and runs from the directory that holds `.codejury.yml`. |
| `max_candidates_per_call` | `5` | Candidates from the same file judged in one session. |
| `timeout` | `600` | Seconds before a session is stopped. Its candidates stay `untriaged`, and the run doesn't fail. |

codejury doesn't limit what the agent may do, so give it read-only tools. With Claude Code:

```yaml
triage:
  agent-session:
    command: "claude -p --tools Read,Grep,Glob --max-turns 30 --max-budget-usd 0.50"
```

Each session counts as one call against `max_calls`, so a run costs at most `max_calls`
times the agent's own spending cap. Keep the agent's output as text: `claude -p
--output-format json` wraps the answer in a way codejury can't read. A session that exits
with an error, for example when it hits `--max-turns` or `--max-budget-usd`, leaves its
candidates `untriaged` with the agent's error as the reason; the run doesn't fail. A
`command` that can't start makes the exit code 2. Point `command` at the agent itself, not
a wrapper such as a shell script or `uvx`: on a timeout codejury stops the process it
started, not that process's children.

A cached agent verdict is reused while the candidate's own lines, its rule and its question
stay the same, even if other code the agent read has changed. `--no-cache` judges again.

`--max-calls` overrides `max_calls` on the command line.

Code is only sent to the backend you configure, and the default sends nothing. If you use
a provider's free tier, read its data terms first: some providers train on free-tier
inputs. That may be fine for open source code, but not for private code.

## Writing rules that work

- **Make the pattern broad.** The pattern decides recall: the judge never sees a spot the
  pattern misses. A false positive only costs one LLM judgement.
- **Make the question narrow, and say what is fine.** "Exit codes of git are fine" or
  "filtering is fine when the removed items are still counted" tells the judge where the
  line is. Without that, it has to guess.
- **Check the pattern before you pay for triage.** `codejury scan --triage none` shows
  what the pattern catches. For opengrep, keep test files next to the rules and run
  `opengrep test .codejury/rules`.

This repository runs codejury on its own code. Its rules are working examples:

- [`exit-code-as-failure`](.codejury/rules/exit-code-as-failure.yml) matches every
  `.returncode`. The question asks whether the exit code of an analysis tool is used to
  decide that the tool failed, which is wrong because linters exit non-zero when they
  find issues.
- [`no-silent-drop`](.codejury/rules/no-silent-drop.yml) matches any filter over a
  collection named like `candidates` or `findings`. The question asks whether the dropped
  items are still counted somewhere.
- [`shell-injection`](.codejury/rules/shell-injection.yml) matches `subprocess` calls that
  use `shell=True` or a command built from strings. The question asks whether untrusted
  input can reach them.
- [`no-ephemeral-references`](.codejury/rules/no-ephemeral-references.yml) is a regex over
  comments for words such as "spec", "plan" or "phase 2". The question asks whether the
  comment only makes sense with a document outside the code. The regex alone would be
  unusable.
- [`no-closed-set-strings`](.codejury/rules/no-closed-set-strings.yml) matches every
  comparison with a string literal. The question asks whether the literal belongs to a
  fixed set of values that should be an enum.
- [`pipeline-stage-mixing`](.codejury.yml), shown above, reuses a linter check at a
  lower threshold. Going over it isn't a failure, but it is a good place to ask whether a
  function does too much.
- [`layering.py`](.codejury/scripts/layering.py) and
  [`repeated_strings.py`](.codejury/scripts/repeated_strings.py) are short scripts that
  read Python's syntax tree and print the JSON format. The first flags imports that break
  the layer order. The second flags string literals repeated across modules.

## Limits

- **It's not a security gate.** In a pull request, the author writes the code the judge
  reads, and can try to talk it into answering `ok`. codejury tells the judge to treat the
  code as untrusted data and to answer `uncertain` when the code addresses a reviewer, and
  every `ok` keeps its reason. Still, keep your security checks deterministic.
- **A `one-shot` judge sees one file.** Rules that depend on other files end up `uncertain`
  more often. Give them `triage: agent-session`, or use `--triage host`.
- **Output is text or JSON only.** SARIF, GitLab Code Quality reports and merge request
  comments are planned.

## Development

You need [uv](https://docs.astral.sh/uv/).

    make check      # format, lint, types, tests, dependency audit, secret scan, workflow lint
    make mutation   # mutation testing (slow)
    make dogfood    # runs codejury on its own code; downloads a pinned opengrep into .tools/

The original design document (in Spanish) is
[docs/superpowers/specs/2026-12-19-codejury-design.md](docs/superpowers/specs/2026-12-19-codejury-design.md).
Some of what it describes isn't built yet.

## License

[MIT](LICENSE)
