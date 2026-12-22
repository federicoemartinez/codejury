import shlex
from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import assert_never, cast

import yaml

from codejury.model import Candidate, Finding, Severity, Status, TriageLevel

FILES_PLACEHOLDER = "{files}"
DEFAULT_MODEL = "claude-opus-5"


class Backend(StrEnum):
    COMMAND = "command"
    API = "api"


_TOP_KEYS = frozenset({"context", "sources", "rules", "triage"})
_SOURCE_KEYS = frozenset({"cmd", "format", "python", "include", "options"})
_RULE_KEYS = frozenset({"match", "severity", "prompt", "triage"})
_MATCH_KEYS = frozenset({"source", "id"})
_TRIAGE_KEYS = frozenset(
    {"default", "max_calls", "concurrency", TriageLevel.ONE_SHOT, TriageLevel.AGENT_SESSION}
)
_ONE_SHOT_KEYS = frozenset(
    {"backend", "command", "model", "max_candidates_per_call", "max_file_lines", "context_lines"}
)
_AGENT_KEYS = frozenset({"command", "max_candidates_per_call", "timeout"})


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
    prompt: str | None = None
    severity: Severity | None = None
    triage: TriageLevel | None = None


# what a candidate without a rules entry gets: nothing is overridden
_NO_RULE = RuleConfig(rule_id="", source="", match_id="")


@dataclass(frozen=True)
class OneShotConfig:
    backend: Backend = Backend.API
    command: tuple[str, ...] = ()
    model: str = DEFAULT_MODEL
    max_candidates_per_call: int = 15
    max_file_lines: int = 800
    context_lines: int = 20


@dataclass(frozen=True)
class AgentConfig:
    command: tuple[str, ...] = ()
    max_candidates_per_call: int = 5
    timeout: int = 600


@dataclass(frozen=True)
class TriageConfig:
    default: TriageLevel = TriageLevel.NONE
    max_calls: int = 50
    concurrency: int = 4
    one_shot: OneShotConfig | None = None
    agent: AgentConfig | None = None


@dataclass(frozen=True)
class Config:
    root: Path
    context: str
    sources: tuple[SourceConfig, ...]
    rules: tuple[RuleConfig, ...]
    triage: TriageConfig = TriageConfig()


def load_config(path: Path) -> Config:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        msg = f"cannot read config: {exc}"
        raise ConfigError(msg) from exc
    try:
        _reject_duplicate_keys(yaml.compose(text, Loader=yaml.SafeLoader), path)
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
    triage = _triage(top["triage"]) if "triage" in top else TriageConfig()
    require_judge(triage, triage.default, "triage.default")
    for rule in rules:
        if rule.triage is not None:
            require_judge(triage, rule.triage, f"rules.{rule.rule_id}.triage")
    return Config(
        root=path.resolve().parent,
        context=_context(top.get("context", "")),
        sources=sources,
        rules=rules,
        triage=triage,
    )


def require_judge(triage: TriageConfig, level: TriageLevel, where: str) -> None:
    match level:
        case TriageLevel.NONE:
            configured = True
        case TriageLevel.ONE_SHOT:
            configured = triage.one_shot is not None
        case TriageLevel.AGENT_SESSION:
            configured = triage.agent is not None
        case _:
            assert_never(level)
    if not configured:
        msg = f"{where}: {level} needs a triage.{level} block"
        raise ConfigError(msg)


def apply_rules(
    candidates: list[Candidate],
    rules: tuple[RuleConfig, ...],
    default: TriageLevel = TriageLevel.NONE,
    forced: TriageLevel | None = None,
) -> tuple[list[Finding], Counter[str]]:
    by_match = {(rule.source, rule.match_id): rule for rule in rules}
    findings: list[Finding] = []
    dropped: Counter[str] = Counter()
    for candidate in candidates:
        rule = by_match.get((candidate.source, candidate.rule_id), _NO_RULE)
        prompt = rule.prompt or candidate.prompt
        if not prompt:
            dropped[f"{candidate.source}:{candidate.rule_id}"] += 1
            continue
        severity = rule.severity or candidate.severity or Severity.WARNING
        findings.append(
            Finding(
                candidate=candidate,
                prompt=prompt,
                severity=severity,
                status=Status.UNTRIAGED,
                reason="no-triage",
                level=forced or rule.triage or default,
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
        parser=_text(raw["format"], f"{where}.format"),
        include=include,
    )


def _argv(value: object, where: str) -> tuple[str, ...]:
    command = _text(value, where)
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        msg = f"{where}: {exc}"
        raise ConfigError(msg) from exc
    misplaced = [
        token for token in argv if FILES_PLACEHOLDER in token and token != FILES_PLACEHOLDER
    ]
    if misplaced:
        msg = f"{where}: {FILES_PLACEHOLDER} must be a separate argument, found in {misplaced[0]!r}"
        raise ConfigError(msg)
    return tuple(argv)


def _ref(value: object, where: str) -> str:
    ref = _text(value, where)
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
    source = _text(match.get("source"), f"{where}.match.source")
    if source not in sources:
        defined = ", ".join(sorted(sources))
        msg = f"{where}.match.source: unknown source {source!r}; defined: {defined}"
        raise ConfigError(msg)
    return RuleConfig(
        rule_id=rule_id,
        source=source,
        match_id=_text(match.get("id"), f"{where}.match.id"),
        prompt=_text(raw["prompt"], f"{where}.prompt") if "prompt" in raw else None,
        severity=(
            _member(Severity, raw["severity"], f"{where}.severity") if "severity" in raw else None
        ),
        triage=_member(TriageLevel, raw["triage"], f"{where}.triage") if "triage" in raw else None,
    )


def _triage(value: object) -> TriageConfig:
    raw = _mapping(value, "triage")
    _check_keys(raw, _TRIAGE_KEYS, "triage")
    defaults = TriageConfig()
    return TriageConfig(
        default=_member(TriageLevel, raw.get("default", defaults.default), "triage.default"),
        max_calls=_count(raw.get("max_calls", defaults.max_calls), "triage.max_calls", 1),
        concurrency=_count(raw.get("concurrency", defaults.concurrency), "triage.concurrency", 1),
        one_shot=_one_shot(raw[TriageLevel.ONE_SHOT]) if TriageLevel.ONE_SHOT in raw else None,
        agent=(
            _agent(raw[TriageLevel.AGENT_SESSION]) if TriageLevel.AGENT_SESSION in raw else None
        ),
    )


def _one_shot(value: object) -> OneShotConfig:
    where = f"triage.{TriageLevel.ONE_SHOT}"
    raw = _mapping(value, where)
    _check_keys(raw, _ONE_SHOT_KEYS, where)
    backend = _member(Backend, raw.get("backend"), f"{where}.backend")
    command = _judge_command(raw["command"], f"{where}.command") if "command" in raw else ()
    if backend == Backend.COMMAND and not command:
        msg = f"{where}.command: required with backend {backend.value!r}"
        raise ConfigError(msg)
    defaults = OneShotConfig()
    return OneShotConfig(
        backend=backend,
        command=command,
        model=_text(raw["model"], f"{where}.model") if "model" in raw else defaults.model,
        max_candidates_per_call=_count(
            raw.get("max_candidates_per_call", defaults.max_candidates_per_call),
            f"{where}.max_candidates_per_call",
            1,
        ),
        max_file_lines=_count(
            raw.get("max_file_lines", defaults.max_file_lines), f"{where}.max_file_lines", 1
        ),
        context_lines=_count(
            raw.get("context_lines", defaults.context_lines), f"{where}.context_lines", 0
        ),
    )


def _agent(value: object) -> AgentConfig:
    where = f"triage.{TriageLevel.AGENT_SESSION}"
    raw = _mapping(value, where)
    _check_keys(raw, _AGENT_KEYS, where)
    defaults = AgentConfig()
    return AgentConfig(
        command=_judge_command(raw.get("command"), f"{where}.command"),
        max_candidates_per_call=_count(
            raw.get("max_candidates_per_call", defaults.max_candidates_per_call),
            f"{where}.max_candidates_per_call",
            1,
        ),
        timeout=_count(raw.get("timeout", defaults.timeout), f"{where}.timeout", 1),
    )


def _judge_command(value: object, where: str) -> tuple[str, ...]:
    argv = _argv(value, where)
    if FILES_PLACEHOLDER in argv:
        msg = f"{where}: {FILES_PLACEHOLDER} is not available here"
        raise ConfigError(msg)
    return argv


def _count(value: object, where: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        msg = f"{where}: expected an integer >= {minimum}, got {value!r}"
        raise ConfigError(msg)
    return value


def _reject_duplicate_keys(node: yaml.Node | None, path: Path) -> None:
    # PyYAML keeps the last of duplicated keys, which would silently drop a source
    if isinstance(node, yaml.MappingNode):
        seen: set[str] = set()
        for key, value in cast("list[tuple[yaml.Node, yaml.Node]]", node.value):
            if isinstance(key, yaml.ScalarNode):
                name = cast("str", key.value)
                if name in seen:
                    line = key.start_mark.line + 1
                    msg = f"{path}: line {line}: duplicate key {name!r}"
                    raise ConfigError(msg)
                seen.add(name)
            _reject_duplicate_keys(value, path)
    elif isinstance(node, yaml.SequenceNode):
        for item in cast("list[yaml.Node]", node.value):
            _reject_duplicate_keys(item, path)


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


def _context(value: object) -> str:
    if not isinstance(value, str):
        msg = "context: expected a string"
        raise ConfigError(msg)
    return value


def _text(value: object, where: str) -> str:
    if value is None:
        msg = f"{where}: required"
        raise ConfigError(msg)
    if not isinstance(value, str):
        msg = f"{where}: expected a string"
        raise ConfigError(msg)
    if not value.strip():
        msg = f"{where}: must not be empty"
        raise ConfigError(msg)
    return value


def _member[E: StrEnum](kind: type[E], value: object, where: str) -> E:
    text = _text(value, where)
    try:
        return kind(text)
    except ValueError:
        msg = f"{where}: expected one of {', '.join(kind)}, got {text!r}"
        raise ConfigError(msg) from None


def _text_list(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        msg = f"{where}: expected a list of strings"
        raise ConfigError(msg)
    items = cast("list[object]", value)
    return tuple(_text(item, f"{where}[{index}]") for index, item in enumerate(items))
