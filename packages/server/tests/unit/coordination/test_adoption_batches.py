"""P16 beyond one batch: a session adopts at most 50 scopes of parked claims per unit; after the start commits, or
when a session comes back from stale, the rest are adopted 50 scopes per unit until none is left (claims.md P16)."""

import uuid

from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.claims import ADOPTION_BATCH, AdoptingSession, Adoption
from baton_server.coordination.domain.claims import ClaimState, LeaseClass
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE
from packages.server.tests.unit.coordination.test_claim_service import World
from packages.server.tests.unit.coordination.test_handoff_claims import (
    ANA_CODE,
    ANA_MEMBER,
    SYSTEM,
    accept,
    carried,
    named_spec,
)
from packages.server.tests.unit.shared.transactions import memory_transactions

SESSION = AdoptingSession(ANA_CODE.session_id or uuid.uuid4(), "claude_code", SOURCE)


async def parked_deliverables(world: World, count: int) -> list[uuid.UUID]:
    """``count`` deliverables, each a scope of its own, handed to Ana and parked for her next session."""
    handoff, claims = await carried(world, *(named_spec(f"chapter-{index:03d}") for index in range(count)))
    acceptance = await accept(world, handoff, claims)
    assert len(acceptance.parked) == count
    return [claim.id for claim in acceptance.parked]


async def test_the_rest_beyond_fifty_scopes_is_adopted_in_units_of_fifty_scopes() -> None:
    world = World()
    parked = await parked_deliverables(world, ADOPTION_BATCH + 7)
    world.store.add_session(ANA_CODE, "claude_code")
    api = CoordinationApi(world.service, world.store, world.clock)
    locks_before = len(world.store.locked)
    with memory_transactions() as units:
        adoption = await api.adopt_parked_in_batches(ORG, ANA_MEMBER, PROJECT, SESSION, attribution=SYSTEM)
    assert len(adoption.claims) == ADOPTION_BATCH + 7
    assert adoption.remaining == 0
    assert units.outcomes() == ["commit", "commit"]
    scope_locks = [len(scopes) for scopes in world.store.locked[locks_before:] if not scopes[0].startswith("park:")]
    assert scope_locks == [ADOPTION_BATCH, 7]
    assert {world.store.rows[claim].state for claim in parked} == {ClaimState.TRANSFERRED}
    assert {claim.lease_class for claim in adoption.claims} == {LeaseClass.SESSION}


async def test_a_batch_that_finds_nothing_left_ends_the_adoption() -> None:
    world = World()
    await parked_deliverables(world, 3)
    world.store.add_session(ANA_CODE, "claude_code")
    api = CoordinationApi(world.service, world.store, world.clock)
    with memory_transactions() as units:
        first = await api.adopt_parked_in_batches(ORG, ANA_MEMBER, PROJECT, SESSION, attribution=SYSTEM)
        again = await api.adopt_parked_in_batches(ORG, ANA_MEMBER, PROJECT, SESSION, attribution=SYSTEM)
    assert (len(first.claims), len(again.claims), again.remaining) == (3, 0, 0)
    assert units.outcomes() == ["commit", "commit"]


async def test_each_batch_runs_the_callers_step_in_its_unit() -> None:
    world = World()
    await parked_deliverables(world, ADOPTION_BATCH + 1)
    world.store.add_session(ANA_CODE, "claude_code")
    api = CoordinationApi(world.service, world.store, world.clock)
    seen: list[int] = []

    async def told(batch: Adoption) -> None:
        seen.append(len(batch.claims))

    with memory_transactions():
        await api.adopt_parked_in_batches(ORG, ANA_MEMBER, PROJECT, SESSION, attribution=SYSTEM, on_batch=told)
    assert seen == [ADOPTION_BATCH, 1]
