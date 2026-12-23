"""Playbook runs on the real schema (data-model.md, "Playbook runs and checkpoints"; ADR 0034, ADR 0037): a step's
playbook definition, performer, outcome and session, a run's pinned digest and inputs, now and as of a past
position; the runs whose running steps a session runs; and step checkpoints, insert-only, newest first and as of a
journal position.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.execution.adapters.persistence.execution import SqlCheckpoints, SqlRuns, SqlSessions
from baton_server.execution.domain.sessions import Session
from baton_server.execution.domain.work import (
    CheckpointCause,
    Evidence,
    Performer,
    ProgressRun,
    RunInput,
    Step,
    StepCheckpoint,
    StepState,
)
from baton_server.journal.adapters.persistence import TextRepository
from baton_server.shared.kernel.pagination import Cursor, PageRequest
from packages.server.tests.integration.test_execution_repositories import (
    T0,
    as_of,
    position_now,
    session_of,
    settings,
    stored,
)
from packages.server.tests.integration.units import in_unit, slice_of

REF = "baton:playbook/market-scan@2"

sessions, runs, checkpoints = SqlSessions(), SqlRuns(), SqlCheckpoints()


@pytest.fixture
async def execution(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlSessions, SqlRuns, SqlCheckpoints, TextRepository, pool_size=4) as context:
        yield context


async def pinned_playbook(baton: Any, org: Any) -> str:
    """The registry row a run pins; its digest is SHA-256 of ``market-scan@2``."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.schema_documents (org_id, ref, namespace, kind, name, version, title, document, digest) "
            "VALUES ($1, $2, 'baton', 'playbook', 'market-scan', 2, 'Market scan', '{\"steps\": []}', "
            "sha256('market-scan@2'::bytea))",
            org.id,
            REF,
        )
        digest = await connection.fetchval("SELECT encode(sha256('market-scan@2'::bytea), 'hex')")
    assert isinstance(digest, str)
    return digest


async def playbook_run(org: Any, owner: Session, runner: Session, *, inputs: tuple[RunInput, ...] = ()) -> ProgressRun:
    """A run of the market scan: a requester's brief, a researcher's two sources (instances), an optional review."""
    note = await stored(org, "evidence", "brief agreed")
    return ProgressRun(
        org.id,
        uuid.uuid4(),
        owner.id,
        org.member_id,
        await stored(org, "goal", "Scan the regional bakery market"),
        T0,
        project_id=org.project_id,
        playbook_ref=REF,
        inputs=inputs,
        steps=[
            Step(
                uuid.uuid4(),
                1,
                "Agree the brief",
                state=StepState.DONE,
                evidence=Evidence("✓", note, ()),
                closed_at=T0 + dt.timedelta(minutes=5),
                definition_key="brief",
                instance=1,
                performer=Performer(role="requester"),
                outcome="needs_changes",
            ),
            Step(
                uuid.uuid4(),
                2,
                "Read the sources",
                depends_on=(1,),
                state=StepState.RUNNING,
                started_at=T0 + dt.timedelta(minutes=6),
                definition_key="sources",
                instance=1,
                performer=Performer(capability="desk-research"),
                session_id=runner.id,
            ),
            Step(
                uuid.uuid4(),
                3,
                "Read the sources",
                depends_on=(1,),
                definition_key="sources",
                instance=2,
                performer=Performer(capability="desk-research"),
            ),
            Step(uuid.uuid4(), 4, "Review the scan", depends_on=(2, 3), definition_key="review", optional=True),
        ],
    )


def playbook_fields(run: ProgressRun) -> list[tuple[Any, ...]]:
    """What a playbook step adds, step by step: entities compare by id alone, so a read is checked by its values."""
    return [
        (step.definition_key, step.instance, step.performer, step.optional, step.outcome, step.session_id)
        for step in run.steps
    ]


async def add_sessions(*added: Session) -> None:
    for session in added:
        await sessions.add(session)


async def test_a_playbook_runs_steps_read_back_with_their_definition_performer_outcome_and_session(
    baton: Any, execution: Any, organization: Any
) -> None:
    digest = await pinned_playbook(baton, organization)
    owner, runner = session_of(organization), session_of(organization)

    async def add() -> ProgressRun:
        await add_sessions(owner, runner)
        run = await playbook_run(organization, owner, runner)
        await runs.add(run)
        return run

    run = await in_unit(settings(organization), add)
    got = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    assert got is not None
    assert playbook_fields(got) == [
        ("brief", 1, Performer(role="requester"), False, "needs_changes", None),
        ("sources", 1, Performer(capability="desk-research"), False, None, runner.id),
        ("sources", 2, Performer(capability="desk-research"), False, None, None),
        ("review", None, None, True, None, None),
    ]
    assert (got.playbook_ref, got.playbook_digest) == (REF, digest)
    async with baton.connect() as connection:
        performers = [
            row["performer"]
            for row in await connection.fetch(
                "SELECT performer::text FROM baton.run_steps WHERE org_id = $1 AND run_id = $2 ORDER BY number",
                organization.id,
                run.id,
            )
        ]
    assert [json.loads(body) if body else None for body in performers] == [
        {"role": "requester"},
        {"capability": "desk-research"},
        {"capability": "desk-research"},
        None,
    ]


async def test_a_step_save_writes_its_new_outcome_session_and_definition(
    baton: Any, execution: Any, organization: Any
) -> None:
    await pinned_playbook(baton, organization)
    owner, runner, other = session_of(organization), session_of(organization), session_of(organization)

    async def add() -> ProgressRun:
        await add_sessions(owner, runner, other)
        run = await playbook_run(organization, owner, runner)
        await runs.add(run)
        return run

    run = await in_unit(settings(organization), add)
    based_on = run.revision
    note = await in_unit(settings(organization), lambda: stored(organization, "evidence", "both sources read"))
    sources = run.steps[1]
    sources.state, sources.evidence, sources.outcome = StepState.DONE, Evidence("✓", note, ()), "done"
    second = run.steps[2]
    second.state, second.session_id, second.performer = StepState.RUNNING, other.id, Performer(role="contributor")
    run.steps[3].optional = False
    for step in (sources, second, run.steps[3]):
        step.version += 1
    await in_unit(settings(organization), lambda: runs.save(run, based_on))
    got = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    assert got is not None
    assert playbook_fields(got)[1:] == [
        ("sources", 1, Performer(capability="desk-research"), False, "done", runner.id),
        ("sources", 2, Performer(role="contributor"), False, None, other.id),
        ("review", None, None, False, None, None),
    ]


async def test_a_runs_inputs_keep_free_text_as_stored_text_and_other_kinds_as_values(
    baton: Any, execution: Any, organization: Any
) -> None:
    await pinned_playbook(baton, organization)
    owner, runner = session_of(organization), session_of(organization)

    async def add() -> tuple[ProgressRun, Any, Any]:
        await add_sessions(owner, runner)
        brief = await stored(organization, "input", "Bakeries within 50 km, independent only")
        site = await stored(organization, "input", "https://example.org/bakeries")
        given = (
            RunInput("region", "text", text=await stored(organization, "input", "Lower Saxony")),
            RunInput("brief", "long_text", text=brief),
            RunInput("sources", "integer", value=12),
            RunInput("due", "date", value="2027-01-15"),
            RunInput("budget", "number", value=2.5),
            RunInput("directory", "uri", text=site),
        )
        run = await playbook_run(organization, owner, runner, inputs=given)
        await runs.add(run)
        return run, brief, site

    run, brief, site = await in_unit(settings(organization), add)
    got = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    assert got is not None
    by_name = sorted(run.inputs, key=lambda value: value.name)
    assert got.inputs == tuple(by_name)  # a JSON object keeps no key order: the run reads them by name
    async with baton.connect() as connection:
        kept = json.loads(
            await connection.fetchval(
                "SELECT inputs::text FROM baton.progress_runs WHERE org_id = $1 AND id = $2", organization.id, run.id
            )
        )
    region = next(value for value in run.inputs if value.name == "region")
    assert region.text is not None
    assert kept == {
        "region": {"kind": "text", "text_id": str(region.text.text_id)},
        "brief": {"kind": "long_text", "text_id": str(brief.text_id)},
        "sources": {"kind": "integer", "value": 12},
        "due": {"kind": "date", "value": "2027-01-15"},
        "budget": {"kind": "number", "value": 2.5},
        "directory": {"kind": "uri", "text_id": str(site.text_id)},
    }


async def test_a_plans_runs_as_of_a_position_read_the_steps_playbook_fields_and_the_inputs_then(
    baton: Any, execution: Any, organization: Any
) -> None:
    digest = await pinned_playbook(baton, organization)
    plan_id = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO plans (org_id, id, human_id, kind, project_id, title, state, body_sha256, owner_member_id) "
            "VALUES ($1, $2, $3, 'plan', $4, 'Market scan', 'draft', sha256('plan'::bytea), $5)",
            organization.id,
            plan_id,
            f"P-{plan_id.hex[:12]}",
            organization.project_id,
            organization.member_id,
        )
    owner, runner = session_of(organization), session_of(organization)

    async def add() -> ProgressRun:
        await add_sessions(owner, runner)
        region = RunInput("region", "text", text=await stored(organization, "input", "Lower Saxony"))
        run = await playbook_run(organization, owner, runner, inputs=(region, RunInput("sources", "integer", value=3)))
        run.plan_id = plan_id
        await runs.add(run)
        return run

    run = await in_unit(settings(organization), add)
    position = await position_now(baton, organization)
    then = playbook_fields(run)
    note = await in_unit(settings(organization), lambda: stored(organization, "evidence", "read"))

    async def change() -> None:
        based_on = run.revision
        sources = run.steps[1]
        sources.state, sources.evidence, sources.outcome = StepState.DONE, Evidence("✓", note, ()), "done"
        sources.session_id = None
        run.steps[2].performer = Performer(role="contributor")
        sources.version += 1
        run.steps[2].version += 1
        await runs.save(run, based_on)

    await in_unit(settings(organization), change)
    past = await as_of(
        baton,
        organization,
        lambda moment: runs.runs_of_plan(organization.id, plan_id, moment=moment),
        position=position,
    )
    assert [playbook_fields(one) for one in past] == [then]
    assert (past[0].playbook_digest, [value.name for value in past[0].inputs]) == (digest, ["region", "sources"])
    region = past[0].inputs[0]
    assert (region.kind, region.text.text if region.text else None, past[0].inputs[1].value) == (
        "text",
        "Lower Saxony",
        3,
    )
    now = await as_of(baton, organization, lambda moment: runs.runs_of_plan(organization.id, plan_id, moment=moment))
    assert playbook_fields(now[0])[1:3] == [
        ("sources", 1, Performer(capability="desk-research"), False, "done", None),
        ("sources", 2, Performer(role="contributor"), False, None, None),
    ]


async def test_the_runs_of_a_session_are_those_with_a_running_step_it_runs_by_id(
    baton: Any, execution: Any, organization: Any
) -> None:
    await pinned_playbook(baton, organization)
    ending, elsewhere = session_of(organization), session_of(organization)
    owners = [session_of(organization) for _ in range(4)]

    async def add() -> list[ProgressRun]:
        await add_sessions(ending, elsewhere, *owners)
        made: list[ProgressRun] = []
        for owner in owners:
            run = await playbook_run(organization, owner, ending)
            made.append(run)
        made[1].steps[1].session_id = elsewhere.id  # its running step runs in another session
        done = made[2].steps[1]  # its step of the ending session is no longer running
        done.state, done.evidence, done.outcome = StepState.DONE, Evidence("✓", None, (uuid.uuid4(),)), "done"
        made[3].steps[2].state, made[3].steps[2].session_id = StepState.RUNNING, ending.id  # two steps of it
        for run in made:
            await runs.add(run)
        return made

    made = await in_unit(settings(organization), add)
    found = await in_unit(settings(organization), lambda: runs.running_of_session(organization.id, ending.id))
    assert [run.id for run in found] == sorted([made[0].id, made[3].id])
    by_id = {run.id: run for run in found}
    assert [step.session_id for step in by_id[made[3].id].steps] == [None, ending.id, ending.id, None]
    other = await in_unit(settings(organization), lambda: runs.running_of_session(organization.id, elsewhere.id))
    assert [run.id for run in other] == [made[1].id]


def checkpoint_of(
    org: Any,
    run: ProgressRun,
    step: Step,
    recorded_at: dt.datetime,
    *,
    cause: CheckpointCause = CheckpointCause.NOTE,
    note: Any = None,
    session: Session | None = None,
    checkpoint_id: uuid.UUID | None = None,
) -> StepCheckpoint:
    return StepCheckpoint(
        org_id=org.id,
        id=checkpoint_id or uuid.uuid4(),
        run_id=run.id,
        step_id=step.id,
        cause=cause,
        recorded_at=recorded_at,
        note=note,
        result_ids=(uuid.uuid4(), uuid.uuid4()),
        claim_ids=(uuid.uuid4(),),
        session_id=session.id if session is not None else None,
    )


async def stored_run(baton: Any, org: Any) -> tuple[ProgressRun, Session]:
    await pinned_playbook(baton, org)
    owner, runner = session_of(org), session_of(org)

    async def add() -> ProgressRun:
        await add_sessions(owner, runner)
        run = await playbook_run(org, owner, runner)
        await runs.add(run)
        return run

    return await in_unit(settings(org), add), runner


async def test_a_checkpoint_reads_back_with_its_cause_note_results_claims_and_session(
    baton: Any, execution: Any, organization: Any
) -> None:
    run, runner = await stored_run(baton, organization)

    async def add() -> StepCheckpoint:
        note = await stored(organization, "note", "Two of five sources read; resume at the trade register.")
        checkpoint = checkpoint_of(
            organization, run, run.steps[1], T0, cause=CheckpointCause.RESUME_NOTE, note=note, session=runner
        )
        await checkpoints.add(checkpoint)
        return checkpoint

    checkpoint = await in_unit(settings(organization), add)
    page = await in_unit(
        settings(organization), lambda: checkpoints.of_step(organization.id, run.steps[1].id, PageRequest(limit=10))
    )
    assert list(page.items) == [checkpoint]  # a value object: every field compared
    assert page.next_cursor is None


async def test_a_steps_checkpoints_page_newest_first_then_by_id(baton: Any, execution: Any, organization: Any) -> None:
    run, _ = await stored_run(baton, organization)
    step, other = run.steps[1], run.steps[2]
    low, high = uuid.UUID(int=1), uuid.UUID(int=2)
    made = [
        checkpoint_of(organization, run, step, T0),
        checkpoint_of(organization, run, step, T0 + dt.timedelta(minutes=2), checkpoint_id=high),
        checkpoint_of(organization, run, step, T0 + dt.timedelta(minutes=2), checkpoint_id=low),
        checkpoint_of(organization, run, step, T0 + dt.timedelta(minutes=1)),
        checkpoint_of(organization, run, other, T0 + dt.timedelta(minutes=9)),  # another step's
    ]

    async def add() -> None:
        for checkpoint in made:
            await checkpoints.add(checkpoint)

    await in_unit(settings(organization), add)
    first = await in_unit(
        settings(organization), lambda: checkpoints.of_step(organization.id, step.id, PageRequest(limit=2))
    )
    assert first.next_cursor is not None
    second = await in_unit(
        settings(organization),
        lambda: checkpoints.of_step(
            organization.id, step.id, PageRequest(limit=2, after=Cursor.decode(first.next_cursor or ""))
        ),
    )
    assert [c.id for c in first.items] + [c.id for c in second.items] == [low, high, made[3].id, made[0].id]
    assert second.next_cursor is None


async def test_the_latest_checkpoint_of_each_step_is_its_newest_and_a_step_without_one_is_absent(
    baton: Any, execution: Any, organization: Any
) -> None:
    run, _ = await stored_run(baton, organization)
    busy, quiet, untouched = run.steps[1], run.steps[2], run.steps[3]
    low, high = uuid.UUID(int=1), uuid.UUID(int=2)
    made = [
        checkpoint_of(organization, run, busy, T0 + dt.timedelta(minutes=3), checkpoint_id=high),
        checkpoint_of(organization, run, busy, T0 + dt.timedelta(minutes=3), checkpoint_id=low),
        checkpoint_of(organization, run, busy, T0 + dt.timedelta(minutes=1)),
        checkpoint_of(organization, run, quiet, T0),
    ]

    async def add() -> None:
        for checkpoint in made:
            await checkpoints.add(checkpoint)

    await in_unit(settings(organization), add)
    latest = await in_unit(
        settings(organization),
        lambda: checkpoints.latest_of_steps(organization.id, [busy.id, quiet.id, untouched.id]),
    )
    assert latest == {busy.id: made[0], quiet.id: made[3]}  # the same time: the greater id is the newer
    assert await in_unit(settings(organization), lambda: checkpoints.latest_of_steps(organization.id, [])) == {}


async def test_a_steps_checkpoints_as_of_a_position_leave_out_one_committed_after_it(
    baton: Any, execution: Any, organization: Any
) -> None:
    run, _ = await stored_run(baton, organization)
    step = run.steps[1]
    early = checkpoint_of(organization, run, step, T0 + dt.timedelta(minutes=1))
    await in_unit(settings(organization), lambda: checkpoints.add(early))
    position = await position_now(baton, organization)
    # Recorded at a time before the position's commit, as a unit that began before it would record it, but committed
    # after the position: a filter by recorded_at alone would show it.
    late = checkpoint_of(organization, run, step, T0 + dt.timedelta(minutes=2))
    await in_unit(settings(organization), lambda: checkpoints.add(late))

    def read(moment: Any) -> Any:
        return checkpoints.of_step(organization.id, step.id, PageRequest(limit=10), moment=moment)

    then = await as_of(baton, organization, read, position=position)
    now = await as_of(baton, organization, read)
    assert [c.id for c in then.items] == [early.id]
    assert list(now.items) == [late, early]
