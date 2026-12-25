"""How a run ended, on PostgreSQL 17 with row-level security (R28.4, D423, D453): an ended run's state, who ended it
and the reason's stored text read back as they were written, through the repository and in the row itself; the
calibration of a new run counts the runs that ended done and never one ended with a reason while a step was open.

The work is a market study's readout; the other contexts are the in-memory gateways of the services test."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pyfly.context import ApplicationContext

from baton_server.execution.adapters.persistence.execution import SqlRuns
from baton_server.execution.domain.work import RunMode, RunState, Step, StepState
from packages.server.tests.integration.test_execution_services import (
    context,
    device_principal,
    services_for,
    started,
)
from packages.server.tests.integration.test_run_calibration_blocks import finished_runs

__all__ = ["context"]  # the execution repositories on the test database

MOVED = "The readout moved to Q1; the study stops here"


async def test_an_ended_run_reads_back_who_ended_it_and_why_and_calibration_counts_done_runs_only(
    context: ApplicationContext, organization: Any, baton: Any
) -> None:
    services = services_for(organization)
    principal = device_principal(organization, await started(services))

    async def ended(steps: list[Step], reason: str | None) -> uuid.UUID:
        run = await services.runs.start_run(
            principal,
            goal="EU pricing readout",
            mode=RunMode.AUTO,
            kind_of_work="market-research",
            estimate_minutes=60,
            project_id=None,
            session_id=None,
            steps=steps,
        )
        return (await services.runs.end_run(principal, run.id, reason=reason, base_version=None)).id

    stopped = await services.unit(lambda: ended([Step(uuid.uuid4(), 0, "write the readout")], MOVED))
    finished = await services.unit(lambda: ended([], None))

    read = await services.unit(lambda: SqlRuns().get(organization.id, stopped))
    assert (read.state, read.ended_by_member_id) == (RunState.ENDED, organization.member_id)
    assert read.end_reason is not None
    assert (read.end_reason.text, read.end_reason.author_member_id) == (MOVED, organization.member_id)
    done = await services.unit(lambda: SqlRuns().get(organization.id, finished))
    assert (done.state, done.ended_by_member_id, done.end_reason) == (RunState.DONE, organization.member_id, None)

    async with baton.transaction("baton_app", organization.id) as connection:
        row = await connection.fetchrow(
            "SELECT state, ended_by_member_id, end_reason_text_id IS NOT NULL AS has_reason, ended_at IS NOT NULL "
            "AS has_end FROM progress_runs WHERE org_id = $1 AND id = $2",
            organization.id,
            stopped,
        )
    assert dict(row) == {
        "state": "ended",
        "ended_by_member_id": organization.member_id,
        "has_reason": True,
        "has_end": True,
    }

    async def counted() -> int:
        found = await services.unit(
            lambda: services.runs.calibration(
                principal, project_id=organization.project_id, kind_of_work="market-research", estimate=None
            )
        )
        return found.runs_counted

    await finished_runs(services, baton, [1.0] * 18, kind="market-research")
    assert await counted() == 0  # 19 done runs: the one ended with a reason would complete the block
    await finished_runs(services, baton, [1.0], first=18, kind="market-research")
    assert await counted() == 20


async def test_the_estimates_report_reads_the_closed_steps_of_an_ended_and_a_running_run_beside_the_done_ones(
    context: ApplicationContext, organization: Any
) -> None:
    """D534, C-SN-07: a run ended with a reason closed one of its steps, so the report's read finds that step, though
    not the run, beside the done run; and a step closed in a run still running is read where it closed, in order of
    close. Only the done run's own row calibrates."""
    services = services_for(organization)
    principal = device_principal(organization, await started(services))

    async def run_of(names: list[str], reason: str | None, *, end: bool = True) -> tuple[uuid.UUID, uuid.UUID | None]:
        run = await services.runs.start_run(
            principal,
            goal="EU pricing readout",
            mode=RunMode.AUTO,
            kind_of_work="market-research",
            estimate_minutes=60,
            project_id=None,
            session_id=None,
            steps=[Step(uuid.uuid4(), 0, name) for name in names],
        )
        closed = run.steps[0].id if run.steps else None
        if closed is not None:
            await services.runs.transition_step(principal, run.id, closed, "start")
            await services.runs.transition_step(principal, run.id, closed, "close", glyph="✓", text="written")
        if end:
            await services.runs.end_run(principal, run.id, reason=reason, base_version=None)
        return run.id, closed

    _, written = await services.unit(lambda: run_of(["write the readout", "present the readout"], MOVED))
    finished, _ = await services.unit(lambda: run_of([], None))
    _, drafted = await services.unit(lambda: run_of(["draft the slides", "rehearse"], None, end=False))

    found = await services.unit(
        lambda: SqlRuns().closed_between(
            organization.id,
            project_ids=[organization.project_id],
            run_id=None,
            kind_of_work=None,
            start=dt.datetime(2000, 1, 1, tzinfo=dt.UTC),
            end=dt.datetime(2100, 1, 1, tzinfo=dt.UTC),
        )
    )
    assert [(work.kind, work.id, work.calibrates) for work in found] == [
        ("step", written, False),
        ("run", finished, True),
        ("step", drafted, False),
    ]


async def test_a_sessions_running_steps_leave_out_those_of_a_run_that_ended_with_a_reason(
    context: ApplicationContext, organization: Any
) -> None:
    """A run ended with a reason keeps the step it ran: the session's end no longer checkpoints or unverifies it, so
    the read of what a session's end stops finds only the runs still under way."""
    services = services_for(organization)
    session_id = await started(services)
    principal = device_principal(organization, session_id)

    async def running(name: str, reason: str | None) -> uuid.UUID:
        run = await services.runs.start_run(
            principal,
            goal="EU pricing readout",
            mode=RunMode.AUTO,
            kind_of_work="market-research",
            estimate_minutes=60,
            project_id=None,
            session_id=None,
            steps=[Step(uuid.uuid4(), 0, name)],
        )
        await services.runs.transition_step(principal, run.id, run.steps[0].id, "start")
        if reason is not None:
            await services.runs.end_run(principal, run.id, reason=reason, base_version=None)
        return run.id

    stopped = await services.unit(lambda: running("write the readout", MOVED))
    live = await services.unit(lambda: running("present the readout", None))

    found = await services.unit(lambda: SqlRuns().running_of_session(organization.id, session_id))
    assert [run.id for run in found] == [live]
    kept = await services.unit(lambda: SqlRuns().get(organization.id, stopped))
    assert (kept.state, kept.steps[0].state) == (RunState.ENDED, StepState.RUNNING)


async def test_who_started_a_run_reads_from_its_start_entry_in_one_read_and_an_unknown_run_reads_nothing(
    context: ApplicationContext, organization: Any
) -> None:
    """``Run.started_by``: the run.started entry's attribution, its member, agent, device and session, and its time,
    read for a page of runs at once; a run whose start entry is not there is left out."""
    services = services_for(organization)
    session_id = await started(services)
    principal = device_principal(organization, session_id)
    run = await services.unit(
        lambda: services.runs.start_run(
            principal,
            goal="EU pricing readout",
            mode=RunMode.AUTO,
            kind_of_work="market-research",
            estimate_minutes=60,
            project_id=None,
            session_id=None,
            steps=[],
        )
    )
    unknown = uuid.uuid4()
    found = await services.unit(lambda: SqlRuns().started_by(organization.id, [run.id, unknown]))
    assert list(found) == [run.id]
    attribution, at = found[run.id]
    assert (attribution.member_id, attribution.device_id, attribution.session_id, attribution.trust.value) == (
        organization.member_id,
        organization.device_id,
        session_id,
        "device_hook",
    )
    assert at == run.started_at


async def test_the_estimates_report_reads_no_run_for_a_reader_who_sees_no_project(
    context: ApplicationContext, organization: Any
) -> None:
    """An empty list of projects reads none: a member with no project role, or a token limited to other projects,
    reads no other project's runs, nor the runs in no project."""
    services = services_for(organization)
    principal = device_principal(organization, await started(services))

    async def finished() -> uuid.UUID:
        run = await services.runs.start_run(
            principal,
            goal="EU pricing readout",
            mode=RunMode.AUTO,
            kind_of_work="market-research",
            estimate_minutes=60,
            project_id=None,
            session_id=None,
            steps=[],
        )
        return (await services.runs.end_run(principal, run.id, reason=None, base_version=None)).id

    await services.unit(finished)

    def read(project_ids: list[uuid.UUID]) -> Any:
        return services.unit(
            lambda: SqlRuns().closed_between(
                organization.id,
                project_ids=project_ids,
                run_id=None,
                kind_of_work=None,
                start=dt.datetime(2000, 1, 1, tzinfo=dt.UTC),
                end=dt.datetime(2100, 1, 1, tzinfo=dt.UTC),
            )
        )

    assert len(await read([organization.project_id])) == 1
    assert await read([]) == []


async def test_the_estimates_reads_carry_when_each_steps_and_samples_run_started(
    context: ApplicationContext, organization: Any, baton: Any
) -> None:
    """The accounting read withholds a row whose time may reach before the first month it answers, so it needs when
    each row's run started, no step's time preceding it: the done run started on October 1 at 08:00 and its closed
    step carry that start in the report's read, and so does each sample of the kind's block, beside 19 later runs of
    the kind, each started an hour after the one before."""
    services = services_for(organization)
    principal = device_principal(organization, await started(services))
    began = dt.datetime(2026, 10, 1, 8, tzinfo=dt.UTC)

    async def finished() -> tuple[uuid.UUID, uuid.UUID]:
        run = await services.runs.start_run(
            principal,
            goal="EU pricing readout",
            mode=RunMode.AUTO,
            kind_of_work="market-research",
            estimate_minutes=60,
            project_id=None,
            session_id=None,
            steps=[Step(uuid.uuid4(), 0, "write the readout", kind_of_work="market-research")],
        )
        step = run.steps[0].id
        await services.runs.transition_step(principal, run.id, step, "start")
        await services.runs.transition_step(principal, run.id, step, "close", glyph="✓", text="written")
        await services.runs.end_run(principal, run.id, reason=None, base_version=None)
        return run.id, step

    run, step = await services.unit(finished)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE progress_runs SET started_at = $3 WHERE org_id = $1 AND id = $2", organization.id, run, began
        )
        await connection.execute(
            "INSERT INTO progress_runs (org_id, id, session_id, owner_member_id, goal_text_id, project_id, mode, "
            "kind_of_work, estimate_minutes, state, started_at, ended_at) "
            "SELECT r.org_id, gen_random_uuid(), r.session_id, r.owner_member_id, r.goal_text_id, r.project_id, "
            "r.mode, r.kind_of_work, 60, 'done', r.started_at + n * interval '1 hour', "
            "r.ended_at + n * interval '1 minute' "
            "FROM progress_runs r, generate_series(1, 19) AS n WHERE r.org_id = $1 AND r.id = $2",
            organization.id,
            run,
        )
        project = await connection.fetchval(
            "SELECT project_id FROM progress_runs WHERE org_id = $1 AND id = $2", organization.id, run
        )

    found = await services.unit(
        lambda: SqlRuns().closed_between(
            organization.id,
            project_ids=[project],
            run_id=run,
            kind_of_work=None,
            start=dt.datetime(2000, 1, 1, tzinfo=dt.UTC),
            end=dt.datetime(2100, 1, 1, tzinfo=dt.UTC),
        )
    )
    blocks = await services.unit(
        lambda: SqlRuns().last_blocks(
            organization.id, [(project, "market-research")], dt.datetime(2100, 1, 1, tzinfo=dt.UTC)
        )
    )

    assert [(work.kind, work.id, work.run_started_at) for work in found] == [("step", step, began), ("run", run, began)]
    assert [work.run_started_at for work in blocks[project, "market-research"]] == [began, began] + [
        began + dt.timedelta(hours=n) for n in range(1, 19)
    ]
