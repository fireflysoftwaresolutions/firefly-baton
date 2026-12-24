"""devkit's item states map to baton's (R32.4): todo, doing, blocked, done and cancelled become ready, in progress,
blocked, done and canceled."""

from __future__ import annotations

from pathlib import Path

import pytest

from baton_import.importer import plan_import

ITEM = "items/globex/billing/T-iabc00aaaaaa.md"


@pytest.mark.parametrize(
    ("devkit", "baton"),
    [("todo", "ready"), ("doing", "in_progress"), ("blocked", "blocked"), ("done", "done"), ("cancelled", "canceled")],
)
def test_a_devkit_item_state_imports_as_batons(handoff: Path, devkit: str, baton: str) -> None:
    """AC-502: devkit states map to baton's."""
    item = handoff / ITEM
    item.write_text(item.read_text(encoding="utf-8").replace("status: doing", f"status: {devkit}"), encoding="utf-8")
    states = {r.payload["human_id"]: r.payload["state"] for r in plan_import(handoff).records if r.kind == "item"}
    assert states["T-iabc00aaaaaa"] == baton
