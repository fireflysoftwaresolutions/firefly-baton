"""Waits and upgrades as the claim service runs them (R5.7, R7.3, R7.4, R7.5): a sole shared holder is upgraded at
once and one beside another holder waits; a wait ends expired after its wait time or released when its waiter
withdraws; the 51st waiter is denied; and a wait on a pattern is granted once, whole, when every claim under it ended.
"""

import datetime as dt

from baton_server.coordination.application.jobs import ClaimSweeper
from baton_server.coordination.domain.claims import ClaimState, Mode
from baton_server.coordination.domain.policy import MAX_WAITERS
from baton_server.coordination.domain.scope import Outcome
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, CAI, World, principal
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.unit.shared.transactions import memory_transactions


def long_leases(world: World, *who: object) -> None:
    """Every named session stays live for the whole scenario, so only the rule under test ends a claim."""
    for caller in who:
        world.store.lease_ends[caller.session_id] = START + dt.timedelta(hours=4)  # type: ignore[attr-defined]


async def test_a_sole_shared_holder_is_upgraded_at_once_with_a_new_token() -> None:
    """AC-473: A sole shared holder is upgraded at once; one beside another holder waits."""
    world = World()
    shared = await world.claim(ANA, "src/a.py", mode=Mode.SHARED)
    first_token = shared.claim.fencing_token
    upgraded = await world.claim(ANA, "src/a.py")
    assert upgraded.outcome is Outcome.UPGRADE
    assert upgraded.claim.id == shared.claim.id
    row = world.store.rows[shared.claim.id]
    assert (row.state, row.mode) == (ClaimState.GRANTED, Mode.EXCLUSIVE)
    assert first_token is not None
    assert row.fencing_token is not None
    assert row.fencing_token > first_token


async def test_an_upgrade_beside_another_shared_holder_waits_and_is_granted_exclusive_when_it_releases() -> None:
    """AC-473: A sole shared holder is upgraded at once; one beside another holder waits."""
    world = World()
    bens = await world.claim(BEN, "src/b.py", mode=Mode.SHARED)
    caras = await world.claim(CAI, "src/b.py", mode=Mode.SHARED)
    asked = await world.claim(BEN, "src/b.py", wait=True)
    assert (asked.outcome, asked.position) == (Outcome.QUEUE, 1)
    assert world.store.rows[asked.claim.id].state is ClaimState.WAITING
    await world.service.release(CAI, caras.claim.id, caras.claim.fencing_token)
    granted = world.store.rows[asked.claim.id]
    assert (granted.state, granted.mode) == (ClaimState.GRANTED, Mode.EXCLUSIVE)
    tokens = [token for token in (bens.claim.fencing_token, caras.claim.fencing_token) if token is not None]
    assert granted.fencing_token is not None
    assert granted.fencing_token > max(tokens)


async def test_a_withdrawn_wait_is_released_and_an_unserved_one_expires_after_its_wait_time() -> None:
    """AC-474: A wait ends expired after its wait time, and a waiter can withdraw."""
    world = World()
    long_leases(world, ANA, BEN, CAI)
    held = await world.claim(ANA, "src/a.py")
    bens = await world.claim(BEN, "src/a.py", wait=True)  # 10:00, the default wait of 30 minutes
    world.clock.advance(minutes=5)
    caras = await world.claim(CAI, "src/a.py", wait=True)  # 10:05
    world.clock.advance(minutes=5)
    await world.service.withdraw(CAI, caras.claim.id)  # 10:10
    assert world.store.rows[caras.claim.id].state is ClaimState.RELEASED
    world.clock.advance(minutes=19, seconds=59)
    with memory_transactions():
        await ClaimSweeper(world.service, world.clock).sweep()
    assert world.store.rows[bens.claim.id].state is ClaimState.WAITING, "still inside its 30 minutes"
    world.clock.advance(seconds=1)  # 10:30
    with memory_transactions():
        await ClaimSweeper(world.service, world.clock).sweep()
    expired = world.store.rows[bens.claim.id]
    assert (expired.state, expired.ended_reason) == (ClaimState.EXPIRED, "wait_time")
    world.clock.advance(minutes=1)  # 10:31
    await world.service.release(ANA, held.claim.id, held.claim.fencing_token)
    assert [world.store.rows[c.claim.id].state for c in (bens, caras)] == [ClaimState.EXPIRED, ClaimState.RELEASED]


async def test_the_fifty_first_waiter_is_denied_for_a_full_queue_and_the_fifty_keep_their_places() -> None:
    """AC-475: The 51st waiter is denied."""
    world = World()
    await world.claim(BEN, "src/a.py")
    waiters = [await world.claim(principal(f"waiter-{n}"), "src/a.py", wait=True) for n in range(MAX_WAITERS)]
    assert [waiter.position for waiter in waiters] == list(range(1, MAX_WAITERS + 1))
    refused = await world.claim(ANA, "src/a.py", wait=True)
    assert refused.outcome is Outcome.DENY
    assert world.store.rows[refused.claim.id].ended_reason == "queue_full"
    assert all(world.store.rows[waiter.claim.id].state is ClaimState.WAITING for waiter in waiters)
    assert [waiter.claim.id for waiter in waiters] == [
        claim.id
        for claim in sorted(world.store.rows.values(), key=lambda claim: (claim.requested_at, claim.id))
        if claim.state is ClaimState.WAITING
    ]


async def test_a_wait_on_a_pattern_is_granted_once_and_whole_when_every_claim_under_it_ended() -> None:
    """AC-476: A wait on a pattern is granted once, when every overlapping claim has ended."""
    world = World()
    users = await world.claim(BEN, "src/api/users.py")
    orders = await world.claim(CAI, "src/api/orders.py")
    asked = await world.claim(ANA, "src/api/**", wait=True)
    assert asked.outcome is Outcome.QUEUE
    await world.service.release(BEN, users.claim.id, users.claim.fencing_token)
    assert world.store.rows[asked.claim.id].state is ClaimState.WAITING, "Cara still holds a part of it"
    await world.service.release(CAI, orders.claim.id, orders.claim.fencing_token)
    granted = world.store.rows[asked.claim.id]
    assert (granted.state, [part.pattern.pattern for part in granted.patterns]) == (ClaimState.GRANTED, ["src/api/**"])
    anas = [claim for claim in world.store.rows.values() if claim.holder.session_id == ANA.session_id]
    assert [claim.id for claim in anas] == [asked.claim.id], "one claim, never a part of it"
    assert world.types().count("claim.granted") == 3  # Ben's, Cara's and Ana's one grant
