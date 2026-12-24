"""A viewer's session reads only (D200, D206, ADR 0048): a viewer of the project starts a session there, so their
chat agent can read the board, but the session starts no lanes and no runs. And a live host session resumes only in
the project it works in."""

from __future__ import annotations

import uuid

import pytest

from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.work import RunMode
from baton_server.shared.kernel.errors import Forbidden, ValidationFailed
from packages.server.tests.unit.execution.world import ANA, BEN, PROJECT, World, device_principal, session_principal


async def test_a_viewer_starts_a_session_in_the_project() -> None:
    world = World()
    world.projects.viewers.add(ANA)

    started = await world.start()

    assert started.session.project_id == PROJECT.project_id
    assert world.types() == ["session.started"]


async def test_a_viewers_session_starts_no_lanes() -> None:
    world = World()
    world.projects.viewers.add(ANA)
    session = (await world.start()).session

    with pytest.raises(Forbidden) as refused:
        await world.sessions.start_lane(session_principal(session.id), session.id, label="reviewer")

    assert refused.value.detail == "You view this project, so you cannot start lanes in it."
    assert world.state.lanes == {}


async def test_a_viewers_session_starts_no_runs() -> None:
    world = World()
    world.projects.viewers.add(ANA)
    session = (await world.start()).session

    with pytest.raises(Forbidden) as refused:
        await world.runs.start_run(
            session_principal(session.id),
            goal="read the board",
            mode=RunMode.AUTO,
            kind_of_work=None,
            estimate_minutes=None,
            project_id=PROJECT.project_id,
            session_id=None,
        )

    assert refused.value.detail == "You view this project, so you cannot start runs in it."
    assert world.state.runs == {}


async def test_a_contributors_session_still_starts_lanes_and_runs() -> None:
    world = World()
    session = (await world.start()).session
    principal = session_principal(session.id)

    await world.sessions.start_lane(principal, session.id, label="reviewer")
    await world.runs.start_run(
        principal,
        goal="ship refunds",
        mode=RunMode.AUTO,
        kind_of_work=None,
        estimate_minutes=None,
        project_id=PROJECT.project_id,
        session_id=None,
    )

    assert len(world.state.lanes) == len(world.state.runs) == 1


async def test_a_live_host_session_resumes_only_in_its_own_project() -> None:
    world = World()
    other = uuid.uuid4()
    world.projects.also_visible.add(other)
    first = await world.start()

    def naming(project_id: uuid.UUID) -> SessionStartRequest:
        return SessionStartRequest(host_kind="claude-code", host_session_id="host-1", project_id=project_id)

    with pytest.raises(ValidationFailed) as refused:
        await world.sessions.start(device_principal(), naming(other))
    again = await world.sessions.start(device_principal(), naming(PROJECT.project_id))

    assert refused.value.extensions["errors"] == [
        {"pointer": "/project", "message": "the live host session works in another project"}
    ]
    assert (again.resumed, again.session.id) == (True, first.session.id)


async def test_another_members_live_host_session_on_the_device_is_not_theirs_to_replay_in() -> None:
    world = World()
    anas = (await world.start()).session
    request = SessionStartRequest(host_kind="claude-code", host_session_id="host-1")

    assert await world.sessions.live_host_session(device_principal(BEN), request) is None
    found = await world.sessions.live_host_session(device_principal(ANA), request)
    assert found is not None
    assert found.id == anas.id
