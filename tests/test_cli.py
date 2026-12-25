"""Tests for the wiki command-line interface."""

import json
import re
import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from wikizim import __version__
from wikizim.cli import ARCHIVE_VARIABLE, main


@pytest.fixture(autouse=True)
def configured_archive(archive_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ARCHIVE_VARIABLE, str(archive_path))


def test_version_flag_prints_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == f"wiki {__version__}\n"


def test_module_entry_point_runs_main(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["wiki", "info"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("wikizim", run_name="__main__")
    assert exit_info.value.code == 0


@pytest.mark.parametrize(
    "arguments",
    [
        ["info"],
        ["search", "granite"],
        ["search", "granite", "--no-snippets"],
        ["search", "zzzz"],
        ["outline", "Rock cooling"],
        ["find", "Granite", "rock"],
        ["find", "Granite", "crystals underground", "--limit", "1"],
        ["find", "Granite", "zzzz"],
        ["read", "Granite", "--include-refs"],
        ["read", "Basalt"],
        ["read", "Slate", "--section", "lead"],
    ],
)
def test_command_prints_text_and_json(
    capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    assert main(arguments) == 0
    assert capsys.readouterr().out.strip()
    assert main([*arguments, "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)
    assert captured.err == ""


@pytest.mark.parametrize(
    ("arguments", "exit_code"),
    [
        ([], 2),
        (["search"], 2),
        (["read", "Granite", "--bogus"], 2),
        (["read", "Granite", "--max-chars", "0"], 2),
        (["find", "Granite", "(", "--regex"], 2),
        (["info", "--zim", "/no/such.zim"], 1),
        (["read", "Granite ban"], 3),
        (["read", "Granite", "--section", "zzzz"], 3),
    ],
)
def test_failure_sets_the_exit_code_and_keeps_stdout_clean(
    capsys: pytest.CaptureFixture[str], arguments: list[str], exit_code: int
) -> None:
    assert main(arguments) == exit_code
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("wiki: ")

    assert main([*arguments, "--json"]) == exit_code
    captured = capsys.readouterr()
    assert captured.out == ""
    assert bool(json.loads(captured.err)["candidates"]) == (exit_code == 3)


@pytest.mark.parametrize("position", ["before", "after"])
def test_archive_flag_works_on_either_side_of_the_command(
    archive_path: Path, monkeypatch: pytest.MonkeyPatch, position: str
) -> None:
    monkeypatch.setenv(ARCHIVE_VARIABLE, "/no/such.zim")
    flag = ["--zim", str(archive_path)]
    assert main([*flag, "info"] if position == "before" else ["info", *flag]) == 0


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["physics_nopic_2026-12"], None),
        # A mini archive has only the lead of each article.
        (["all_mini_2026-12"], None),
        (["all_nopic_2026-03", "all_maxi_2026-08", "all_mini_2026-12"], "all_maxi_2026-08"),
        (["all_nopic_2026-08", "all_maxi_2026-08"], "all_nopic_2026-08"),
        (["all_maxi_2026-08", "all_nopic_2026-08"], "all_nopic_2026-08"),
        (["all_nopic_2026-06 (1)", "all_nopic_2026-08"], "all_nopic_2026-08"),
        (["all_nopic_2026-06", "all_nopic_2026-08 (1)"], "all_nopic_2026-08 (1)"),
        (["all_nopic_2026-06", "all_renamed"], "all_nopic_2026-06"),
    ],
)
def test_default_archive_is_the_newest_complete_one(
    archive_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    names: list[str],
    expected: str | None,
) -> None:
    monkeypatch.delenv(ARCHIVE_VARIABLE)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    directory = tmp_path / "wikizim"
    directory.mkdir()
    for name in names:
        shutil.copy(archive_path, directory / f"wikipedia_en_{name}.zim")
    # A dead link to a removed archive is not a choice.
    (directory / "wikipedia_en_all_nopic_2027-01.zim").symlink_to(tmp_path / "removed.zim")

    assert main(["info", "--json"]) == (0 if expected else 2)
    if expected:
        chosen = json.loads(capsys.readouterr().out)["archive_path"]
        assert Path(chosen).name == f"wikipedia_en_{expected}.zim"


def test_warning_goes_to_stderr(
    unindexed_archive_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["search", "granite", "--json", "--zim", str(unindexed_archive_path)]) == 0
    captured = capsys.readouterr()
    assert captured.err.startswith("wiki: warning: ")
    assert json.loads(captured.out)["hits"]


def test_query_that_looks_like_the_json_flag_is_a_query(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["find", "Granite", "--", "--json"]) == 0
    assert capsys.readouterr().out.startswith("# Granite")
    assert main(["read", "--", "--json"]) == 3
    assert capsys.readouterr().err.startswith("wiki: ")


def test_search_describes_each_hit(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["search", "granitic rock", "--mode", "title"]) == 0
    text = capsys.readouterr().out
    assert "1. Granite (" in text
    assert "via 'Granitic rock'" in text
    assert "path: Granite\n" in text

    assert main(["search", "basalt", "--mode", "title"]) == 0
    assert "disambiguation page" in capsys.readouterr().out


def test_search_past_the_last_hit_does_not_blame_the_query(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["search", "granite", "--offset", "100"]) == 0
    text = capsys.readouterr().out
    assert "offset 100" in text
    assert "keywords" not in text

    assert main(["search", "zzzz"]) == 0
    assert "keywords" in capsys.readouterr().out


def test_find_tells_that_matches_are_missing(capsys: pytest.CaptureFixture[str]) -> None:
    arguments = ["find", "List of quarries", "quarry"]
    assert main([*arguments, "--limit", "2"]) == 0
    assert "--limit" in capsys.readouterr().out
    assert main([*arguments, "--limit", "100"]) == 0
    assert "--limit" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("arguments", "path", "section_id"),
    [
        # A shell rejects these parentheses unless they are quoted.
        (["--section", "lead", "--include-links", "Granite_(band)"], "Granite_(band)", "0"),
        # These names look like options.
        (["--section=-ite", "--", "-ite"], "-ite", "1"),
    ],
)
def test_printed_continuation_runs_in_a_shell(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    arguments: list[str],
    path: str,
    section_id: str,
) -> None:
    assert main(["read", "--max-chars", "12", *arguments]) == 0
    match = re.search(r"Continue: (wiki .*)\]$", capsys.readouterr().out)
    assert match
    result = run_in_shell(match.group(1), tmp_path)
    assert result["article"]["path"] == path
    assert result["section_ids"] == [section_id]
    assert 0 < result["offset"] <= 12


@pytest.mark.parametrize("query", ["the granite's", "-granite"])
def test_printed_search_continuation_runs_in_a_shell(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, query: str
) -> None:
    arguments = ["search", "--mode=fulltext", "--no-snippets", "--limit=1"]
    assert main([*arguments, "--limit=2", "--json", "--", query]) == 0
    expected = json.loads(capsys.readouterr().out)["hits"]
    assert len(expected) == 2

    assert main([*arguments, "--", query]) == 0
    match = re.search(r"More: (wiki .*)\]$", capsys.readouterr().out)
    assert match
    assert run_in_shell(match.group(1), tmp_path)["hits"] == expected[1:]


def run_in_shell(command: str, tmp_path: Path) -> dict[str, Any]:
    """Run a printed wiki command as a shell reads it, and return its JSON."""
    recorder = tmp_path / "wiki"
    recorder.write_text(f'#!/bin/sh\nexec {sys.executable} -m wikizim --json "$@"\n')
    recorder.chmod(0o755)
    finished = subprocess.run(
        ["/bin/sh", "-c", f'PATH="{tmp_path}:$PATH"; {command}'],
        capture_output=True,
        text=True,
        check=True,
    )
    result: dict[str, Any] = json.loads(finished.stdout)
    return result
