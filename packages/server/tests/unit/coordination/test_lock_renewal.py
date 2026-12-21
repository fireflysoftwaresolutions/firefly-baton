"""A work item lock renews through any work on the item and any action of its holder, whatever kind of work it is
(claims.md P4, D149 as changed, ADR 0044 decision 10); an hour before it runs out its holder is told; ended claims
leave after 30 days as a journaled change (ADR 0036)."""

import datetime as dt
import uuid

import pytest

from baton_protocol.canonical import format_time
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import ClaimState, LockCause, ResourceKind
from baton_server.coordination.domain.events import ItemLockExpiring, ItemLockRenewed
from baton_server.shared.kernel.errors import DomainError
from packages.server.tests.unit.coordination.builders import ORG, PROJECT
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World, principal
from packages.server.tests.unit.shared.clock import START

LOCK_TIME = dt.timedelta(hours=8)


def renewed(world: World) -> list[dict[str, object]]:
    return [
        dict(entry.payload)
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == "claim.renewed"
    ]


async def locked(world: World, branch: str | None = None) -> uuid.UUID:
    item = uuid.uuid4()
    await world.service.lock_item(ANA, item_id=item, project_id=PROJECT, branch=branch)
    return item


def lock_of(world: World, item: uuid.UUID):
    return next(claim for claim in world.store.rows.values() if claim.item_id == item)


async def test_the_holder_renews_their_lock_from_anywhere_without_a_session() -> None:
    world = World()
    item = await locked(world)
    world.clock.advance(hours=3)
    world.facts.subscribe(ItemLockRenewed, world._seen)
    claim = await world.service.renew_item_lock(principal("ana", session=False), item_id=item)
    assert claim.lease_end == START + dt.timedelta(hours=3) + LOCK_TIME
    (renewal,) = renewed(world)
    assert (renewal["via"], renewal["lock_cause"]) == ("lock_work", "action")
    (fact,) = [fact for fact in world.seen if isinstance(fact, ItemLockRenewed)]
    assert (fact.item_id, fact.cause) == (item, "action")


async def test_only_the_holder_renews_a_lock() -> None:
    world = World()
    item = await locked(world)
    with pytest.raises(DomainError) as refused:
        await world.service.renew_item_lock(BEN, item_id=item)
    assert refused.value.slug is ProblemType.FORBIDDEN


async def test_a_lock_that_ran_out_is_never_revived() -> None:
    world = World()
    item = await locked(world)
    world.clock.advance(hours=9)
    with pytest.raises(DomainError) as refused:
        await world.service.renew_item_lock(ANA, item_id=item)
    assert refused.value.slug is ProblemType.CLAIM_NO_LONGER_HELD
    assert not await world.service.renew_lock_by_action(ANA, item_id=item, cause=LockCause.ACTION)


async def test_an_action_of_the_holder_renews_the_lock_once_it_would_gain_more_than_five_minutes() -> None:
    world = World()
    item = await locked(world)
    world.clock.advance(minutes=4)
    assert not await world.service.renew_lock_by_action(ANA, item_id=item, cause=LockCause.ACTION)
    world.clock.advance(minutes=2)
    assert await world.service.renew_lock_by_action(ANA, item_id=item, cause=LockCause.WATCH)
    assert lock_of(world, item).lease_end == START + dt.timedelta(minutes=6) + LOCK_TIME
    assert [payload["lock_cause"] for payload in renewed(world)] == ["watch"]


async def test_someone_elses_action_on_the_item_renews_nothing() -> None:
    world = World()
    item = await locked(world)
    world.clock.advance(hours=1)
    assert not await world.service.renew_lock_by_action(BEN, item_id=item, cause=LockCause.ACTION)
    assert renewed(world) == []


@pytest.mark.parametrize("cause", [LockCause.ACTIVITY, LockCause.STEP])
async def test_a_live_session_working_in_the_item_renews_its_holders_lock(cause: LockCause) -> None:
    world = World()
    world.facts.subscribe(ItemLockRenewed, world._seen)
    item = await locked(world)
    world.clock.advance(hours=1)
    count = await world.service.renew_locks_of_session(ANA, project_id=PROJECT, branch=None, worked={item: cause})
    assert count == 1
    assert [payload["lock_cause"] for payload in renewed(world)] == [cause.value]
    assert [fact.cause for fact in world.seen if isinstance(fact, ItemLockRenewed)] == [cause.value]


async def test_a_claim_of_the_session_on_one_of_the_items_activities_renews_the_lock() -> None:
    world = World()
    item = await locked(world)
    activity = uuid.uuid4()
    await world.service.request(ANA, ClaimSpec(kind=ResourceKind.ACTIVITY, activity_id=activity))
    world.clock.advance(hours=1)
    other = await world.service.renew_locks_of_session(
        ANA, project_id=PROJECT, branch=None, worked={}, activity_items={uuid.uuid4(): item}
    )
    assert other == 0
    count = await world.service.renew_locks_of_session(
        ANA, project_id=PROJECT, branch=None, worked={}, activity_items={activity: item}
    )
    assert count == 1
    assert [payload["lock_cause"] for payload in renewed(world)] == ["claim"]


async def test_the_linked_branch_renews_only_code_locks_and_nothing_else_does() -> None:
    world = World()
    code = await locked(world, branch="feat/x")
    writing = await locked(world)
    world.clock.advance(hours=1)
    assert await world.service.renew_locks_of_session(ANA, project_id=PROJECT, branch="feat/x", worked={}) == 1
    assert lock_of(world, code).lease_end == START + dt.timedelta(hours=1) + LOCK_TIME
    assert lock_of(world, writing).lease_end == START + LOCK_TIME
    assert [payload["lock_cause"] for payload in renewed(world)] == ["branch"]


async def test_another_members_session_renews_nobody_elses_lock() -> None:
    world = World()
    item = await locked(world)
    world.clock.advance(hours=1)
    assert (
        await world.service.renew_locks_of_session(
            BEN, project_id=PROJECT, branch=None, worked={item: LockCause.ACTIVITY}
        )
        == 0
    )


async def test_the_holder_hears_once_an_hour_before_the_lock_runs_out() -> None:
    world = World()
    world.facts.subscribe(ItemLockExpiring, world._seen)
    item = await locked(world)
    tick = dt.timedelta(minutes=1)
    before = START + LOCK_TIME - dt.timedelta(hours=1, minutes=1)
    assert await world.service.warn_expiring_locks(ORG, before, tick) == 0
    assert await world.service.warn_expiring_locks(ORG, before + tick, tick) == 1
    assert await world.service.warn_expiring_locks(ORG, before + 2 * tick, tick) == 0
    (fact,) = [fact for fact in world.seen if isinstance(fact, ItemLockExpiring)]
    assert (fact.item_id, fact.holder_member_id, fact.lease_end) == (
        item,
        ANA.member_id,
        START + LOCK_TIME,
    )


async def test_ended_claims_leave_after_thirty_days_in_journaled_batches() -> None:
    world = World()
    for name in ("brief.md", "notes.md", "sales.md"):
        granted = await world.claim(ANA, name)
        await world.service.release(ANA, granted.claim.id, granted.claim.fencing_token)
    live = await world.claim(ANA, "live.md")
    world.clock.advance(days=31)
    cutoff = START + dt.timedelta(days=1)
    assert await world.service.remove_ended(ORG, cutoff=cutoff, limit=2) == 2
    assert await world.service.remove_ended(ORG, cutoff=cutoff, limit=2) == 1
    assert await world.service.remove_ended(ORG, cutoff=cutoff, limit=2) == 0
    removed = [
        dict(entry.payload)
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == "retention.state_removed"
    ]
    assert removed == [
        {"table": "claims", "rows": 2, "cutoff": format_time(cutoff)},
        {"table": "claims", "rows": 1, "cutoff": format_time(cutoff)},
    ]
    remaining = [claim.id for claim in world.store.rows.values()]
    assert remaining == [live.claim.id]
    assert all(claim.state is ClaimState.GRANTED for claim in world.store.rows.values())
