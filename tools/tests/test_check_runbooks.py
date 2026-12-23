"""tools/check_runbooks.py: every entry of the failure catalog has a complete runbook (R52.10). The first test is the
gate itself, on the repository's own catalog and runbooks; the others show each problem it reports."""

from __future__ import annotations

from pathlib import Path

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
