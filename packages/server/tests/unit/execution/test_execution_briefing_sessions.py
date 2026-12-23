"""The briefing's other live sessions of the project (R29.4): the few it shows, newest first, and how many there are,
the same answer as filtering every live session the caller's presence shows, read without loading them all.

The work is a desk study: Ana's sessions on four laptops' worth of research, one of them ended, and Ben's."""

import dataclasses
import uuid

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.sessions import EndReason, Session
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.world import (
    BEN,
    PROJECT,
    World,
    device_principal,
    session_principal,
)


async def started(world: World, count: int) -> list[Session]:
    sessions: list[Session] = []
    for n in range(count):
        world.clock.advance(minutes=1)
        sessions.append((await world.start(f"host-{n}")).session)
    return sessions


async def as_presence_shows(world: World, principal: Principal, besides: uuid.UUID, limit: int) -> tuple[list, int]:
    """The answer as the briefing read it before: every live session presence shows, filtered and cut."""
    every = await world.sessions.presence(principal, project_id=PROJECT.project_id, member_id=None)
    others = [session for session in every if session.id != besides]
    return await world.views.sessions(principal.org_id, others[:limit], world.clock.current), len(others)


async def test_the_briefing_shows_the_newest_other_sessions_and_counts_them_as_presence_would() -> None:
    world = World()
    sessions = await started(world, 8)
    own, ended = sessions[3], sessions[6]
    principal = session_principal(own.id)
    await world.sessions.end(session_principal(ended.id), ended.id, reason=EndReason("cli"))

    found = await world.api.live_sessions(principal, PROJECT.project_id, own.id, 5)
    assert found == await as_presence_shows(world, principal, own.id, 5)
    bodies, total = found
    newest_first = [s for s in reversed(sessions) if s.id not in (own.id, ended.id)]
    assert ([body["id"] for body in bodies], total) == ([encode("ses", s.id) for s in newest_first[:5]], 6)
    assert await world.api.live_sessions(principal, PROJECT.project_id, own.id, 10) == await as_presence_shows(
        world, principal, own.id, 10
    )


async def test_a_reader_who_may_not_read_the_project_sees_only_their_own_sessions_and_another_project_is_refused() -> (
    None
):
    world = World()
    sessions = await started(world, 3)
    request = SessionStartRequest(host_kind="claude-code", host_session_id="ben-1", remote="github.com/acme/payments")
    bens = (await world.sessions.start(device_principal(BEN), request)).session
    limited = dataclasses.replace(device_principal(), project_ids=frozenset({uuid.uuid4()}))
    found = await world.api.live_sessions(limited, PROJECT.project_id, sessions[0].id, 5)
    assert found == await as_presence_shows(world, limited, sessions[0].id, 5)
    assert ([body["id"] for body in found[0]], found[1]) == ([encode("ses", s.id) for s in sessions[:0:-1]], 2)
    assert bens.project_id == PROJECT.project_id
    outsider = device_principal(BEN)
    world.projects.outsiders.add(BEN)
    with pytest.raises(NotFound):
        await world.api.live_sessions(outsider, PROJECT.project_id, sessions[0].id, 5)
