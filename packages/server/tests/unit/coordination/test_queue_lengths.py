"""How many claims wait behind a claim (``queue_length`` of the contract's ``Claim`` and ``Conflict``), read for a
whole set of claims at once: the hook's conflict answers and the claim views make one read of the waiting claims of
every scope involved, whatever the number of claims."""

import uuid
from collections.abc import Sequence

from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.domain.claims import Claim, ClaimState
from packages.server.tests.unit.coordination.fakes import MemoryClaims
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, CAI, World, principal

DIA = principal("dia")


class CountingClaims(MemoryClaims):
    """The in-memory store, counting the reads of waiting claims it answers."""

    def __init__(self, world: World) -> None:
        self.__dict__.update(world.store.__dict__)
        self.batch_reads: list[list[str]] = []
        self.single_reads = 0

    async def waiting_in_scopes(self, org_id: uuid.UUID, scopes: Sequence[str]) -> list[Claim]:
        self.batch_reads.append(sorted(scopes))
        return await super().waiting_in_scopes(org_id, scopes)

    async def queue(self, org_id: uuid.UUID, claim: Claim) -> list[Claim]:
        self.single_reads += 1
        return await super().queue(org_id, claim)


async def test_a_held_claim_counts_the_overlapping_claims_waiting_for_it() -> None:
    world = World()
    held = await world.claim(ANA, "chapters/03-methods.md")
    await world.claim(BEN, "chapters/03-methods.md", wait=True)
    await world.claim(CAI, "chapters/**", wait=True)
    elsewhere = await world.claim(DIA, "data/survey.csv")
    api = CoordinationApi(world.service, world.store, world.clock)
    lengths = await api.queue_lengths(ANA.org_id, [held.claim, elsewhere.claim])
    assert lengths == {held.claim.id: 2, elsewhere.claim.id: 0}


async def test_a_waiting_claim_counts_itself_and_the_overlapping_ones_waiting_with_it() -> None:
    world = World()
    await world.claim(ANA, "chapters/03-methods.md")
    waiting = await world.claim(BEN, "chapters/03-methods.md", wait=True)
    await world.claim(CAI, "chapters/03-methods.md", wait=True)
    assert world.store.rows[waiting.claim.id].state is ClaimState.WAITING
    api = CoordinationApi(world.service, world.store, world.clock)
    assert await api.queue_lengths(ANA.org_id, [world.store.rows[waiting.claim.id]]) == {waiting.claim.id: 2}


async def test_the_lengths_of_many_claims_take_one_read_of_the_waiting_claims() -> None:
    world = World()
    first = await world.claim(ANA, "chapters/01-intro.md")
    second = await world.claim(BEN, "data/survey.csv")
    await world.claim(CAI, "chapters/01-intro.md", wait=True)
    await world.claim(DIA, "data/survey.csv", wait=True)
    counting = CountingClaims(world)
    api = CoordinationApi(world.service, counting, world.clock)
    lengths = await api.queue_lengths(ANA.org_id, [first.claim, second.claim])
    assert lengths == {first.claim.id: 1, second.claim.id: 1}
    assert (len(counting.batch_reads), counting.single_reads) == (1, 0)


async def test_no_read_is_made_for_claims_that_neither_hold_nor_wait() -> None:
    world = World()
    held = await world.claim(ANA, "chapters/01-intro.md")
    await world.service.release(ANA, held.claim.id, held.claim.fencing_token or 0)
    released = world.store.rows[held.claim.id]
    counting = CountingClaims(world)
    api = CoordinationApi(world.service, counting, world.clock)
    assert await api.queue_lengths(ANA.org_id, [released]) == {released.id: 0}
    assert counting.batch_reads == []
