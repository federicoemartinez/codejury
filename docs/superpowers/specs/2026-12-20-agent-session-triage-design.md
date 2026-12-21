# Agent-session triage

## Goal

Let a coding agent (Claude Code, Codex, any CLI) judge a candidate the way an interactive
session would: read files, follow calls, look things up. Today every judge sees one file.

Each rule picks how it is judged. The cheap single-call judge stays for rules that one file
answers; the agent is for rules that need the rest of the repository. `uncertain` stays a valid
answer when even the whole repository is not enough (e.g. a third-party API whose docs the
agent cannot read).

codejury is meant for teams that trust their own code. Guarding the judge against a hostile
author is out of scope, and the documentation says so.

## Triage levels

`TriageLevel` (StrEnum): `none`, `one-shot`, `agent-session`.

- `none`: the candidate is listed as `untriaged` (reason `no-triage`), no LLM.
- `one-shot`: today's judge. One call per batch of candidates from the same file, with the
  file (or windows of it) in the prompt.
- `agent-session`: an agent CLI started per batch. The prompt carries no code; the agent reads
  what it needs.

There is no escalation between levels: a rule's level is the only judge its candidates get.

Level of a candidate, first match wins:

1. `--triage` on the command line, when it names a level.
2. The `triage` key of the `rules:` entry that matches the candidate.
3. `triage.default`.

## Configuration

```yaml
triage:
  default: none              # none | one-shot | agent-session
  max_calls: 50              # shared by both levels
  concurrency: 4             # shared by both levels
  one-shot:
    backend: api             # api | command; required
    model: claude-opus-5     # api only
    command: "..."           # command only; required there
    max_candidates_per_call: 15
    max_file_lines: 800
    context_lines: 20
  agent-session:
    command: "claude -p --tools Read,Grep,Glob --max-turns 30 --max-budget-usd 0.50"
    max_candidates_per_call: 5
    timeout: 600             # seconds per session

rules:
  query-in-loop:
    match: {source: opengrep, id: query-in-loop}
    triage: agent-session
```

- `triage` keys: `default`, `max_calls`, `concurrency`, `one-shot`, `agent-session`. The old
  flat keys (`backend`, `command`, `model`, ...) are gone; unknown keys are an error as today.
- `Backend` keeps `api` and `command` only. `none` and `host` stop being backends.
- A level used by `default` or by a rule needs its block, or loading the config fails and
  names the rule. The same check runs on a level forced with `--triage`.
- `rules:` entries: `prompt`, `severity` and `triage` are all optional. A missing `prompt` or
  `severity` falls back to the candidate's own (then `warning` for severity), so an entry can
  set only the level of an opengrep rule without repeating its question.
- The triage level cannot be set in opengrep metadata or in `hc-json` yet.

## Command line

`--triage` takes `none`, `host`, `one-shot` or `agent-session` and applies to every candidate,
overriding rules and `default`:

- `none`: nothing is judged.
- `host`: every candidate is emitted for the host agent, as today.
- `one-shot`, `agent-session`: every candidate is judged at that level.

`--max-calls` overrides `triage.max_calls`. `--no-cache` ignores stored verdicts (it is the
"force" switch) and still stores the new ones.

## Agent session

- **Batches**: candidates grouped by file, at most `agent-session.max_candidates_per_call` per
  session, sorted by severity like one-shot batches.
- **Prompt** (one text on stdin): the project context, the shared guidance, instructions to
  explore the repository as needed without modifying files, the candidates (id, rule, path,
  lines, tool message, question), and the demand to end with the same verdicts JSON one-shot
  uses. No code.
- **Run**: `command` split like today (no shell), `cwd` = the directory of `.codejury.yml`,
  killed after `timeout`.
- **Answer**: parsed with the existing verdict parser, which finds the JSON anywhere in stdout.
  Agents must print text: `claude -p --output-format json` wraps the answer in an escaped
  string the parser cannot read.
- **Failures**, all per batch; other sessions keep running:

| What happens | Candidates | Run |
|---|---|---|
| Invalid or incomplete verdicts | `untriaged`, reason `invalid response: ...`; no retry | not an error |
| Timeout | `untriaged`, reason `agent timed out after Ns` | not an error |
| Non-zero exit (e.g. `claude -p` hitting `--max-turns` or `--max-budget-usd`) | `untriaged`, reason with the exit code and the first stderr lines | not an error |
| The command cannot start | `untriaged`, reason `cannot run ...` | exit 2 |

One-shot keeps its current behaviour, including one retry on invalid output and cancelling
pending calls on a backend error.

## Budget and concurrency

Batches of both levels go into one list sorted by severity. The first `max_calls` are sent;
the rest are `untriaged` with `budget exhausted`. A one-shot call and an agent session each
count as one. All of them run in one pool of `concurrency` workers.

Spending per session is capped by the agent's own flags in `command` (`--max-budget-usd`,
`--max-turns` for `claude -p`). The worst case of a run is `max_calls` times that cap. There is
no per-run spending cap: reading cost from the agent's output would tie codejury to one agent.

## Cache

The triage level becomes part of every key.

- one-shot: the current key (backend, system prompt, path, code sent, rule, lines, message,
  question) plus the level.
- agent-session: level, backend id (`agent:` + the command), system prompt, path, source, rule,
  tool message, question, the exact text of the candidate's lines, and its occurrence index
  (how many identical spans precede it in the file). No line numbers, so code added above the
  candidate does not invalidate it.

What the agent reads is not tracked. A stored agent verdict holds until the candidate's own
lines, its rule or the prompt change, or until `--no-cache`.

## Prompt

The shared guidance loses the instruction to treat text in the code that addresses a reviewer
as a reason for `uncertain`. The rest stays (judge only against the question; answer
`uncertain` and fill `missing` when the evidence is not enough). This changes one-shot and
host output too, and invalidates existing cache entries.

## Report

Each finding carries the level it was assigned: a `triage` field in the JSON output, and the
level after the rule in the text output when it is not `none`.

## Documentation

The README:

- states plainly that codejury trusts the code it reads: an author can steer the judge, so it
  is not for contributions from people you do not trust, and a verdict is not a security gate;
- explains that the agent runs with whatever tools `command` grants, from the project root,
  and recommends a read-only command;
- documents levels, the new `triage` schema, the rule `triage` key and `--triage` values;
- narrows the "one file at a time" limit to one-shot.

The dogfood `.codejury.yml` moves to the new schema (`default: one-shot` with the current
Gemini command).

## Out of scope

- Escalation between levels.
- The level in opengrep metadata or `hc-json`.
- Skipping candidates the jury already commented on in CI (needs merge-request comments).
- A per-run spending cap.

## Decided during implementation

- `claude -p` exits 1 when it hits `--max-turns`, so a non-zero exit leaves the session's
  candidates `untriaged` without failing the run.
