from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from tools import cli_reference
from tools.cli_reference import main, render


def _cli() -> argparse.ArgumentParser:
    """A small CLI shaped like baton's: a listed command with an action below it, and one without a help entry."""
    root = argparse.ArgumentParser(prog="baton", description="coordinate shared work")
    commands = root.add_subparsers(dest="command", metavar="<command>")
    board = commands.add_parser("board", help="the work board of a project", description="the work board")
    actions = board.add_subparsers(dest="action", metavar="<action>")
    move = actions.add_parser("move", help="move a card", description="move a card")
    move.add_argument(
        "--reason",
        help="why the card moves, shown to the people who hold a role on it and to everyone who reads its history",
    )
    commands.add_parser("heartbeat")  # started by a hook, no help entry
    commands.add_parser("inbox", help="what waits for you")
    return root


def test_lists_every_command_with_a_help_entry_in_the_cli_order() -> None:
    page = render(_cli())

    headings = [line for line in page.splitlines() if line.startswith("#")]
    assert headings == [
        "# baton command reference",
        "## Contents",
        "## baton",
        "## baton board",
        "### baton board move",
        "## baton inbox",
        "## See also",
    ]


def test_leaves_out_a_command_without_a_help_entry() -> None:
    page = render(_cli())

    assert "baton heartbeat" not in page


def test_the_contents_link_only_the_top_level_commands() -> None:
    page = render(_cli())

    contents = page.split("## Contents\n\n", 1)[1].split("\n\n", 1)[0]
    assert contents.splitlines() == ["- [`baton board`](#baton-board)", "- [`baton inbox`](#baton-inbox)"]


def test_wraps_help_at_the_same_width_whatever_the_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "40")
    narrow = render(_cli())
    monkeypatch.setenv("COLUMNS", "300")
    wide = render(_cli())

    assert narrow == wide
    longest = max(len(line) for line in narrow.split("### baton board move", 1)[1].splitlines())
    assert 40 < longest <= cli_reference.COLUMNS


def test_check_fails_on_a_stale_page_and_passes_once_it_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = tmp_path / "cli.md"
    page.write_text("# baton command reference\n\nan older page\n", encoding="utf-8")
    monkeypatch.setattr(cli_reference, "REFERENCE", page)
    monkeypatch.setattr(cli_reference, "ROOT", tmp_path)

    assert main(["--check"]) == 1
    assert page.read_text(encoding="utf-8").endswith("an older page\n")

    assert main([]) == 0
    assert main(["--check"]) == 0
    assert "## baton login\n" in page.read_text(encoding="utf-8")


def test_the_pipx_install_updates_pipxs_own_pip_first_as_the_install_guide_does() -> None:
    """Without it, pipx 1.6 and later update their shared pip during the install, with the requirements file, whose
    hashes then stop the install before the CLI (docs/how-to/install-the-clients.md)."""
    page = render(_cli())

    commands = [line for line in page.splitlines() if line.startswith("pipx ")]
    assert commands == [
        "pipx upgrade-shared",
        f'pipx install --pip-args="-c {cli_reference.REQUIREMENTS}" firefly-baton-cli',
    ]
