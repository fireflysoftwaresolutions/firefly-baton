"""Every end or move of a work item lock raises ``ItemLockChanged`` in the unit that made it, so work journals
``item.lock_changed`` in the same transaction (ADR 0051, D329): expiry, break, release, and the three moves to a new
claim (a handoff accepted, a member removed, a handoff giving the lock back)."""

import datetime as dt
import uuid

from baton_server.coordination.domain.claims import ClaimState
from baton_server.coordination.domain.events import ItemLockChanged, ItemLockExpired
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal, ProjectRole
from packages.server.tests.unit.coordination.builders import ORG, PROJECT
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World
from packages.server.tests.unit.coordination.test_handoff_claims import (
    ANA_MEMBER,
    SYSTEM,
    accept,
    path_spec,
    returned,
)
from packages.server.tests.unit.shared.clock import START


def changes(world: World) -> list[tuple[uuid.UUID, uuid.UUID, str, uuid.UUID | None, uuid.UUID | None]]:
    return [
        (fact.item_id, fact.claim_id, fact.cause, fact.holder_member_id, fact.successor_claim_id)
        for fact in world.seen
        if isinstance(fact, ItemLockChanged)
    ]


async def a_lock(world: World, who: Principal = BEN) -> tuple[uuid.UUID, uuid.UUID]:
    item = uuid.uuid4()
    lock = await world.service.lock_item(who, item_id=item, project_id=PROJECT, branch=None)
    return item, lock.claim.id


async def test_an_expired_item_lock_is_changed_and_still_expired() -> None:
    world = World()
    item, claim = await a_lock(world, ANA)
    world.clock.advance(hours=8)

    await world.service.sweep_scope(ORG, f"item:{item}", SYSTEM)

    assert changes(world) == [(item, claim, "expired", ANA.member_id, None)]
    assert [fact.claim_id for fact in world.seen if isinstance(fact, ItemLockExpired)] == [claim]  # the ready move


async def test_a_broken_item_lock_is_changed() -> None:
    world = World()
    item, claim = await a_lock(world)
    world.store.roles[ANA.member_id] = ProjectRole.MAINTAINER  # type: ignore[index]

    await world.service.break_claim(ANA, claim, reason="the item moved to another team", confirm_active=True)

    assert changes(world) == [(item, claim, "broken", BEN.member_id, None)]


async def test_a_released_item_lock_is_changed() -> None:
    world = World()
    item, claim = await a_lock(world)

    await world.service.release_item_lock(BEN, item_id=item, reason="item_closed")

    assert changes(world) == [(item, claim, "released", BEN.member_id, None)]


async def test_a_lock_a_maintainer_releases_names_the_maintainer_as_who_ended_it() -> None:
    """AC-296 (R54.7): Ana, a maintainer, releases Ben's lock as delegating his item does; the change names Ana as
    who ended it, so Ben's sessions hear that another member released his lock."""
    world = World()
    item, claim = await a_lock(world)
    world.store.roles[ANA.member_id] = ProjectRole.MAINTAINER  # type: ignore[index]

    await world.service.release_item_lock(ANA, item_id=item, reason="released")

    (change,) = [fact for fact in world.seen if isinstance(fact, ItemLockChanged)]
    assert change.attribution is not None
    assert (change.claim_id, change.cause, change.holder_member_id, change.attribution.member_id) == (
        claim,
        "released",
        BEN.member_id,
        ANA.member_id,
    )


async def test_an_accepted_handoff_moves_the_item_lock_to_its_successor() -> None:
    world = World()
    item, claim = await a_lock(world)
    handoff = uuid.uuid4()
    await world.service.carry(BEN, [claim], handoff, START + dt.timedelta(hours=16))

    await accept(world, handoff, [claim])

    successor = world.store.rows[claim].successor_claim_id
    assert successor is not None
    assert changes(world) == [(item, claim, "transferred", BEN.member_id, successor)]
    assert world.store.rows[successor].holder.member_id == ANA_MEMBER


async def test_a_handoff_giving_the_item_lock_back_moves_it_to_its_successor() -> None:
    world = World()
    item, claim = await a_lock(world)
    handoff = uuid.uuid4()
    await world.service.carry(BEN, [claim], handoff, START + dt.timedelta(hours=16))

    (back,) = await returned(world, handoff, [claim])

    assert changes(world) == [(item, claim, "transferred", BEN.member_id, back.id)]
    assert world.store.rows[claim].state is ClaimState.TRANSFERRED


async def test_a_removed_members_item_lock_moves_to_the_receiver_of_their_work() -> None:
    world = World()
    item, claim = await a_lock(world)
    assert BEN.member_id is not None

    await world.service.hand_over_member(
        ORG,
        BEN.member_id,
        ANA_MEMBER,
        uuid.uuid4(),
        project_ids=(PROJECT,),
        expires_at=START + dt.timedelta(hours=16),
        attribution=SYSTEM,
    )

    successor = world.store.rows[claim].successor_claim_id
    assert successor is not None
    assert changes(world) == [(item, claim, "transferred", BEN.member_id, successor)]
    assert (world.store.rows[successor].holder.member_id, world.store.rows[successor].item_id) == (ANA_MEMBER, item)


async def test_the_end_of_a_claim_that_is_no_item_lock_changes_no_item() -> None:
    world = World()
    held = await world.service.request(BEN, path_spec("src/a.py"))

    await world.service.release(BEN, held.claim.id, held.claim.fencing_token or 0)

    assert changes(world) == []


async def test_each_lock_change_carries_who_ended_the_lock() -> None:
    world = World()
    expiring_item, _ = await a_lock(world, ANA)
    _, broken = await a_lock(world)
    world.store.roles[ANA.member_id] = ProjectRole.MAINTAINER  # type: ignore[index]

    await world.service.break_claim(ANA, broken, reason="the item moved to another team", confirm_active=True)
    world.clock.advance(hours=8)
    await world.service.sweep_scope(ORG, f"item:{expiring_item}", SYSTEM)

    who = {
        fact.cause: (fact.attribution.trust, fact.attribution.member_id) if fact.attribution else None
        for fact in world.seen
        if isinstance(fact, ItemLockChanged)
    }
    assert who == {"broken": (ANA.trust, ANA.member_id), "expired": (TrustLevel.SYSTEM, None)}
