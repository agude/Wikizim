"""Tests for the wiki command-line interface."""

import runpy
import sys

import pytest

from wikizim import __version__
from wikizim.cli import main


def test_main_succeeds_without_arguments() -> None:
    assert main([]) == 0


def test_version_flag_prints_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == f"wiki {__version__}\n"


def test_module_entry_point_runs_main(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["wiki"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("wikizim", run_name="__main__")
    assert exit_info.value.code == 0
