import json
import sys
import textwrap
from pathlib import Path

import pytest
from gitrepo import commit

from codejury.config import Config, SourceConfig
from codejury.model import Candidate, Severity
from codejury.scope import Scope
from codejury.sources import SourceError, collect, expand, prepare


def config(root: Path, *sources: SourceConfig) -> Config:
    return Config(root=root.resolve(), context="", sources=sources, rules=())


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
    files = ["a.py", "-rf.py", "@args"]
    assert expand(("t", "{files}", "--x"), files) == ["t", "a.py", "./-rf.py", "./@args", "--x"]
    assert expand(("t", "{files}"), []) == ["t"]
    assert expand(("t", "."), ["a.py"]) == ["t", "."]


def test_command_source_runs_in_root_and_ignores_exit_code(tmp_path: Path) -> None:
    echo = SourceConfig(
        name="echo", cmd=(*tool(tmp_path, "echo", ECHO_ARGS), "{files}"), parser="hc-json"
    )
    scope = Scope(changed={"a.py": [(1, 1)], "-x.py": [(1, 1)]})
    collected = collect(prepare(config(tmp_path, echo)), scope, tmp_path.resolve())
    assert collected.errors == []
    assert collected.candidates == [
        Candidate(source="echo", rule_id="r", path="-x.py", start_line=1, end_line=1, message=""),
        Candidate(source="echo", rule_id="r", path="a.py", start_line=1, end_line=1, message=""),
    ]


def test_broken_source_does_not_stop_the_others(tmp_path: Path) -> None:
    broken = SourceConfig(
        name="broken",
        cmd=tool(tmp_path, "broken", "import sys\nsys.stderr.write('boom\\n')\nprint('not json')"),
        parser="hc-json",
    )
    good = SourceConfig(
        name="good", cmd=(*tool(tmp_path, "good", ECHO_ARGS), "x.py"), parser="hc-json"
    )
    collected = collect(prepare(config(tmp_path, broken, good)), Scope(), tmp_path.resolve())
    assert [c.path for c in collected.candidates] == ["x.py"]
    assert len(collected.errors) == 1
    assert collected.errors[0].startswith("broken: cannot parse output (JSONDecodeError")
    assert collected.errors[0].endswith("stderr:\nboom")


def test_stderr_is_trimmed_to_five_lines(tmp_path: Path) -> None:
    noisy = SourceConfig(
        name="noisy",
        cmd=tool(tmp_path, "noisy", "import sys\nsys.stderr.write('\\n'.join('0123456789'))"),
        parser="hc-json",
    )
    collected = collect(prepare(config(tmp_path, noisy)), Scope(), tmp_path)
    assert collected.errors[0].endswith("stderr:\n0\n1\n2\n3\n4")


def test_parse_error_without_stderr(tmp_path: Path) -> None:
    quiet = SourceConfig(
        name="quiet", cmd=tool(tmp_path, "quiet", "print('{}')"), parser="eslint-json"
    )
    collected = collect(prepare(config(tmp_path, quiet)), Scope(), tmp_path)
    assert collected.errors == [
        "quiet: cannot parse output (TypeError: expected a JSON array, got dict)"
    ]


def test_missing_command(tmp_path: Path) -> None:
    missing = SourceConfig(name="m", cmd=("no-such-tool-xyz",), parser="sarif")
    collected = collect(prepare(config(tmp_path, missing)), Scope(), tmp_path)
    assert collected.errors[0].startswith("m: cannot run no-such-tool-xyz: ")


def test_invalid_candidate_names_source_index_and_field(tmp_path: Path) -> None:
    records = [{"rule_id": "r", "path": "a", "start_line": 1}, {"rule_id": "r", "start_line": 1}]
    body = f"print({json.dumps(json.dumps(records))})"
    bad = SourceConfig(name="bad", cmd=tool(tmp_path, "bad", body), parser="hc-json")
    collected = collect(prepare(config(tmp_path, bad)), Scope(), tmp_path)
    assert collected.errors == ["bad: candidate [1]: path: expected a non-empty string"]


def test_output_that_is_not_a_list(tmp_path: Path) -> None:
    source = SourceConfig(name="obj", cmd=tool(tmp_path, "obj", "print('{}')"), parser="hc-json")
    collected = collect(prepare(config(tmp_path, source)), Scope(), tmp_path)
    assert collected.errors == ["obj: expected a list of candidates, got dict"]


def test_sources_without_files_in_scope_are_skipped(tmp_path: Path) -> None:
    php = SourceConfig(name="php", cmd=("never-run",), parser="sarif", include=("*.php",))
    echo = SourceConfig(
        name="echo", cmd=(*tool(tmp_path, "echo", ECHO_ARGS), "{files}"), parser="hc-json"
    )
    scope = Scope(changed={"a.py": [(1, 1)]})
    collected = collect(prepare(config(tmp_path, php, echo)), scope, tmp_path.resolve())
    assert collected.skipped == ["php"]
    assert [c.path for c in collected.candidates] == ["a.py"]
    assert collected.errors == []


def test_include_in_paths_mode_looks_at_the_project(repo: Path) -> None:
    _ = commit(repo, {"lib/a.py": "x\n"})
    echo = SourceConfig(
        name="echo",
        cmd=(*tool(repo, "echo", ECHO_ARGS), "{files}"),
        parser="hc-json",
        include=("*.py",),
    )
    collected = collect(prepare(config(repo, echo)), Scope(paths=("lib",)), repo)
    assert collected.skipped == []
    assert [c.path for c in collected.candidates] == ["lib"]


def test_undecodable_output_is_replaced_not_fatal(tmp_path: Path) -> None:
    body = """
        import sys
        record = b'{"rule_id": "r", "path": "a", "start_line": 1, "message": "caf\\xe9"}'
        sys.stdout.buffer.write(b"[" + record + b"]")
    """
    latin = SourceConfig(name="latin", cmd=tool(tmp_path, "latin", body), parser="hc-json")
    collected = collect(prepare(config(tmp_path, latin)), Scope(), tmp_path)
    assert [c.message for c in collected.candidates] == ["caf\ufffd"]


PLUGIN = """
    from dataclasses import dataclass

    @dataclass
    class Hit:
        path: str

    def run(files, options):
        return [{"rule_id": options["rule"], "path": Hit(f).path, "start_line": 1} for f in files]

    def parse(stdout):
        return [{"rule_id": "custom", "path": stdout.strip(), "start_line": 2}]

    def where(files, options):
        import os
        return [{"rule_id": "cwd", "path": os.path.join(os.getcwd(), "x.py"), "start_line": 1}]

    def explode(files, options):
        raise RuntimeError("kaboom")

    not_callable = 3
"""


def test_python_source_and_custom_parsers(tmp_path: Path) -> None:
    _ = (tmp_path / "plugin.py").write_text(textwrap.dedent(PLUGIN), encoding="utf-8")
    sources = (
        SourceConfig(name="py", python="plugin.py:run", options={"rule": "layer"}),
        SourceConfig(
            name="custom", cmd=(sys.executable, "-c", "print('b.py')"), parser="plugin.py:parse"
        ),
        SourceConfig(name="stdlib", cmd=(sys.executable, "-c", "print('[]')"), parser="json:loads"),
    )
    scope = Scope(paths=("a.py",))
    collected = collect(prepare(config(tmp_path, *sources)), scope, tmp_path)
    assert collected.errors == []
    assert [(c.source, c.rule_id, c.path, c.start_line) for c in collected.candidates] == [
        ("py", "layer", "a.py", 1),
        ("custom", "custom", "b.py", 2),
    ]


def test_python_source_runs_in_the_project_root(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = (tmp_path / "plugin.py").write_text(textwrap.dedent(PLUGIN), encoding="utf-8")
    monkeypatch.chdir(tmp_path_factory.mktemp("elsewhere"))
    source = SourceConfig(name="py", python="plugin.py:where")
    collected = collect(prepare(config(tmp_path, source)), Scope(), tmp_path.resolve())
    assert [c.path for c in collected.candidates] == ["x.py"]


def test_plugin_exception_becomes_source_error(tmp_path: Path) -> None:
    _ = (tmp_path / "plugin.py").write_text(textwrap.dedent(PLUGIN), encoding="utf-8")
    boom = SourceConfig(name="boom", python="plugin.py:explode")
    collected = collect(prepare(config(tmp_path, boom)), Scope(), tmp_path)
    assert collected.errors == ["boom: plugin raised RuntimeError: kaboom"]


@pytest.mark.parametrize(
    ("source", "error"),
    [
        (
            SourceConfig(name="s", cmd=("t",), parser="nope"),
            (
                "s: unknown format 'nope'; built-in formats: eslint-json, hc-json, "
                "opengrep-json, phpstan-json, sarif"
            ),
        ),
        (SourceConfig(name="s", python="missing.py:run"), "s: cannot import 'missing.py': "),
        (SourceConfig(name="s", python="no_such_module_xyz:run"), "s: cannot import 'no_such"),
        (
            SourceConfig(name="s", python="plugin.py:absent"),
            "s: 'plugin.py:absent' is not callable",
        ),
        (SourceConfig(name="s", python="plugin.py:not_callable"), "s: 'plugin.py:not_callable' is"),
    ],
)
def test_prepare_fails_before_running_anything(
    tmp_path: Path, source: SourceConfig, error: str
) -> None:
    _ = (tmp_path / "plugin.py").write_text(textwrap.dedent(PLUGIN), encoding="utf-8")
    with pytest.raises(SourceError) as raised:
        _ = prepare(config(tmp_path, source))
    assert str(raised.value).startswith(error)


def test_hc_json_records_round_trip(tmp_path: Path) -> None:
    record = {
        "rule_id": "r",
        "path": "a.py",
        "start_line": 3,
        "end_line": 4,
        "message": "m",
        "prompt": "q",
        "severity": "info",
    }
    script = f"print({json.dumps(json.dumps([record]))})"
    source = SourceConfig(name="s", cmd=(sys.executable, "-c", script), parser="hc-json")
    collected = collect(prepare(config(tmp_path, source)), Scope(), tmp_path)
    assert collected.candidates == [
        Candidate(
            source="s",
            rule_id="r",
            path="a.py",
            start_line=3,
            end_line=4,
            message="m",
            prompt="q",
            severity=Severity.INFO,
        )
    ]
