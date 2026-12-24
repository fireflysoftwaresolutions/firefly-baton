"""A work item lock renews through any work on the item and any action of its holder, whatever kind of work it is
(claims.md P4, D149 as changed, ADR 0044 decision 10); an hour before it runs out its holder is told; ended claims
leave after 30 days as a journaled change (ADR 0036)."""

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import pytest
from pyfly.data.transaction.context import current_unit_of_work

from baton_protocol.canonical import format_time
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import ClaimState, LockCause, ResourceKind
from baton_server.coordination.domain.events import ItemLockExpired, ItemLockExpiring, ItemLockRenewed
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import DomainError
from packages.server.tests.unit.coordination.builders import ORG, PROJECT
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World, principal
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager, memory_transactions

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


async def renew(
    world: World,
    who: Any = ANA,
    *,
    branch: str | None = None,
    worked: Mapping[uuid.UUID, LockCause] | None = None,
    activity_items: Mapping[uuid.UUID, uuid.UUID] | None = None,
    units: MemoryTransactionManager | None = None,
) -> int:
    """A live session's heartbeat after it committed: coordination renews its locks outside the caller's unit."""
    api = CoordinationApi(world.service, world.store, world.clock)
    with memory_transactions() as opened:
        try:
            return await api.renew_locks_of_session(
                who, project_id=PROJECT, branch=branch, worked=worked or {}, activity_items=activity_items
            )
        finally:
            if units is not None:
                units.log.extend(opened.log)


def scope_locks_by_unit(world: World) -> list[tuple[int, list[str]]]:
    """From now on, each scope lock the store takes, with the unit it is taken in (none outside a unit)."""
    taken: list[tuple[int, list[str]]] = []
    opening = world.store.open

    async def open_in_unit(org_id: uuid.UUID, scopes: Sequence[str]) -> Any:
        unit = current_unit_of_work()
        assert unit is not None, "a scope lock outside a unit"
        assert not unit.completed, "a scope lock after its unit ended"
        taken.append((unit.id, list(scopes)))
        return await opening(org_id, scopes)

    world.store.open = open_in_unit
    return taken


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
    assert (fact.item_id, fact.cause, fact.holder_member_id) == (item, "action", ANA.member_id)  # whose warning closes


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
    count = await renew(world, worked={item: cause})
    assert count == 1
    assert [payload["lock_cause"] for payload in renewed(world)] == [cause.value]
    facts = [(fact.cause, fact.holder_member_id) for fact in world.seen if isinstance(fact, ItemLockRenewed)]
    assert facts == [(cause.value, ANA.member_id)]


async def test_a_claim_of_the_session_on_one_of_the_items_activities_renews_the_lock() -> None:
    world = World()
    item = await locked(world)
    activity = uuid.uuid4()
    await world.service.request(ANA, ClaimSpec(kind=ResourceKind.ACTIVITY, activity_id=activity))
    world.clock.advance(hours=1)
    other = await renew(world, activity_items={uuid.uuid4(): item})
    assert other == 0
    count = await renew(world, activity_items={activity: item})
    assert count == 1
    assert [payload["lock_cause"] for payload in renewed(world)] == ["claim"]


async def test_the_linked_branch_renews_only_code_locks_and_nothing_else_does() -> None:
    """AC-93 (in part: expiry, ready state and changelog): The lock lives while someone works on its branch."""
    world = World()
    code = await locked(world, branch="feat/x")
    writing = await locked(world)
    world.clock.advance(hours=1)
    assert await renew(world, branch="main") == 0
    assert await renew(world, branch="feat/x") == 1
    assert lock_of(world, code).lease_end == START + dt.timedelta(hours=1) + LOCK_TIME
    assert lock_of(world, writing).lease_end == START + LOCK_TIME
    assert [payload["lock_cause"] for payload in renewed(world)] == ["branch"]


async def test_a_branch_lock_whose_only_session_left_the_branch_expires_eight_hours_after_its_last_renewal() -> None:
    """AC-93: The lock lives while someone works on its branch (with the work test of the item's return to ready)."""
    world = World()
    taken_at = START  # 09:00 in the criterion
    item = await locked(world, branch="fix/refund-rounding")
    world.clock.advance(hours=1)  # 10:00: the session still works on the branch, then switches to main
    assert await renew(world, branch="fix/refund-rounding") == 1
    for _ in range(7):  # its heartbeats on main, every hour until 17:00
        assert await renew(world, branch="main") == 0
        world.clock.advance(hours=1)
    world.clock.advance(minutes=59, seconds=59)  # 17:59:59
    assert await world.service.sweep_scope(ORG, f"item:{item}", Attribution.system(ORG)) == 0
    world.clock.advance(seconds=6)  # 18:00:05
    await world.service.sweep_scope(ORG, f"item:{item}", Attribution.system(ORG))

    lock = lock_of(world, item)
    assert [payload["lock_cause"] for payload in renewed(world)] == ["branch"]
    assert (lock.state, lock.lease_end, lock.ended_at) == (
        ClaimState.EXPIRED,
        taken_at + dt.timedelta(hours=1) + LOCK_TIME,  # 18:00: never renewed after 10:00
        taken_at + dt.timedelta(hours=9, seconds=5),  # expired by the sweep at 18:00:05
    )
    expired = [(f.item_id, f.holder_member_id) for f in world.seen if isinstance(f, ItemLockExpired)]
    assert expired == [(item, ANA.member_id)]


async def test_another_members_session_renews_nobody_elses_lock() -> None:
    world = World()
    item = await locked(world)
    world.clock.advance(hours=1)
    assert await renew(world, BEN, worked={item: LockCause.ACTIVITY}) == 0


async def test_the_locks_are_chosen_in_one_read_unit_and_each_renewed_in_a_unit_and_scope_lock_of_its_own() -> None:
    world = World()
    first, second = await locked(world), await locked(world)
    world.clock.advance(hours=1)
    taken = scope_locks_by_unit(world)
    units = MemoryTransactionManager()
    count = await renew(world, worked={first: LockCause.ACTIVITY, second: LockCause.STEP}, units=units)
    assert count == 2
    begun = [(unit, read_only) for kind, unit, read_only in (e for e in units.log if e[0] == "begin")]
    assert [read_only for _, read_only in begun] == [True, False, False]
    assert units.outcomes() == ["commit", "commit", "commit"]
    assert [unit for unit, _ in taken] == [begun[1][0], begun[2][0]]  # one scope lock in each renewal's unit
    assert sorted(scopes for _, scopes in taken) == sorted([[f"item:{first}"], [f"item:{second}"]])
    assert {lock_of(world, item).lease_end for item in (first, second)} == {START + dt.timedelta(hours=1) + LOCK_TIME}


async def test_a_lock_whose_renewal_fails_leaves_the_next_lock_renewed_and_its_failure_is_raised_after() -> None:
    world = World()
    items = [await locked(world), await locked(world)]
    world.clock.advance(hours=1)
    opening = world.store.open
    broken: list[uuid.UUID] = []

    async def broken_for_the_first(org_id: uuid.UUID, scopes: Sequence[str]) -> Any:
        if not broken:
            broken.append(uuid.UUID(scopes[0].removeprefix("item:")))
            raise RuntimeError("the scope lock of one item broke")
        return await opening(org_id, scopes)

    world.store.open = broken_for_the_first
    units = MemoryTransactionManager()
    with pytest.raises(RuntimeError, match="one item broke"):
        await renew(world, worked=dict.fromkeys(items, LockCause.ACTIVITY), units=units)
    (failing,) = broken
    (renewing,) = [item for item in items if item != failing]
    assert units.outcomes() == ["commit", "rollback", "commit"]
    assert lock_of(world, failing).lease_end == START + LOCK_TIME
    assert lock_of(world, renewing).lease_end == START + dt.timedelta(hours=1) + LOCK_TIME


async def test_the_holder_hears_once_an_hour_before_the_lock_runs_out() -> None:
    """AC-344 (in part: console actions renew, the renewal): The holder hears an hour before the lock ends."""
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


async def test_a_lock_read_as_of_a_moment_counts_the_seconds_it_had_left_from_then() -> None:
    """Ana took the lock at the start for the eight hours of the lock time; read seven hours on, it has one hour left,
    and read as of a moment two hours after the start, it had six then, whatever the clock says now."""
    world = World()
    item = await locked(world)
    world.clock.advance(hours=7)
    api = CoordinationApi(world.service, world.store, world.clock)

    then = await api.item_locks(ORG, [item], moment=AsOf(3, START + dt.timedelta(hours=2), 9))
    now = await api.item_locks(ORG, [item])

    assert then[item].seconds_remaining == 6 * 3600
    assert now[item].seconds_remaining == 3600
