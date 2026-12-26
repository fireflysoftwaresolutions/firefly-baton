"""Handing work back through ``updateItem``'s deprecated assignee fields follows the one rule ``assignItem`` follows
(R24.5, R54.7): the work changes hands under its holder's lock, so the lock goes and an item in progress returns to
ready, in the same version, with its ``item.transitioned`` entry."""

import pytest

from baton_server.work.application.services import ItemUpdate, TransitionInput
from baton_server.work.domain.items import ItemState
from packages.server.tests.unit.work.test_work_services import BEN, WHY, Harness, principal


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


async def test_handing_an_item_in_progress_back_returns_it_to_ready_and_releases_its_lock(harness: Harness) -> None:
    human_id = await harness.new("Export invoices", by=BEN, assignee_member_id=BEN)
    started = await harness.service.transition_item(principal(BEN), human_id, TransitionInput(event="start"))
    assert started.item.state is ItemState.IN_PROGRESS
    version = started.item.version

    handed = await harness.service.update_item(
        principal(BEN), human_id, ItemUpdate(assignee_member_id=None), based_on=version, reason=WHY
    )

    assert (handed.item.state, handed.item.assignee_member_id, handed.item.version) == (
        ItemState.READY,
        None,
        version + 1,
    )
    assert harness.locks.released == [(handed.item.id, "released")]
    (back,) = [entry for entry in harness.entries("item.transitioned") if entry.payload["from"] == "in_progress"]
    assert (back.payload["event"], back.payload["to"], back.payload["version"]) == ("release", "ready", version + 1)
    (assigned,) = [entry for entry in harness.entries("item.assigned") if entry.payload["via"] == "hand_back"]
    assert assigned.payload["version"] == version + 1
    # Every entry of the change carries the state that state verification folds: ready, with no lock.
    changed = [entry for entry in harness.entries("item.changed") if entry.payload["version"] == version + 1]
    for entry in (*changed, assigned, back):
        after = entry.payload["after"]
        assert (after["state"], after["lock_claim"], after["version"]) == ("ready", None, version + 1)
