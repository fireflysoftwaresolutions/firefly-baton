"""The CLI keeps up with its contract and its audience: every command contracts/hooks.md names exists, and help leads
with non-code work (AGENTS.md, "General purpose, never code first")."""

from __future__ import annotations

import argparse
import io
import json
import re
import tomllib
from collections.abc import Iterator
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from baton_cli.cli import _parser, run
from baton_cli.context import Context

HOOKS = Path(__file__).resolve().parents[3] / "contracts" / "hooks.md"
PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"
# baton watch ships as the extra firefly-baton-cli[watch] (ADR 0039), built after these commands.
SEPARATE_EXTRA = ("watch",)
# AGENTS.md: git, branches and commits appear only where the work really is code. The pull request check is.
ONLY_ABOUT_CODE = frozenset({"baton ci", "baton ci check-pr"})
CODE_WORDS = re.compile(r"\b(git|branch|commit|pull request|repository|src/|\.py)\b", re.IGNORECASE)


def named_commands() -> list[str]:
    """Every ``baton …`` command a backticked span of hooks.md names, its alternatives (``start\\|close``) expanded."""
    found: set[str] = set()
    for span in re.findall(r"`(baton [^`]+)`", HOOKS.read_text(encoding="utf-8")):
        words: list[list[str]] = []
        for token in span.split()[1:]:
            if not re.fullmatch(r"[a-z][a-z-]*(\\?\|[a-z][a-z-]*)*", token):
                break
            words.append(re.split(r"\\?\|", token))
        if not words:
            continue
        combinations = [[]]
        for alternatives in words:
            combinations = [[*done, word] for done in combinations for word in alternatives]
        found |= {" ".join(words) for words in combinations}
    commands = sorted(command for command in found if command.split()[0] not in SEPARATE_EXTRA)
    if len(commands) < 50 or "plan work" not in commands:
        raise AssertionError(
            f"read only {len(commands)} commands from {HOOKS.name}: the reader no longer fits its tables"
        )
    return commands


@pytest.mark.parametrize("command", named_commands())
def test_every_command_the_hooks_contract_names_exists(command: str) -> None:
    out, err = io.StringIO(), io.StringIO()

    with redirect_stdout(io.StringIO()) as shown:
        code = run([*command.split(), "--help"], Context({}, out=out, err=err))

    assert code == 0, err.getvalue()
    assert shown.getvalue().startswith(f"usage: baton {command}")


def _parsers(parser: argparse.ArgumentParser, prefix: str = "baton") -> Iterator[tuple[str, argparse.ArgumentParser]]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, child in action.choices.items():
                yield f"{prefix} {name}", child
                yield from _parsers(child, f"{prefix} {name}")


def test_the_first_example_of_every_command_is_work_of_any_kind_not_code_only() -> None:
    examples = {
        name: [line.strip() for line in (child.epilog or "").splitlines()[1:] if line.strip()]
        for name, child in _parsers(_parser())
        if child.epilog
    }

    leading_with_code = {
        name: lines[0]
        for name, lines in examples.items()
        if CODE_WORDS.search(lines[0]) and name not in ONLY_ABOUT_CODE
    }

    assert len(examples) >= 20
    assert leading_with_code == {}


def test_the_top_level_help_names_research_documents_and_data_before_code() -> None:
    text = _parser().format_help()

    assert text.index("research") < text.index("code")
    assert "baton plan work" in text.split("examples:")[1].splitlines()[1]


def _help(command: str, monkeypatch: pytest.MonkeyPatch) -> str:
    """``baton <command> --help`` on one line per entry: wide enough that argparse breaks no word, then unwrapped."""
    monkeypatch.setenv("COLUMNS", "1000")
    parser = dict(_parsers(_parser()))[f"baton {command}"]
    return " ".join(parser.format_help().split())


@pytest.mark.parametrize(
    ("command", "first", "then"),
    [
        ("claim", "watched folder", "git repository"),
        ("who", "watched folder", "git repository"),
        ("check", "watched folder", "git repository"),
        ("task add", "research", "feature"),
        ("lesson add", "research", "bug"),
        ("trace", "document", "commit"),
    ],
)
def test_help_names_work_of_any_kind_before_code(
    command: str, first: str, then: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = _help(command, monkeypatch)
    # Whole words: "bug" must not match the --debug option every command has.
    first_at, then_at = (re.search(rf"\b{re.escape(words)}\b", text) for words in (first, then))

    assert first_at, f"baton {command} --help never names {first!r}"
    assert then_at, f"baton {command} --help never names {then!r}"
    assert first_at.start() < then_at.start()


@pytest.mark.parametrize(
    ("command", "says"),
    [
        ("claim", "such as drafts/**"),
        ("tasks", "such as acme/eu-fee-launch"),
        ("task ls", "such as acme/eu-fee-launch"),
        ("trace", "item:RS-ihu5cyodam75"),
        ("task", "linked to the branch when you work in a git repository"),
    ],
)
def test_help_examples_are_a_piece_of_work_and_a_branch_only_where_the_work_is_code(
    command: str, says: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = _help(command, monkeypatch)

    assert says in text
    assert "src/" not in text


def test_who_help_says_exit_3_also_means_another_session_of_yours_holds_the_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The check answers a conflict, and baton who exits 3, for a claim you hold in another of your sessions too."""
    text = _help("who", monkeypatch)

    assert "exit 3 when it is held by another session, yours or someone else's" in text


def test_handoff_accept_help_says_documents_go_to_the_chat_working_in_their_source_and_git_files_to_coding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without --session, baton matches the claims to a session, as docs/concepts/handoffs.md describes."""
    text = _help("handoff accept", monkeypatch)
    documents = (
        "documents, datasets and questions go first to your latest chat or Cowork session working in their source"
    )
    files = "files of a git repository to the coding session you run this in, else your latest coding session"

    assert documents in text
    assert files in text
    assert text.index(documents) < text.index(files)
    assert "with no fitting session the claims park" in text


def test_baton_version_prints_the_installed_release_and_exits_0(capsys: pytest.CaptureFixture[str]) -> None:
    """A teammate checking an install runs it first: no command, no login and no server, only the version that the
    installed firefly-baton-cli's metadata holds (here the checkout's, installed from its pyproject.toml)."""
    from baton_cli.main import main

    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]

    code = main(["--version"])

    shown = capsys.readouterr()
    assert (code, shown.out, shown.err) == (0, f"baton {project['version']}\n", "")


def test_help_written_to_a_code_page_without_a_character_replaces_it_instead_of_failing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows writes redirected output in the code page (cp1252 here), which has no ✓; the help still prints."""
    from baton_cli.main import main

    written = io.BytesIO()
    stdout = io.TextIOWrapper(written, encoding="cp1252", newline="\n")
    monkeypatch.setattr("sys.stdout", stdout)

    code = main(["step", "close", "--help"])

    stdout.flush()
    text = written.getvalue().decode("cp1252")
    assert code == 0
    assert "--glyph {?,?,?}" in text


def test_json_written_to_a_code_page_keeps_every_character_as_an_escape() -> None:
    written = io.BytesIO()
    out = io.TextIOWrapper(written, encoding="cp1252", newline="\n")
    context = Context({}, out=out, as_json=True)

    context.emit({"title": "Résumé ✓ 東京"}, "")

    out.flush()
    assert json.loads(written.getvalue().decode("cp1252")) == {"title": "Résumé ✓ 東京"}


@pytest.mark.parametrize("name", ["utf-8", "UTF8", "utf_8"])
def test_json_written_to_a_utf_8_stream_keeps_every_character_as_it_is(name: str) -> None:
    written = io.BytesIO()
    out = io.TextIOWrapper(written, encoding=name, newline="\n")
    context = Context({}, out=out, as_json=True)

    context.emit({"title": "Résumé ✓ 東京"}, "")

    out.flush()
    assert written.getvalue().decode("utf-8") == '{\n  "title": "Résumé ✓ 東京"\n}\n'
