import pytest

from hybrid_check.cli import main


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        _ = main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == "hybrid-check 0.1.0\n"


def test_no_arguments_does_nothing() -> None:
    assert main([]) == 0
