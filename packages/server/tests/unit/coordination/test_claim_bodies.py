"""A handoff's carried claims are rendered from one batch read of the claims, whatever their number."""

import uuid
from collections.abc import Sequence
from typing import cast

from pyfly.container import Provider

from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import Claim
from baton_server.journal.application.api import AsOf
from packages.server.tests.unit.coordination.fakes import MemoryClaimHistory, MemoryClaims, MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import ANA, World
from packages.server.tests.unit.coordination.test_queue_lengths import Views, api_of
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.web.support import FakeReferences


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


async def test_the_bodies_of_many_claims_as_they_stood_take_one_history_read() -> None:
    world = World()
    claims = [(await world.claim(ANA, f"chapters/0{n}.md")).claim for n in range(1, 4)]
    history = MemoryClaimHistory(world.store)
    history.record(1)
    views = ClaimViews(FakeReferences(), world.store, MemoryItems(), world.clock, history, projects=world.store)
    api = CoordinationApi(
        world.service, world.store, world.clock, views=cast("Provider[ClaimViews]", Views(views)), history=history
    )

    bodies = await api.claim_bodies(ANA, [claim.id for claim in claims], moment=AsOf(1, START, 1))

    assert sorted(bodies) == sorted(claim.id for claim in claims)
    assert [read for read in history.reads if read in ("get", "many")] == ["many"]


async def test_the_projects_of_many_claims_take_one_read_and_unknown_claims_are_absent() -> None:
    world = World()
    claims = [(await world.claim(ANA, f"chapters/0{n}.md")).claim for n in range(1, 3)]
    counted = Counted(world)
    found = await api_of(world, counted).claim_project_ids(ANA.org_id, [*(c.id for c in claims), uuid.uuid4()])
    assert found == {claim.id: claim.project_id for claim in claims}
    assert all(project is not None for project in found.values())
    assert (counted.batches, counted.single) == (1, 0)
