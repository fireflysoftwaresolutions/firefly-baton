"""P8 as the service runs it (D799): a release promotes the waiters the domain's ``promotions`` chooses, so the rule
``test_scope_decisions`` tests is the one that runs. A waiter granted in the pass blocks the waiters it conflicts
with, a waiter that stays keeps those queued behind it (no overtaking, R7.1), and a waiter near nothing that ended
stays without a read of what blocks it."""

from baton_server.coordination.domain.claims import ClaimState
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, CAI, World, principal

DAN = principal("dan")


async def test_a_waiter_a_release_grants_blocks_the_next_waiter_it_conflicts_with() -> None:
    world = World()
    held = await world.claim(ANA, "src/a.py")
    first = await world.claim(BEN, "src/a.py", wait=True)
    second = await world.claim(CAI, "src/a.py", wait=True)
    await world.service.release(ANA, held.claim.id, held.claim.fencing_token)
    states = (world.store.rows[first.claim.id].state, world.store.rows[second.claim.id].state)
    assert states == (ClaimState.GRANTED, ClaimState.WAITING)


async def test_a_waiter_that_stays_keeps_the_waiter_queued_behind_it() -> None:
    world = World()
    held = await world.claim(ANA, "src/a.py")
    await world.claim(DAN, "src/b.py")
    both = await world.claim(BEN, "src/a.py", "src/b.py", wait=True)  # Dan still holds src/b.py
    behind = await world.claim(CAI, "src/a.py", wait=True)
    await world.service.release(ANA, held.claim.id, held.claim.fencing_token)
    states = (world.store.rows[both.claim.id].state, world.store.rows[behind.claim.id].state)
    assert states == (ClaimState.WAITING, ClaimState.WAITING)


async def test_a_waiter_near_nothing_that_ended_stays_without_a_read_of_its_blocker() -> None:
    world = World()
    held = await world.claim(ANA, "src/a.py")
    freed = await world.claim(BEN, "src/a.py", wait=True)
    await world.claim(DAN, "src/b.py")
    elsewhere = await world.claim(CAI, "src/b.py", wait=True)
    await world.service.release(ANA, held.claim.id, held.claim.fencing_token)
    states = (world.store.rows[freed.claim.id].state, world.store.rows[elsewhere.claim.id].state)
    assert states == (ClaimState.GRANTED, ClaimState.WAITING)
