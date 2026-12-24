"""A lease time change waits for a claim's next renewal (R8.4, EC-30): the heartbeats of a session over HTTP after its
project's lease time is lowered. A heartbeat moves the session's lease to the heartbeat plus the project's lease time
as it reads it then, and never shortens it; the session's claims end with that lease (claims.md "Leases and effective
expiry"), which the claims store reads from the session row the way the database's claims read joins it.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import decode
from baton_server.coordination.domain.claims import ClaimState
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from packages.server.tests.unit.coordination.builders import ORG, PROJECT
from packages.server.tests.unit.execution.slices import Slice
from packages.server.tests.web.test_hook_claims_over_time import (
    as_the_database_reads_it,
    edit,
    heartbeat,
    serve,
    started,
    sweep,
)

THIRTY = dt.timedelta(minutes=30)


def at(world: Slice, hour: int, minute: int) -> None:
    world.clock.current = world.clock.current.replace(hour=hour, minute=minute, second=0, microsecond=0)


@pytest.fixture
def world() -> Slice:
    """Payments enforces claims with a 30-minute lease time, as the project's policy reads it."""
    payments = Slice(policy=CoordinationPolicy(enforcement=Enforcement.ENFORCE, lease_time=THIRTY))
    payments.projects.lease_minutes[PROJECT] = 30
    return payments


@pytest.fixture
async def client(world: Slice) -> AsyncIterator[PyFlyTestClient]:
    async with serve(world) as running:
        yield running


def lease_end(answered: dict[str, Any]) -> str:
    return str(answered["lease_end"]["at"])


async def claim_end(world: Slice, claim: str) -> tuple[ClaimState, dt.datetime | None]:
    held = await world.claims_store.get(ORG, decode(claim, "clm"))
    assert held is not None
    return held.state, held.effective_end()


async def test_a_lowered_lease_time_never_shortens_a_lease_and_applies_from_the_next_heartbeat_that_reaches_past_it(
    client: PyFlyTestClient, world: Slice
) -> None:
    """AC-37: Ana's session holds a claim whose lease end is 10:30 under a 30-minute lease time, its last heartbeat at
    10:00; Lea lowers the lease time to 5 minutes at 10:05. After the 10:09 heartbeat the claim is still granted with
    its lease end at 10:30, since a heartbeat never shortens a lease, and the claim sweeper at 10:20 leaves it granted;
    after the 10:28 heartbeat its lease end is 10:33, that heartbeat plus the new 5 minutes."""
    at(world, 9, 59)
    wire, ana = started(client, "ana")
    (held,) = edit(client, world, "ana", wire, "src/a.py", seq=2)["granted"]
    at(world, 10, 0)
    assert lease_end(heartbeat(client, "ana", wire)) == "2026-12-21T10:30:00.000000Z"

    at(world, 10, 5)
    world.projects.lease_minutes[PROJECT] = 5  # Lea's policy change: a new version the next lease read sees
    at(world, 10, 9)
    after_the_change = heartbeat(client, "ana", wire)
    as_the_database_reads_it(world, ana)

    assert lease_end(after_the_change) == "2026-12-21T10:30:00.000000Z"
    assert await claim_end(world, held["claim"]) == (
        ClaimState.GRANTED,
        dt.datetime(2026, 12, 21, 10, 30, tzinfo=dt.UTC),
    )
    at(world, 10, 20)
    await sweep(world)
    assert (await claim_end(world, held["claim"]))[0] is ClaimState.GRANTED

    at(world, 10, 28)
    renewed = heartbeat(client, "ana", wire)
    as_the_database_reads_it(world, ana)

    assert lease_end(renewed) == "2026-12-21T10:33:00.000000Z"
    assert await claim_end(world, held["claim"]) == (
        ClaimState.GRANTED,
        dt.datetime(2026, 12, 21, 10, 33, tzinfo=dt.UTC),
    )
