"""tools/check_runbooks.py: every entry of the failure catalog has a complete runbook (R52.10). The first test is the
gate itself, on the repository's own catalog and runbooks; the others show each problem it reports."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tools.check_runbooks import CATALOG, RUNBOOKS, catalog_entries, check, main

OVERVIEW = """# Overview

## Failure catalog

Each failure has a runbook.

| Failure | Detection | First response |
| --- | --- | --- |
| The `LISTEN` connection is lost | readiness | Reconnect |
| A replica crashes | readiness | Drain it |

## Security-relevant decisions

| Entry point | Threat |
| --- | --- |
| REST | Spoofing |
"""


def runbook(title: str, *, skip: str | None = None, empty: str | None = None, order: tuple[str, ...] = ()) -> str:
    sections = order or ("Detection", "Impact", "Steps", "Verification")
    body = "".join(
        f"## {section}\n\n{'' if section == empty else 'Some text.'}\n\n" for section in sections if section != skip
    )
    return f"# {title}\n\nWhat this runbook is for.\n\n{body}## See also\n\nOther pages.\n"


INDEX = "| Failure | Runbook |\n| --- | --- |\n| a | [listen](listen.md) |\n| b | [replica](replica.md) |\n"


def complete() -> dict[str, str]:
    return {"listen.md": runbook("The LISTEN connection is lost"), "replica.md": runbook("A replica crashes")}


def test_every_catalog_entry_of_the_repository_has_a_complete_runbook() -> None:
    entries = catalog_entries(CATALOG.read_text(encoding="utf-8"))
    pages = {page.name: page.read_text(encoding="utf-8") for page in RUNBOOKS.glob("*.md") if page.name != "README.md"}
    assert len(entries) >= 19
    assert check(entries, pages, (RUNBOOKS / "README.md").read_text(encoding="utf-8")) == []


def test_the_catalog_is_the_first_column_of_its_table_only() -> None:
    assert catalog_entries(OVERVIEW) == ["The `LISTEN` connection is lost", "A replica crashes"]
    assert catalog_entries("# Overview\n\n## Other\n\n| a |\n| --- |\n| b |\n") == []


def test_complete_runbooks_pass_with_names_compared_without_backticks_or_case() -> None:
    assert check(catalog_entries(OVERVIEW), complete(), INDEX) == []


def test_a_catalog_entry_without_a_runbook_fails() -> None:
    pages = complete()
    del pages["replica.md"]
    assert check(catalog_entries(OVERVIEW), pages, INDEX) == ["no runbook for the catalog entry 'A replica crashes'"]


def test_a_runbook_without_a_section_fails() -> None:
    pages = {**complete(), "replica.md": runbook("A replica crashes", skip="Verification")}
    assert check(catalog_entries(OVERVIEW), pages, INDEX) == ["replica.md: no ## Verification section"]


def test_an_empty_section_fails() -> None:
    pages = {**complete(), "replica.md": runbook("A replica crashes", empty="Steps")}
    assert check(catalog_entries(OVERVIEW), pages, INDEX) == ["replica.md: the ## Steps section is empty"]


def test_sections_out_of_order_fail() -> None:
    order = ("Detection", "Steps", "Impact", "Verification")
    pages = {**complete(), "replica.md": runbook("A replica crashes", order=order)}
    assert check(catalog_entries(OVERVIEW), pages, INDEX) == [
        "replica.md: the sections are not in the order Detection, Impact, Steps, Verification"
    ]


def test_a_runbook_for_no_catalog_entry_fails() -> None:
    pages = {**complete(), "gone.md": runbook("The sweeper stopped")}
    index = INDEX + "| c | [gone](gone.md) |\n"
    assert check(catalog_entries(OVERVIEW), pages, index) == [
        "gone.md: its title 'The sweeper stopped' is not a catalog entry"
    ]


def test_two_runbooks_for_one_entry_fail() -> None:
    pages = {**complete(), "replica-2.md": runbook("A replica crashes")}
    index = INDEX + "| c | [again](replica-2.md) |\n"
    assert check(catalog_entries(OVERVIEW), pages, index) == [
        "replica.md: 'A replica crashes' has a runbook already, replica-2.md"
    ]


def test_an_index_that_leaves_a_runbook_out_fails() -> None:
    assert check(catalog_entries(OVERVIEW), complete(), "| a | [listen](listen.md) |\n") == [
        "README.md does not link replica.md"
    ]


def with_steps(*blocks: str, language: str = "bash") -> dict[str, str]:
    """The complete runbooks, the replica's steps holding ``blocks`` as command blocks of a list, as restore.md
    has them."""
    steps = "".join(
        f"{number}. A step.\n\n   ```{language}\n{textwrap.indent(block, '   ')}\n   ```\n\n"
        for number, block in enumerate(blocks, 1)
    )
    page = runbook("A replica crashes").replace("## Steps\n\nSome text.\n", f"## Steps\n\n{steps}")
    return {**complete(), "replica.md": page}


def fence_line(pages: dict[str, str], nth: int) -> int:
    """The line of the replica runbook's ``nth`` command block's opening fence, counted from 1."""
    lines = pages["replica.md"].splitlines()
    return [number for number, line in enumerate(lines, 1) if line.strip().startswith("```") and line.strip() != "```"][
        nth - 1
    ]


READ = 'since=$(psql "host=db.example.internal dbname=baton" -At -c "SELECT max(recorded_at) FROM journal_entries")'
KEEP = "(umask 077; set -o noclobber; printf 'since=%s\\n' \"$since\" > restore-record.txt)"
UNMASKED = "(set -o noclobber; printf 'since=%s\\n' \"$since\" > restore-record.txt)"
RECALL = "since=$(sed -n 's/^since=//p' restore-record.txt)"


def test_a_command_block_that_uses_a_variable_an_earlier_block_set_fails() -> None:
    pages = with_steps(f'{READ}\npsql -v since="$since" -f revocations.sql', 'psql -v since="$since" -f erasures.sql')

    assert check(catalog_entries(OVERVIEW), pages, INDEX) == [
        f"replica.md: the command block at line {fence_line(pages, 2)} uses $since without setting it first: "
        "each block must work in a new shell"
    ]


def test_a_variable_used_before_its_block_sets_it_fails() -> None:
    pages = with_steps(f'psql -v since="${{since}}" -f revocations.sql\n{READ}')

    assert check(catalog_entries(OVERVIEW), pages, INDEX) == [
        f"replica.md: the command block at line {fence_line(pages, 1)} uses $since without setting it first: "
        "each block must work in a new shell"
    ]


def test_quotes_quoted_heredocs_comments_and_escapes_use_no_variable_but_an_unquoted_heredoc_does() -> None:
    block = "\n".join(
        (
            "grep -F '\"legal_hold\" : $kept' revocations.jsonl  # a comment names $noted",
            'echo "\\$escaped"',
            "psql -At <<'SQL'",
            "SELECT :'since', $quoted",
            "SQL",
            "cat <<EOF",
            "it's $expanded",
            "EOF",
        )
    )
    pages = with_steps(block)

    assert check(catalog_entries(OVERVIEW), pages, INDEX) == [
        f"replica.md: the command block at line {fence_line(pages, 1)} uses $expanded without setting it first: "
        "each block must work in a new shell"
    ]


def test_only_shell_blocks_are_read() -> None:
    assert check(catalog_entries(OVERVIEW), with_steps("SELECT $1, $since", language="sql"), INDEX) == []


def test_a_value_kept_in_a_record_and_read_from_it_in_every_other_block_passes() -> None:
    first = (
        f'{READ} &&\n  {KEEP}\n{RECALL}\nexport LIST=out.jsonl\n(umask 077; psql -v since="$since" -f r.sql > "$LIST")'
    )
    later = f'{RECALL}\nfor list in erasures data-requests; do\n  psql -v since="$since" -f "$list.sql"\ndone'

    assert check(catalog_entries(OVERVIEW), with_steps(first, later), INDEX) == []


def test_a_value_read_anew_in_several_blocks_with_no_record_fails() -> None:
    pages = with_steps(f'{READ}\npsql -v since="$since" -f revocations.sql', f'{READ}\npsql -v since="$since" -f e.sql')

    assert check(catalog_entries(OVERVIEW), pages, INDEX) == [
        f"replica.md: the command blocks at lines {fence_line(pages, 1)}, {fence_line(pages, 2)} each read $since "
        "anew: read it in one, write it to a file there, and read that file in the others, so every step keeps the "
        "first value"
    ]


def test_a_value_read_anew_beside_its_record_fails() -> None:
    pages = with_steps(f"{READ} &&\n  {KEEP}\n{RECALL}", f'{READ}\npsql -v since="$since" -f erasures.sql')

    assert check(catalog_entries(OVERVIEW), pages, INDEX) == [
        f"replica.md: the command block at line {fence_line(pages, 2)} reads $since anew: read it from "
        f"restore-record.txt, which the block at line {fence_line(pages, 1)} writes"
    ]


def test_a_file_a_block_writes_outside_umask_077_fails_and_inside_it_passes() -> None:
    unmasked = with_steps(f"{READ} &&\n  {UNMASKED}\n{RECALL}")

    assert check(catalog_entries(OVERVIEW), unmasked, INDEX) == [
        f"replica.md: the command block at line {fence_line(unmasked, 1)} writes restore-record.txt outside umask "
        "077: write it in (umask 077; …), so only you can read it"
    ]
    assert check(catalog_entries(OVERVIEW), with_steps(f"{READ} &&\n  {KEEP}\n{RECALL}"), INDEX) == []


def test_a_umask_holds_only_inside_its_group() -> None:
    listed = "(umask 077; psql -f revocations.sql > revocations.jsonl)"
    pages = with_steps(f"{listed}\npsql -f erasures.sql > erasures.jsonl")

    assert check(catalog_entries(OVERVIEW), pages, INDEX) == [
        f"replica.md: the command block at line {fence_line(pages, 1)} writes erasures.jsonl outside umask 077: "
        "write it in (umask 077; …), so only you can read it"
    ]


@pytest.mark.parametrize("mask", ["022", "0770"], ids=["the usual default", "one that keeps other users' access"])
def test_a_group_whose_umask_lets_others_read_what_it_writes_fails(mask: str) -> None:
    pages = with_steps(f"(umask {mask}; psql -f revocations.sql > revocations.jsonl)")

    assert check(catalog_entries(OVERVIEW), pages, INDEX) == [
        f"replica.md: the command block at line {fence_line(pages, 1)} writes revocations.jsonl outside umask 077: "
        "write it in (umask 077; …), so only you can read it"
    ]


def test_descriptors_dev_null_quoted_text_and_placeholders_write_no_file() -> None:
    block = "\n".join(
        (
            'psql -At -c "SELECT 1 WHERE 2 > 1" > /dev/null 2>&1',
            "grep -F '\"legal_hold\" > held' revocations.jsonl >&2",
            "baton journal export --project <key> --output <key>.jsonl",
            "baton-server admins add <the org_… id of that line> <the person's id> --ticket <INC-4711>",
        )
    )

    assert check(catalog_entries(OVERVIEW), with_steps(block), INDEX) == []


def test_main_exits_one_when_a_runbook_is_missing_and_zero_when_all_are_there(tmp_path: Path) -> None:
    catalog = tmp_path / "overview.md"
    catalog.write_text(OVERVIEW, encoding="utf-8")
    folder = tmp_path / "runbooks"
    folder.mkdir()
    (folder / "README.md").write_text(INDEX, encoding="utf-8")
    (folder / "listen.md").write_text(runbook("The LISTEN connection is lost"), encoding="utf-8")
    arguments = ["--catalog", str(catalog), "--runbooks", str(folder)]
    assert main(arguments) == 1
    (folder / "replica.md").write_text(runbook("A replica crashes"), encoding="utf-8")
    assert main(arguments) == 0
