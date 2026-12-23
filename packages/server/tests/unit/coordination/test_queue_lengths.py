"""How many claims wait behind a claim (``queue_length`` of the contract's ``Claim`` and ``Conflict``), read for a
whole set of claims at once: the hook's conflict answers and the claim views make one read of the waiting claims of
every scope involved, whatever the number of claims."""

import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import cast

from pyfly.container import Provider

from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.application.visibility import readable_projects
from baton_server.coordination.domain.claims import Claim, ClaimState
from packages.server.tests.unit.coordination.fakes import MemoryClaims, MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, CAI, World, principal
from packages.server.tests.web.support import FakeReferences

DIA = principal("dia")
HIDDEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")


class Views:
    """``Provider[ClaimViews]`` as the container hands it to the coordination api."""

    def __init__(self, views: ClaimViews) -> None:
        self._views = views

    def get(self) -> ClaimViews:
        return self._views


def api_of(world: World, store: MemoryClaims | None = None) -> CoordinationApi:
    reader = store or world.store
    views = ClaimViews(FakeReferences(), reader, MemoryItems(), world.clock, projects=world.store)
    return CoordinationApi(world.service, reader, world.clock, views=cast("Provider[ClaimViews]", Views(views)))


class CountingClaims(MemoryClaims):
    """The in-memory store, counting the reads of waiting claims it answers."""

    def __init__(self, world: World) -> None:
        self.__dict__.update(world.store.__dict__)
        self.batch_reads: list[list[str]] = []
        self.single_reads = 0

    async def waiting_in_scopes(
        self, org_id: uuid.UUID, scopes: Sequence[str], *, near: Mapping[uuid.UUID, Collection[str]] | None = None
    ) -> list[Claim]:
        self.batch_reads.append(sorted(scopes))
        return await super().waiting_in_scopes(org_id, scopes, near=near)

    async def queue(self, org_id: uuid.UUID, claim: Claim) -> list[Claim]:
        self.single_reads += 1
        return await super().queue(org_id, claim)


async def test_a_held_claim_counts_the_overlapping_claims_waiting_for_it() -> None:
    world = World()
    held = await world.claim(ANA, "chapters/03-methods.md")
    await world.claim(BEN, "chapters/03-methods.md", wait=True)
    await world.claim(CAI, "chapters/**", wait=True)
    elsewhere = await world.claim(DIA, "data/survey.csv")
    api = api_of(world)
    lengths = await api.queue_lengths(ANA, [held.claim, elsewhere.claim])
    assert lengths == {held.claim.id: 2, elsewhere.claim.id: 0}


async def test_a_waiting_claim_counts_itself_and_the_overlapping_ones_waiting_with_it() -> None:
    world = World()
    await world.claim(ANA, "chapters/03-methods.md")
    waiting = await world.claim(BEN, "chapters/03-methods.md", wait=True)
    await world.claim(CAI, "chapters/03-methods.md", wait=True)
    assert world.store.rows[waiting.claim.id].state is ClaimState.WAITING
    api = api_of(world)
    assert await api.queue_lengths(ANA, [world.store.rows[waiting.claim.id]]) == {waiting.claim.id: 2}


async def test_the_lengths_of_many_claims_take_one_read_of_the_waiting_claims() -> None:
    world = World()
    first = await world.claim(ANA, "chapters/01-intro.md")
    second = await world.claim(BEN, "data/survey.csv")
    await world.claim(CAI, "chapters/01-intro.md", wait=True)
    await world.claim(DIA, "data/survey.csv", wait=True)
    counting = CountingClaims(world)
    api = api_of(world, counting)
    lengths = await api.queue_lengths(ANA, [first.claim, second.claim])
    assert lengths == {first.claim.id: 1, second.claim.id: 1}
    assert (len(counting.batch_reads), counting.single_reads) == (1, 0)


async def test_no_read_is_made_for_claims_that_neither_hold_nor_wait() -> None:
    world = World()
    held = await world.claim(ANA, "chapters/01-intro.md")
    await world.service.release(ANA, held.claim.id, held.claim.fencing_token or 0)
    released = world.store.rows[held.claim.id]
    counting = CountingClaims(world)
    api = api_of(world, counting)
    assert await api.queue_lengths(ANA, [released]) == {released.id: 0}
    assert counting.batch_reads == []


async def test_waiters_of_a_project_the_reader_cannot_see_are_not_counted() -> None:
    world = World()
    held = await world.claim(ANA, "chapters/03-methods.md")
    await world.claim(BEN, "chapters/03-methods.md", wait=True)
    hidden = await world.claim(CAI, "chapters/**", wait=True)
    world.store.rows[hidden.claim.id].project_id = HIDDEN
    world.store.hidden_projects.add(HIDDEN)
    assert await api_of(world).queue_lengths(ANA, [held.claim]) == {held.claim.id: 1}


async def test_without_the_portfolio_only_the_projects_of_the_claims_shown_count() -> None:
    world = World()
    held = await world.claim(ANA, "chapters/03-methods.md")
    elsewhere = await world.claim(CAI, "chapters/**", wait=True)
    world.store.rows[elsewhere.claim.id].project_id = HIDDEN
    waiting = [world.store.rows[elsewhere.claim.id]]
    assert await readable_projects(None, ANA, waiting, shown=[held.claim]) == frozenset()
    assert await readable_projects(None, ANA, [held.claim], shown=[held.claim]) == {held.claim.project_id}
