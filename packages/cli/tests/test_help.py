"""The CLI keeps up with its contract and its audience: every command contracts/hooks.md names exists, and help leads
with non-code work (AGENTS.md, "General purpose, never code first")."""

from __future__ import annotations

import argparse
import io
import json
import re
from collections.abc import Iterator
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from baton_cli.cli import _parser, run
from baton_cli.context import Context

HOOKS = Path(__file__).resolve().parents[3] / "contracts" / "hooks.md"
# baton watch ships as the extra firefly-baton-cli[watch] (ADR 0039), built after these commands.
SEPARATE_EXTRA = ("watch",)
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

    leading_with_code = {name: lines[0] for name, lines in examples.items() if CODE_WORDS.search(lines[0])}

    assert len(examples) >= 20
    assert leading_with_code == {}


def test_the_top_level_help_names_research_documents_and_data_before_code() -> None:
    text = _parser().format_help()

    assert text.index("research") < text.index("code")
    assert "baton plan work" in text.split("examples:")[1].splitlines()[1]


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
