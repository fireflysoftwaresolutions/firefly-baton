"""A handoff's carried claims are rendered from one batch read of the claims, whatever their number."""

import uuid
from collections.abc import Sequence

from baton_server.coordination.domain.claims import Claim
from packages.server.tests.unit.coordination.fakes import MemoryClaims
from packages.server.tests.unit.coordination.test_claim_service import ANA, World
from packages.server.tests.unit.coordination.test_queue_lengths import api_of


class Counted(MemoryClaims):
    def __init__(self, world: World) -> None:
        self.__dict__.update(world.store.__dict__)
        self.single = 0
        self.batches = 0

    async def get(self, org_id: uuid.UUID, claim_id: uuid.UUID) -> Claim | None:
        self.single += 1
        return await super().get(org_id, claim_id)

    async def many(self, org_id: uuid.UUID, claim_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Claim]:
        self.batches += 1
        return await super().many(org_id, claim_ids)


async def test_the_bodies_of_many_claims_take_one_read() -> None:
    world = World()
    claims = [(await world.claim(ANA, f"chapters/0{n}.md")).claim for n in range(1, 4)]
    counted = Counted(world)
    bodies = await api_of(world, counted).claim_bodies(ANA, [claim.id for claim in claims])
    assert sorted(bodies) == sorted(claim.id for claim in claims)
    assert (counted.batches, counted.single) == (1, 0)
