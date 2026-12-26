"""``listRuns`` reads only the runs its reader may see, in the query (``sees_run``'s rule, D525, D592): runs the reader
may not see never fill a page, so a person whose own run sits behind a page of runs of a project she does not read
still finds it on the first page.

The work is a market study: Ana's own desk research in no project, and the study's runs in its project."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from typing import Any

from baton_server.execution.application.ports import RunsSeen
from baton_server.execution.domain.work import Evidence, ProgressRun, Step, StepState
from baton_server.shared.kernel.pagination import PageRequest
from packages.server.tests.integration.test_execution_repositories import (
    T0,
    execution,
    run_with_steps,
    runs,
    session_of,
    sessions,
    settings,
    stored,
)
from packages.server.tests.integration.units import in_unit
from packages.server.tests.mcp.conftest import add_member

__all__ = ["execution"]  # the execution repositories' context, as their own tests build it


async def in_session(organization: Any) -> Any:
    """A new session of the member's: a session holds one live run."""
    session = session_of(organization)
    await sessions.add(session)
    return session


async def test_a_page_of_runs_holds_only_the_runs_its_reader_sees(execution: Any, organization: Any) -> None:
    async def work() -> tuple[ProgressRun, list[ProgressRun], Any, Any, Any]:
        own = dataclasses.replace(await run_with_steps(organization, await in_session(organization)), project_id=None)
        study = [
            dataclasses.replace(
                await run_with_steps(organization, await in_session(organization)),
                started_at=T0 + dt.timedelta(minutes=n),
            )
            for n in (1, 2, 3)
        ]
        for run in (own, *study):
            await runs.add(run)
        outside = RunsSeen(member_id=organization.member_id)  # reads no project
        first = await runs.list(organization.id, PageRequest(limit=2), seen=outside)
        every = await runs.list(organization.id, PageRequest(limit=10), seen=RunsSeen(every=True))
        readers = RunsSeen(projects=frozenset({organization.project_id}))
        project = await runs.list(organization.id, PageRequest(limit=10), seen=readers)
        return own, study, first, every, project

    own, study, first, every, project = await in_unit(settings(organization), work)
    assert ([run.id for run in first.items], first.next_cursor) == ([own.id], None)
    assert {run.id for run in every.items} == {own.id, *(run.id for run in study)}
    assert [run.id for run in project.items] == [run.id for run in reversed(study)]


async def test_a_run_in_no_project_is_read_by_its_owner_and_its_open_steps_responsible_only(
    execution: Any, organization: Any, baton: Any
) -> None:
    ben = await add_member(baton, organization, "Ben")
    ana = organization.member_id

    async def bens(state: StepState, responsible: uuid.UUID | None, minutes: int) -> ProgressRun:
        goal = await stored(organization, "goal", "Interview five distributors")
        step = Step(uuid.uuid4(), 1, "Call the distributors", state=state, assignee_member_id=responsible)
        if state is StepState.DONE:  # a closed step keeps its evidence and when it closed
            note = await stored(organization, "evidence", "Five calls logged")
            step.evidence, step.closed_at = Evidence("✓", note, (uuid.uuid4(),)), T0 + dt.timedelta(hours=1)
        started, session = T0 + dt.timedelta(minutes=minutes), await in_session(organization)
        return ProgressRun(organization.id, uuid.uuid4(), session.id, ben.member_id, goal, started, steps=[step])

    async def work() -> tuple[ProgressRun, Any]:
        open_for_ana = await bens(StepState.PENDING, ana, 1)
        for run in (open_for_ana, await bens(StepState.DONE, ana, 2), await bens(StepState.PENDING, None, 3)):
            await runs.add(run)
        return open_for_ana, await runs.list(organization.id, PageRequest(limit=10), seen=RunsSeen(member_id=ana))

    open_for_ana, listed = await in_unit(settings(organization), work)
    assert [run.id for run in listed.items] == [open_for_ana.id]


async def test_a_token_limited_to_some_projects_lists_its_members_own_runs_in_no_project_only(
    execution: Any, organization: Any, baton: Any
) -> None:
    ben = await add_member(baton, organization, "Ben")
    ana = organization.member_id

    async def work() -> tuple[ProgressRun, Any]:
        own = dataclasses.replace(await run_with_steps(organization, await in_session(organization)), project_id=None)
        goal = await stored(organization, "goal", "Interview five distributors")
        step = Step(uuid.uuid4(), 1, "Call the distributors", assignee_member_id=ana)
        session = await in_session(organization)
        bens = ProgressRun(organization.id, uuid.uuid4(), session.id, ben.member_id, goal, T0, steps=[step])
        for run in (own, bens):
            await runs.add(run)
        limited = RunsSeen(member_id=ana, responsible=False)
        return own, await runs.list(organization.id, PageRequest(limit=10), seen=limited)

    own, listed = await in_unit(settings(organization), work)
    assert [run.id for run in listed.items] == [own.id]
