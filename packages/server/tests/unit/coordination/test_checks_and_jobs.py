"""Checks of resources and of a pull request's own branch (claims.md P2, D46), a request that names its member's
session, the claim sweeper job (P7) and the ten-minute warnings (R4.6, R38.24)."""

import datetime as dt
import uuid

import pytest

from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.application.jobs import WARNING_TICK, ClaimSweeper
from baton_server.coordination.domain.claims import ClaimState, ResourceKind
from baton_server.coordination.domain.events import HolderNotice
from baton_server.coordination.domain.scope import PathAnswer
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.persistence.synchronization import open_unit
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World, principal
from packages.server.tests.unit.shared.clock import START, FixedClock
from packages.server.tests.unit.shared.transactions import memory_transactions

CHECKER = principal("pr-check", member="bot", session=False)
BEN_CLI = principal("ben-cli", member="ben", session=False)


def deliverable(name: str) -> ClaimSpec:
    return ClaimSpec(kind=ResourceKind.NAMED, named_kind="deliverable", named_name=name, project_id=PROJECT)


async def test_a_resource_check_answers_conflict_for_another_holders_claim_and_held_for_ones_own() -> None:
    world = World()
    await world.service.request(BEN, deliverable("q4-report"))
    result = await world.service.check(
        ANA, source_id=None, branch=None, paths=(), resources=[deliverable("q4-report"), deliverable("deck")]
    )
    assert [answer.answer for answer in result.paths] == [PathAnswer.CONFLICT, PathAnswer.OK]
    mine = await world.service.check(BEN, source_id=None, branch=None, paths=(), resources=[deliverable("q4-report")])
    assert [answer.answer for answer in mine.paths] == [PathAnswer.HELD]


async def test_the_pull_request_check_counts_claims_of_sessions_on_its_branch_as_its_own() -> None:
    world = World()
    await world.claim(BEN, "src/**")
    world.store.add_session(BEN, "claude_code")
    world.store.branches["feat/refund"] = {BEN.session_id or uuid.uuid4()}
    paths = ["src/a.py"]
    other_branch = await world.service.check(CHECKER, source_id=SOURCE, branch="main", paths=paths, own_branch="main")
    own = await world.service.check(CHECKER, source_id=SOURCE, branch="main", paths=paths, own_branch="feat/refund")
    assert [answer.answer for answer in other_branch.paths] == [PathAnswer.CONFLICT]
    assert [answer.answer for answer in own.paths] == [PathAnswer.HELD]


async def test_a_request_may_name_its_members_session_but_no_other() -> None:
    world = World()
    world.store.add_session(BEN, "claude_code")
    spec = ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("docs/**",), session_id=BEN.session_id)
    granted = await world.service.request(BEN_CLI, spec)
    assert granted.claim.holder.session_id == BEN.session_id
    world.store.add_session(ANA, "claude_code")
    foreign = ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("lib/**",), session_id=ANA.session_id)
    with pytest.raises(NotFound):
        await world.service.request(BEN_CLI, foreign)


class UnitClock:
    """The database clock as the jobs meet it: reading it needs an open unit of work, like ``now()`` in SQL."""

    def __init__(self, clock: FixedClock) -> None:
        self._clock = clock

    async def now(self) -> dt.datetime:
        open_unit()
        return await self._clock.now()

    async def decision_time(self) -> dt.datetime:
        open_unit()
        return await self._clock.decision_time()


async def test_the_sweeper_job_expires_what_is_due_and_grants_the_first_waiter() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    waiter = await world.claim(ANA, "src/a.py", wait=True)
    world.store.lease_ends[BEN.session_id] = START + dt.timedelta(minutes=1)  # type: ignore[index]
    world.store.lease_ends[ANA.session_id] = START + dt.timedelta(hours=1)  # type: ignore[index]
    world.clock.advance(minutes=2)
    with memory_transactions():
        written = await ClaimSweeper(world.service, world.clock).sweep()
    assert world.store.rows[held.claim.id].state is ClaimState.EXPIRED
    assert world.store.rows[held.claim.id].ended_reason == "lease"
    assert world.store.rows[waiter.claim.id].state is ClaimState.GRANTED
    assert written == 2


async def test_a_claim_is_warned_once_ten_minutes_before_its_maximum_hold() -> None:
    """AC-18 (in part: no hook answer text): The maximum hold ends a claim even with heartbeats."""
    world = World()
    held = await world.claim(BEN, "src/**")
    world.store.lease_ends[BEN.session_id] = START + dt.timedelta(hours=9)  # type: ignore[index]
    hold = world.store.rows[held.claim.id].hold_until or START
    world.clock.current = hold - dt.timedelta(minutes=10, seconds=30)
    assert await world.service.warn_ending(ORG, world.clock.current, WARNING_TICK) == 1
    world.clock.advance(minutes=1)
    assert await world.service.warn_ending(ORG, world.clock.current, WARNING_TICK) == 0
    warned = [fact for fact in world.seen if isinstance(fact, HolderNotice) and fact.kind == "max_hold_warning"]
    assert [(fact.claim_id, fact.ends_at) for fact in warned] == [(held.claim.id, hold)]


async def test_a_claim_renewed_every_thirty_seconds_ends_at_its_maximum_hold_and_is_granted_again_at_once() -> None:
    """AC-18 (in part: the hook answer's "claim ends at … (maximum hold)" warning): a claim whose session renews its
    lease every 30 seconds is still held 10 minutes before its 8-hour maximum hold, expired 5 seconds after it, and a
    new claim on it with nobody waiting is granted at once with a new token."""
    world = World()
    held = await world.claim(BEN, "src/**")
    assert BEN.session_id is not None
    hold = START + dt.timedelta(hours=8)
    assert world.store.rows[held.claim.id].hold_until == hold
    states: dict[dt.datetime, ClaimState] = {}
    while world.clock.current < hold + dt.timedelta(seconds=5):
        world.clock.advance(seconds=30 if world.clock.current < hold else 5)
        if world.clock.current <= hold:
            await world.store.extend(ORG, BEN.session_id, dt.timedelta(minutes=10), world.clock.current)
        with memory_transactions():
            await ClaimSweeper(world.service, world.clock).sweep()
        states[world.clock.current] = world.store.rows[held.claim.id].state
    again = await world.claim(BEN, "src/**")

    assert states[hold - dt.timedelta(minutes=10)] is ClaimState.GRANTED
    assert states[hold - dt.timedelta(seconds=30)] is ClaimState.GRANTED

    ended = world.store.rows[held.claim.id]
    assert (ended.state, ended.ended_reason) == (ClaimState.EXPIRED, "max_hold")
    assert again.outcome.value == "granted"
    assert again.claim.fencing_token is not None
    assert held.claim.fencing_token is not None
    assert again.claim.fencing_token > held.claim.fencing_token


async def test_the_daily_cleanup_removes_claims_ended_over_thirty_days_ago_and_keeps_the_rest() -> None:
    world = World()
    old = await world.claim(BEN, "old.md")
    await world.service.release(BEN, old.claim.id, old.claim.fencing_token)
    world.clock.advance(days=20)
    recent = await world.claim(BEN, "recent.md")
    await world.service.release(BEN, recent.claim.id, recent.claim.fencing_token)
    live = await world.claim(ANA, "live.md")
    world.store.lease_ends[ANA.session_id] = START + dt.timedelta(days=90)  # type: ignore[index]
    world.clock.advance(days=11)
    with memory_transactions():
        removed = await ClaimSweeper(world.service, UnitClock(world.clock)).clean()
    assert removed == 1
    assert set(world.store.rows) == {recent.claim.id, live.claim.id}
    assert world.types().count("retention.state_removed") == 1
