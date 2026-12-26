"""The runs whose running steps several sessions run, in one read on PostgreSQL 17 with row-level security (R16.24):
what the who report and the live board name on each session's row. A finished run and a step that is not running
stay out; the runs come back by id.

The work is a desk study of a regional bakery market, read by two researchers' sessions."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.execution.adapters.persistence.execution import SqlRuns, SqlSessions
from baton_server.execution.domain.sessions import Session
from baton_server.execution.domain.work import Evidence, ProgressRun, RunState, Step, StepState
from baton_server.journal.adapters.persistence import TextRepository
from packages.server.tests.integration.test_execution_repositories import T0, session_of, settings, stored
from packages.server.tests.integration.units import in_unit, slice_of

sessions, runs = SqlSessions(), SqlRuns()


@pytest.fixture
async def execution(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlSessions, SqlRuns, TextRepository, pool_size=4) as context:
        yield context


async def run_of(org: Any, owner: Session, runner: Session, state: StepState, run_state: RunState) -> ProgressRun:
    run = ProgressRun(
        org.id,
        uuid.uuid4(),
        owner.id,
        org.member_id,
        await stored(org, "goal", "Size the regional bakery market"),
        T0,
        project_id=org.project_id,
        state=run_state,
        steps=[Step(uuid.uuid4(), 1, "Read the sources", state=state, started_at=T0, session_id=runner.id)],
    )
    if state.closed:
        run.steps[0].evidence, run.steps[0].closed_at = Evidence("✓", None, (uuid.uuid4(),)), T0
    if run_state.finished:
        run.ended_at = T0
    await runs.add(run)
    return run


async def test_the_runs_several_sessions_run_steps_of_come_in_one_read_by_id(
    baton: Any, execution: Any, organization: Any
) -> None:
    ana, ben, other = session_of(organization), session_of(organization), session_of(organization)
    owners = [session_of(organization) for _ in range(4)]

    async def add() -> list[ProgressRun]:
        for session in (ana, ben, other, *owners):
            await sessions.add(session)
        return [
            await run_of(organization, owners[0], ana, StepState.RUNNING, RunState.RUNNING),
            await run_of(organization, owners[1], ben, StepState.RUNNING, RunState.BLOCKED),
            await run_of(organization, owners[2], ana, StepState.DONE, RunState.RUNNING),
            await run_of(organization, owners[3], ben, StepState.RUNNING, RunState.ENDED),
        ]

    of_ana, of_ben, closed, ended = await in_unit(settings(organization), add)
    found = await in_unit(settings(organization), lambda: runs.running_of_sessions(organization.id, [ana.id, ben.id]))
    assert [run.id for run in found] == sorted([of_ana.id, of_ben.id])
    assert {closed.id, ended.id}.isdisjoint(run.id for run in found)
    assert await in_unit(settings(organization), lambda: runs.running_of_sessions(organization.id, [other.id])) == []
