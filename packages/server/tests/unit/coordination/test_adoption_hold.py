"""AC-195 (R35.14; the warning's words are test_session_service.py's): a parked claim's adoption keeps the end set at
the acceptance. Ben's handoff carrying ``src/api/**`` is accepted at the start of the day with no coding session
live, under a maximum hold of 8 hours; Ana's coding session adopts it an hour later and sends heartbeats all day. Ten
minutes before the 8 hours from the acceptance her session is warned, and the claim is expired 5 seconds after."""

from __future__ import annotations

import datetime as dt
import uuid

from baton_server.coordination.application.claims import AdoptingSession
from baton_server.coordination.domain.claims import ClaimState
from baton_server.coordination.domain.events import HolderNotice
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE
from packages.server.tests.unit.coordination.test_claim_service import World
from packages.server.tests.unit.coordination.test_handoff_claims import (
    ANA_CODE,
    ANA_MEMBER,
    SYSTEM,
    accept,
    carried,
    path_spec,
)

HOLD = dt.timedelta(hours=8)


async def test_an_adopted_claim_heartbeating_all_day_is_warned_and_expires_at_the_hold_of_its_acceptance() -> None:
    world = World()
    handoff, claims = await carried(world, path_spec("src/api/**"))
    accepted_at = world.clock.current
    (parked,) = (await accept(world, handoff, claims)).parked
    ends = accepted_at + HOLD
    assert parked.lease_end == ends

    world.clock.advance(hours=1)
    world.store.add_session(ANA_CODE, "claude_code")
    adoption = await world.service.adopt_parked(
        ORG,
        ANA_MEMBER,
        PROJECT,
        AdoptingSession(ANA_CODE.session_id or uuid.uuid4(), "claude_code", SOURCE),
        attribution=SYSTEM,
    )
    (adopted,) = adoption.claims
    while world.clock.current + dt.timedelta(minutes=5) <= ends - dt.timedelta(minutes=10):
        world.clock.advance(minutes=5)
        await world.service.renew(ANA_CODE, adopted.id, adopted.fencing_token or 0)
    warning_at = ends - dt.timedelta(minutes=10)
    world.clock.current = warning_at
    world.seen.clear()

    warned = await world.service.warn_ending(ORG, warning_at, dt.timedelta(seconds=30))
    world.clock.current = ends + dt.timedelta(seconds=5)
    await world.service.sweep_scope(ORG, adopted.scope, SYSTEM)

    notices = [(n.kind, n.session_id, n.ends_at) for n in world.seen if isinstance(n, HolderNotice)]
    assert warned == 1
    assert notices[0] == ("max_hold_warning", ANA_CODE.session_id, ends)
    assert world.store.rows[adopted.id].state is ClaimState.EXPIRED
