"""The journal is append-only (R9.2): the contract publishes no operation that changes or removes an entry; reading,
exporting and verifying it are all it offers. The database's own refusal of UPDATE and DELETE is proved on
PostgreSQL in ``integration/test_journal_guards.py``."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

CONTRACT = Path(__file__).resolve().parents[5] / "contracts" / "openapi.yaml"
WRITES = ("put", "patch", "delete")
CHANGES = re.compile(r"^(update|edit|change|delete|remove|rewrite|amend|truncate)\w*(journal|entr)", re.IGNORECASE)


def journal_operations() -> list[tuple[str, str, str]]:
    document: dict[str, Any] = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    return [
        (method, path, str(operation.get("operationId", "")))
        for path, item in document["paths"].items()
        if path.startswith("/v1/journal")
        for method, operation in item.items()
        if isinstance(operation, dict)
    ]


def test_the_contract_has_no_operation_that_changes_or_removes_a_journal_entry() -> None:
    """AC-478 (in part: verification passes after the refused statements): The journal is append-only."""
    operations = journal_operations()
    assert any(name == "listJournalEntries" for _, _, name in operations), "the journal's own paths were read"
    assert [(method, path) for method, path, _ in operations if method in WRITES] == []
    assert [name for _, _, name in operations if CHANGES.match(name)] == []
