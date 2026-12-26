"""A work item lock another member releases tells its holder's live sessions, at their next answer, which item it
was: delegating the item, or closing it, ends the holder's lock (R54.7, R24.4)."""

from __future__ import annotations

import dataclasses
import uuid

from baton_protocol.ids import encode
from baton_server.coordination.domain.events import ItemLockChanged
from baton_server.execution.application.notices import LockReleaseNotices
from packages.server.tests.unit.execution.fakes import Notices, Sessions
from packages.server.tests.unit.execution.world import ANA, BEN, ORG, PROJECT, World, device_principal

CLAIM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000c1a1d")


def released(item: uuid.UUID, *, by: uuid.UUID) -> ItemLockChanged:
    """Ana's lock on ``item`` released, as the claims service raises it, by the member ``by``."""
    attribution = dataclasses.replace(device_principal(by).attribution(), member_id=by)
    return ItemLockChanged(ORG, item, CLAIM, "released", ANA, project_id=PROJECT.project_id, attribution=attribution)


async def test_another_members_release_of_her_lock_tells_her_live_session_once_and_her_own_release_tells_nobody() -> (
    None
):
    """AC-296 (R54.7): Ben delegates DOC-3, which releases Ana's lock, and Ana's live session hears it once at its
    next answer, naming the item; Ana releasing her own lock tells none of her sessions."""
    world = World()
    session = (await world.start()).session
    item = world.items.add("DOC-3", PROJECT.project_id)
    listener = LockReleaseNotices(Sessions(world.state), Notices(world.state), world.items, world.clock)

    await listener.on_item_lock_changed(released(item, by=BEN))
    await listener.on_item_lock_changed(released(item, by=ANA))

    assert [(n.kind, n.summary, n.ref) for n in await world.sessions.take_notices(ORG, session.id)] == [
        (
            "claim_lost",
            "baton: another member released your lock on DOC-3; check who works on it now before you go on",
            encode("clm", CLAIM),
        )
    ]
    assert await world.sessions.take_notices(ORG, session.id) == []
