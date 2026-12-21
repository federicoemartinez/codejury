import re
from pathlib import Path

import pytest

from codejury.config import (
    DEFAULT_MODEL,
    AgentConfig,
    Backend,
    Config,
    ConfigError,
    OneShotConfig,
    RuleConfig,
    SourceConfig,
    TriageConfig,
    apply_rules,
    load_config,
    require_judge,
)
from codejury.model import Candidate, Finding, Severity, Status, TriageLevel

VALID = """
context: |
  Hexagonal architecture.
sources:
  opengrep:
    cmd: "opengrep scan --json --config '.codejury/rules' {files}"
    format: opengrep-json
    include: ["*.php"]
  layers:
    python: "checks/layers.py:run"
    include: ["src/*.py"]
    options: {root: src}
  bare:
    python: "checks/bare.py:run"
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
    path = tmp_path / ".codejury.yml"
    _ = path.write_text(text, encoding="utf-8")
    return path


def test_valid_config(tmp_path: Path) -> None:
    assert load_config(write(tmp_path, VALID)) == Config(
        root=tmp_path.resolve(),
        context="Hexagonal architecture.\n",
        sources=(
            SourceConfig(
                name="opengrep",
                cmd=("opengrep", "scan", "--json", "--config", ".codejury/rules", "{files}"),
                parser="opengrep-json",
                include=("*.php",),
            ),
            SourceConfig(
                name="layers",
                python="checks/layers.py:run",
                include=("src/*.py",),
                options={"root": "src"},
            ),
            SourceConfig(name="bare", python="checks/bare.py:run"),
        ),
        rules=(
            RuleConfig(
                rule_id="no-query-in-loop",
                source="opengrep",
                match_id="query-in-loop",
                prompt="Is it a real query?",
            ),
            RuleConfig(
                rule_id="strict",
                source="layers",
                match_id="layering",
                prompt="Wrong layer?",
                severity=Severity.ERROR,
            ),
        ),
    )


def test_minimal_config(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, "sources: {t: {cmd: x, format: sarif}}"))
    assert (config.context, config.rules) == ("", ())


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (
            "sources:\n  lint: {cmd: x, format: sarif}\n  lint: {cmd: y, format: sarif}\n",
            "line 3: duplicate key 'lint'",
        ),
        ("sources: {t: {cmd: x, format: sarif}}\nsources: {}\n", "line 2: duplicate key 'sources'"),
        ("sources: {t: {cmd: x, format: sarif, include: [{a: 1, a: 2}]}}", "duplicate key 'a'"),
    ],
)
def test_duplicate_keys_are_rejected(tmp_path: Path, text: str, error: str) -> None:
    with pytest.raises(ConfigError, match=re.escape(error)):
        _ = load_config(write(tmp_path, text))


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read config"):
        _ = load_config(tmp_path / "missing.yml")


@pytest.mark.parametrize("text", ["sources: [unclosed", "sources: {[a]: 1}"])
def test_invalid_yaml(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError, match="invalid YAML"):
        _ = load_config(write(tmp_path, text))


SOURCE = "sources:\n  t:\n    "


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("", "config: required"),
        ("- a", "config: expected a mapping"),
        ("sources: {}", "sources: define at least one source"),
        (
            "b: 1\na: 1\nsources: {}",
            "config: unknown key(s) a, b; allowed: context, rules, sources, triage",
        ),
        ("sources: {t: 3}", "sources.t: expected a mapping"),
        (SOURCE + "{cmd: x, format: ''}", "sources.t.format: must not be empty"),
        (SOURCE + "{cmd: x, format: sarif}\nrules: 3", "rules: expected a mapping"),
        (SOURCE + "{cmd: x, format: sarif}\nrules: {r: 3}", "rules.r: expected a mapping"),
        ("context: 3\n" + SOURCE + "{cmd: x, format: sarif}", "context: expected a string"),
        ("sources: {1: {cmd: x, format: sarif}}", "sources: keys must be strings, got 1"),
        (SOURCE + "{cmd: x, python: 'a.py:f'}", "sources.t: set exactly one of 'cmd' or 'python'"),
        (SOURCE + "{format: sarif}", "sources.t: set exactly one of 'cmd' or 'python'"),
        (SOURCE + "{cmd: x, format: sarif, typo: 1}", "sources.t: unknown key(s) typo"),
        (SOURCE + "{cmd: x}", "sources.t.format: required with 'cmd'"),
        (
            SOURCE + "{cmd: 'x --f={files}', format: sarif}",
            "sources.t.cmd: {files} must be a separate argument, found in '--f={files}'",
        ),
        (SOURCE + "{cmd: 'x \"open', format: sarif}", "sources.t.cmd: No closing quotation"),
        (SOURCE + "{cmd: '  ', format: sarif}", "sources.t.cmd: must not be empty"),
        (SOURCE + "{cmd: [x], format: sarif}", "sources.t.cmd: expected a string"),
        (SOURCE + "{cmd: x, format: sarif, include: '*.py'}", "sources.t.include: expected a list"),
        (
            SOURCE + "{cmd: x, format: sarif, include: [3]}",
            "sources.t.include[0]: expected a string",
        ),
        (
            SOURCE + "{cmd: x, format: sarif, options: {}}",
            "sources.t.options: only allowed with 'python'",
        ),
        (SOURCE + "{python: ''}", "sources.t.python: must not be empty"),
        (SOURCE + "{python: nofunction}", "sources.t.python: expected 'path/to/file.py:function'"),
        (SOURCE + "{python: 'a.py:'}", "sources.t.python: expected 'path/to/file.py:function'"),
        (SOURCE + "{python: ':f'}", "sources.t.python: expected 'path/to/file.py:function'"),
        (
            SOURCE + "{python: 'a.py:f', format: sarif}",
            "sources.t.format: not allowed with 'python'",
        ),
        (SOURCE + "{python: 'a.py:f', options: [1]}", "sources.t.options: expected a mapping"),
    ],
)
def test_invalid_sources(tmp_path: Path, text: str, error: str) -> None:
    with pytest.raises(ConfigError, match=f"^{re.escape(error)}"):
        _ = load_config(write(tmp_path, text))


RULES = SOURCE + "{cmd: x, format: sarif}\nrules:\n  r:\n    "
MATCH = "{match: {source: t, id: x}, "


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (RULES + "{prompt: q}", "rules.r.match: required"),
        (
            RULES + "{match: {source: t, id: x, extra: 1}, prompt: q}",
            "rules.r.match: unknown key(s) extra",
        ),
        (
            (
                "sources: {t: {cmd: x, format: sarif}, u: {cmd: y, format: sarif}}\n"
                "rules: {r: {match: {source: nope, id: x}, prompt: q}}"
            ),
            "rules.r.match.source: unknown source 'nope'; defined: t, u",
        ),
        (RULES + "{match: {source: t, id: ''}, prompt: q}", "rules.r.match.id: must not be empty"),
        (RULES + "{match: {source: t}, prompt: q}", "rules.r.match.id: required"),
        (RULES + "{match: {source: '', id: x}, prompt: q}", "rules.r.match.source: must not be"),
        (RULES + MATCH + "prompt: q, severity: ''}", "rules.r.severity: must not be empty"),
        (RULES + MATCH + "prompt: ' '}", "rules.r.prompt: must not be empty"),
        (
            RULES + MATCH + "prompt: q, severity: fatal}",
            "rules.r.severity: expected one of error, warning, info, got 'fatal'",
        ),
        (RULES + MATCH + "prompt: q, sev: error}", "rules.r: unknown key(s) sev"),
        (
            RULES + MATCH + "prompt: q}\n  r2:\n    " + MATCH + "prompt: q}",
            "rules.r2.match: same source and id as rules.r",
        ),
        (
            RULES + MATCH + "triage: never}",
            "rules.r.triage: expected one of none, one-shot, agent-session, got 'never'",
        ),
    ],
)
def test_invalid_rules(tmp_path: Path, text: str, error: str) -> None:
    with pytest.raises(ConfigError, match=f"^{re.escape(error)}"):
        _ = load_config(write(tmp_path, text))


def candidate(rule_id: str, prompt: str | None = None, *, error: bool = False) -> Candidate:
    return Candidate(
        source="tool",
        rule_id=rule_id,
        path="a.py",
        start_line=1,
        end_line=1,
        message="m",
        prompt=prompt,
        severity=Severity.ERROR if error else None,
    )


RULE = RuleConfig(rule_id="r", source="tool", match_id="x", prompt="rule?", severity=Severity.INFO)


def test_rule_overrides_candidate_prompt_and_severity() -> None:
    found = candidate("x", "own?", error=True)
    findings, dropped = apply_rules([found], (RULE,))
    assert findings == [
        Finding(
            candidate=found,
            prompt="rule?",
            severity=Severity.INFO,
            status=Status.UNTRIAGED,
            reason="no-triage",
        )
    ]
    assert not dropped


def test_candidate_prompt_and_severity_are_used_without_rule() -> None:
    findings, _ = apply_rules([candidate("y", "own?", error=True), candidate("z", "own?")], (RULE,))
    assert [(f.prompt, f.severity) for f in findings] == [("own?", "error"), ("own?", "warning")]


def test_rules_match_on_source_and_id() -> None:
    other_source = Candidate(
        source="other", rule_id="x", path="a.py", start_line=1, end_line=1, message="m"
    )
    findings, dropped = apply_rules([other_source, other_source, candidate("q")], (RULE,))
    assert findings == []
    assert dropped == {"other:x": 2, "tool:q": 1}


def test_rule_entry_may_omit_prompt_and_severity(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, RULES + "{match: {source: t, id: x}}\n"))
    assert config.rules == (RuleConfig(rule_id="r", source="t", match_id="x"),)


def test_rule_without_prompt_or_severity_keeps_the_candidates_own() -> None:
    bare = RuleConfig(rule_id="r", source="tool", match_id="x")
    findings, dropped = apply_rules([candidate("x", "own?", error=True)], (bare,))
    assert [(f.prompt, f.severity) for f in findings] == [("own?", "error")]
    assert not dropped


def test_rule_severity_alone_still_needs_a_question_from_somewhere() -> None:
    only_severity = RuleConfig(rule_id="r", source="tool", match_id="x", severity=Severity.ERROR)
    findings, dropped = apply_rules([candidate("x"), candidate("x", "own?")], (only_severity,))
    assert [(f.prompt, f.severity) for f in findings] == [("own?", "error")]
    assert dropped == {"tool:x": 1}


def test_rule_entry_may_set_a_triage_level(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, RULES + MATCH + "triage: none}\n"))
    assert config.rules == (
        RuleConfig(rule_id="r", source="t", match_id="x", triage=TriageLevel.NONE),
    )


GRADED = RuleConfig(rule_id="r", source="tool", match_id="x", triage=TriageLevel.ONE_SHOT)


def test_level_comes_from_the_rule_then_the_default() -> None:
    findings, _ = apply_rules([candidate("x", "q?"), candidate("y", "q?")], (GRADED,))
    assert [f.level for f in findings] == [TriageLevel.ONE_SHOT, TriageLevel.NONE]
    findings, _ = apply_rules([candidate("y", "q?")], (GRADED,), TriageLevel.ONE_SHOT)
    assert [f.level for f in findings] == [TriageLevel.ONE_SHOT]


def test_a_forced_level_wins_over_the_rule_and_the_default() -> None:
    findings, _ = apply_rules(
        [candidate("x", "q?"), candidate("y", "q?")],
        (GRADED,),
        TriageLevel.ONE_SHOT,
        forced=TriageLevel.NONE,
    )
    assert [f.level for f in findings] == [TriageLevel.NONE, TriageLevel.NONE]


def test_a_rule_with_only_a_level_keeps_the_candidates_question_and_severity() -> None:
    findings, _ = apply_rules([candidate("x", "own?", error=True)], (GRADED,))
    assert [(f.prompt, f.severity, f.level) for f in findings] == [
        ("own?", Severity.ERROR, TriageLevel.ONE_SHOT)
    ]


NO_TRIAGE = "sources: {t: {cmd: x, format: sarif}}\n"


def test_triage_defaults(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, NO_TRIAGE))
    assert config.triage == TriageConfig()
    assert config.triage.default == TriageLevel.NONE
    assert config.triage.one_shot is None
    assert OneShotConfig().model == DEFAULT_MODEL == "claude-opus-5"


def test_triage_settings(tmp_path: Path) -> None:
    text = NO_TRIAGE + (
        "triage:\n"
        "  default: one-shot\n"
        "  max_calls: 3\n"
        "  concurrency: 1\n"
        "  one-shot: {backend: command, command: 'llm -m m', max_candidates_per_call: 2,"
        " max_file_lines: 10, context_lines: 0}\n"
    )
    assert load_config(write(tmp_path, text)).triage == TriageConfig(
        default=TriageLevel.ONE_SHOT,
        max_calls=3,
        concurrency=1,
        one_shot=OneShotConfig(
            backend=Backend.COMMAND,
            command=("llm", "-m", "m"),
            max_candidates_per_call=2,
            max_file_lines=10,
            context_lines=0,
        ),
    )


def test_api_backend_model(tmp_path: Path) -> None:
    text = NO_TRIAGE + "triage: {one-shot: {backend: api, model: claude-sonnet-5}}\n"
    assert load_config(write(tmp_path, text)).triage.one_shot == OneShotConfig(
        backend=Backend.API, model="claude-sonnet-5"
    )


def test_api_backend_defaults_to_the_default_model(tmp_path: Path) -> None:
    text = NO_TRIAGE + "triage: {one-shot: {backend: api}}\n"
    one_shot = load_config(write(tmp_path, text)).triage.one_shot
    assert one_shot is not None
    assert one_shot.model == DEFAULT_MODEL


@pytest.mark.parametrize(
    ("triage", "error"),
    [
        ("3", "triage: expected a mapping"),
        ("{max_calls: 0}", "triage.max_calls: expected an integer >= 1, got 0"),
        ("{concurrency: true}", "triage.concurrency: expected an integer >= 1, got True"),
        (
            "{default: maybe}",
            "triage.default: expected one of none, one-shot, agent-session, got 'maybe'",
        ),
        (
            "{backend: api}",
            (
                "triage: unknown key(s) backend; allowed: agent-session, concurrency, default,"
                " max_calls, one-shot"
            ),
        ),
        ("{one-shot: 3}", "triage.one-shot: expected a mapping"),
        ("{one-shot: {}}", "triage.one-shot.backend: required"),
        (
            "{one-shot: {backend: magic}}",
            "triage.one-shot.backend: expected one of command, api, got 'magic'",
        ),
        ("{one-shot: {backend: api, retries: 2}}", "triage.one-shot: unknown key(s) retries"),
        ("{one-shot: {backend: api, model: ''}}", "triage.one-shot.model: must not be empty"),
        (
            "{one-shot: {backend: api, max_candidates_per_call: 0}}",
            "triage.one-shot.max_candidates_per_call: expected an integer >= 1, got 0",
        ),
        (
            "{one-shot: {backend: api, max_file_lines: 0}}",
            "triage.one-shot.max_file_lines: expected an integer >= 1, got 0",
        ),
        (
            "{one-shot: {backend: api, context_lines: -1}}",
            "triage.one-shot.context_lines: expected an integer >= 0, got -1",
        ),
        (
            "{one-shot: {backend: command}}",
            "triage.one-shot.command: required with backend 'command'",
        ),
        (
            "{one-shot: {backend: command, command: 'llm {files}'}}",
            "triage.one-shot.command: {files} is not available here",
        ),
        (
            "{one-shot: {backend: command, command: 3}}",
            "triage.one-shot.command: expected a string",
        ),
        ("{default: one-shot}", "triage.default: one-shot needs a triage.one-shot block"),
        ("{agent-session: {}}", "triage.agent-session.command: required"),
        (
            "{agent-session: {command: 'claude -p {files}'}}",
            "triage.agent-session.command: {files} is not available here",
        ),
        (
            "{agent-session: {command: claude, timeout: 0}}",
            "triage.agent-session.timeout: expected an integer >= 1, got 0",
        ),
        (
            "{agent-session: {command: claude, max_candidates_per_call: 0}}",
            "triage.agent-session.max_candidates_per_call: expected an integer >= 1, got 0",
        ),
        (
            "{agent-session: {command: claude, model: x}}",
            "triage.agent-session: unknown key(s) model",
        ),
        (
            "{default: agent-session}",
            "triage.default: agent-session needs a triage.agent-session block",
        ),
    ],
)
def test_invalid_triage(tmp_path: Path, triage: str, error: str) -> None:
    with pytest.raises(ConfigError, match=f"^{re.escape(error)}"):
        _ = load_config(write(tmp_path, NO_TRIAGE + f"triage: {triage}\n"))


def test_a_rule_level_needs_its_block(tmp_path: Path) -> None:
    with pytest.raises(
        ConfigError, match=r"^rules\.r\.triage: one-shot needs a triage\.one-shot block$"
    ):
        _ = load_config(write(tmp_path, RULES + MATCH + "triage: one-shot}\n"))


def test_require_judge() -> None:
    require_judge(TriageConfig(), TriageLevel.NONE, "--triage")
    require_judge(TriageConfig(one_shot=OneShotConfig()), TriageLevel.ONE_SHOT, "--triage")
    with pytest.raises(ConfigError, match=r"^--triage: one-shot needs a triage\.one-shot block$"):
        require_judge(TriageConfig(), TriageLevel.ONE_SHOT, "--triage")
    require_judge(TriageConfig(agent=AgentConfig()), TriageLevel.AGENT_SESSION, "--triage")
    with pytest.raises(ConfigError, match=r"needs a triage\.agent-session block$"):
        require_judge(TriageConfig(), TriageLevel.AGENT_SESSION, "--triage")


def test_agent_session_settings(tmp_path: Path) -> None:
    text = NO_TRIAGE + (
        "triage:\n"
        "  default: agent-session\n"
        "  agent-session: {command: 'claude -p --max-turns 30', max_candidates_per_call: 2,"
        " timeout: 60}\n"
    )
    assert load_config(write(tmp_path, text)).triage == TriageConfig(
        default=TriageLevel.AGENT_SESSION,
        agent=AgentConfig(
            command=("claude", "-p", "--max-turns", "30"), max_candidates_per_call=2, timeout=60
        ),
    )


def test_agent_session_defaults(tmp_path: Path) -> None:
    text = NO_TRIAGE + "triage: {agent-session: {command: claude}}\n"
    assert load_config(write(tmp_path, text)).triage.agent == AgentConfig(command=("claude",))
    assert (AgentConfig().max_candidates_per_call, AgentConfig().timeout) == (5, 600)
