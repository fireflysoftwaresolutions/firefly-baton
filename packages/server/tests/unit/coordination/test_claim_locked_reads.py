"""Renew, release, withdraw and break read inside the scope lock only the claims that could matter to the claim they
change (its conflict candidates, claims.md P1 step 3 and P8), as a grant does, never every live claim of its scope:
in a repository of 20,000 live claims that read made every renew and release a tail (ADR 0038, 100 ms at p95)."""

from __future__ import annotations

import pytest

from baton_server.coordination.domain.claims import Claim, ClaimState
from packages.server.tests.unit.coordination.fakes import MemoryScope
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World


@pytest.fixture
def scope_reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """How many claims each candidate read inside a scope lock returned."""
    counted: list[int] = []
    original = MemoryScope.candidates

    async def counting(scope: MemoryScope, request: Claim | None = None) -> list[Claim]:
        found = await original(scope, request)
        counted.append(len(found))
        return found

    monkeypatch.setattr(MemoryScope, "candidates", counting)
    return counted


async def _busy_source(world: World) -> None:
    for index in range(200):
        await world.claim(BEN, f"data/table-{index}/**")


async def test_a_renew_reads_its_own_candidates_not_its_whole_scope(scope_reads: list[int]) -> None:
    world = World()
    await _busy_source(world)
    held = await world.claim(ANA, "chapters/03-methods.md")
    scope_reads.clear()
    await world.service.renew(ANA, held.claim.id, held.claim.fencing_token or 0)
    assert scope_reads == [1], "the claim itself, not the 201 claims of the source"


async def test_a_release_reads_its_own_candidates_and_still_grants_the_waiter_behind_it(
    scope_reads: list[int],
) -> None:
    world = World()
    await _busy_source(world)
    held = await world.claim(ANA, "chapters/03-methods.md")
    waiting = await world.claim(BEN, "chapters/**", wait=True)
    scope_reads.clear()
    await world.service.release(ANA, held.claim.id, held.claim.fencing_token or 0)
    assert world.store.rows[waiting.claim.id].state is ClaimState.GRANTED
    assert max(scope_reads) <= 2, f"no read of the whole source: {scope_reads}"


async def test_a_withdrawal_reads_its_own_candidates(scope_reads: list[int]) -> None:
    world = World()
    await _busy_source(world)
    await world.claim(ANA, "chapters/03-methods.md")
    waiting = await world.claim(BEN, "chapters/03-methods.md", wait=True)
    scope_reads.clear()
    await world.service.withdraw(BEN, waiting.claim.id)
    assert world.store.rows[waiting.claim.id].state.terminal
    assert max(scope_reads) <= 2, f"no read of the whole source: {scope_reads}"
