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


def test_devkit_items_keep_their_ids_and_the_built_in_types_their_prefixes_name(handoff: Path) -> None:
    """AC-243 (R41.7), the reading half: a task, a feature, a bug and a spike of devkit are read with their ids as the
    built-in types task, feature, bug and spike; the server half is in packages/server/tests/web/test_work.py."""
    spike = handoff / "items/globex/billing/S-iabc00dddddd.md"
    spike.write_text(spike.read_text(encoding="utf-8").replace("status: paused", "status: todo"), encoding="utf-8")
    for path in handoff.glob("items/**/*.md"):  # the type then comes from the id's prefix alone
        path.write_text(
            "\n".join(line for line in path.read_text(encoding="utf-8").split("\n") if not line.startswith("type: ")),
            encoding="utf-8",
        )

    types = {r.payload["human_id"]: r.payload["type"] for r in plan_import(handoff).records if r.kind == "item"}

    assert {
        human_id: types.get(human_id)
        for human_id in ("T-iabc00aaaaaa", "F-iabc00cccccc", "B-iabc00bbbbbb", "S-iabc00dddddd")
    } == {
        "T-iabc00aaaaaa": "task",
        "F-iabc00cccccc": "feature",
        "B-iabc00bbbbbb": "bug",
        "S-iabc00dddddd": "spike",
    }
