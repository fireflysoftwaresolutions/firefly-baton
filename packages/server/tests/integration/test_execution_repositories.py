"""The execution context's repositories against its ports, in units of a started pyfly context, on the real schema:
sessions (and coordination's session leases), lanes, activities with their derived active time, runs with steps and
dependencies, decisions, run messages, status blocks, the session log, notices delivered once, and client events.
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.application.api import SessionLeases
from baton_server.execution.adapters.persistence.execution import (
    SqlActivities,
    SqlCheckpoints,
    SqlClientEvents,
    SqlDecisions,
    SqlLanes,
    SqlNotices,
    SqlRunMessages,
    SqlRuns,
    SqlSessionLog,
    SqlSessions,
    SqlStatusBlocks,
)
from baton_server.execution.application.ports import (
    ActivityRepository,
    CheckpointRepository,
    ClientEventLog,
    DecisionRepository,
    LaneRepository,
    MemberSessions,
    MessageRepository,
    NoticeQueue,
    PlanRuns,
    RunningSteps,
    RunRepository,
    SessionFilter,
    SessionLogRepository,
    SessionRepository,
    SessionStepRuns,
    StatusRepository,
)
from baton_server.execution.domain.sessions import (
    Lane,
    LaneOutcome,
    Liveness,
    PartKind,
    Session,
    SessionLogLine,
    SessionState,
    StatusBlock,
    WorkPlace,
)
from baton_server.execution.domain.work import (
    Activity,
    CheckpointCause,
    Decision,
    DecisionState,
    Evidence,
    Notice,
    ProgressRun,
    RunMessage,
    RunMode,
    RunState,
    Step,
    StepCheckpoint,
    StepState,
)
from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence import positions
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.test_inbox_order_pages import captured
from packages.server.tests.integration.units import in_unit, slice_of

REPOSITORIES = (
    SqlSessions,
    SqlLanes,
    SqlActivities,
    SqlRuns,
    SqlDecisions,
    SqlRunMessages,
    SqlStatusBlocks,
    SqlSessionLog,
    SqlNotices,
    SqlClientEvents,
    SqlCheckpoints,
)
T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)

sessions = SqlSessions()
runs = SqlRuns()
texts = TextRepository()


@pytest.fixture
async def execution(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=4) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "execution")


async def stored(org: Any, field: str, body: str) -> TextField:
    """A text stored the way Journal.store_text stores it, with its id and commitment."""
    text = StoredText.commit(uuid.uuid4(), TextField(field, body, org.member_id))
    await texts.add(org.id, text)
    return TextField(field, body, org.member_id, text_id=text.id, commitment=text.commitment)


def session_of(org: Any, *, started: dt.datetime = T0, host_session: str | None = None) -> Session:
    return Session(
        org_id=org.id,
        id=uuid.uuid4(),
        agent_id=org.agent_id,
        host_kind="claude-code",
        liveness=Liveness.HEARTBEAT,
        trust=TrustLevel.DEVICE_HOOK,
        started_at=started,
        last_heartbeat_at=started,
        last_activity_at=started,
        lease_end=started + dt.timedelta(minutes=10),
        member_id=org.member_id,
        device_id=org.device_id,
        project_id=org.project_id,
        source_id=org.source_id,
        host_session_id=host_session or secrets.token_hex(8),
    )


async def work_item(baton: Any, org: Any) -> uuid.UUID:
    item = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.work_items (org_id, id, human_id, project_id, type, title, state) "
            "VALUES ($1, $2, $3, $4, 'task', 'Item', 'in_progress')",
            org.id,
            item,
            f"T-{secrets.token_hex(6)}",
            org.project_id,
        )
    return item


def test_the_context_binds_every_execution_port_to_its_repository(execution: ApplicationContext) -> None:
    bound = {
        port: type(execution.get_bean(port))
        for port in (
            SessionRepository,
            SessionLeases,
            MemberSessions,
            RunningSteps,
            PlanRuns,
            LaneRepository,
            ActivityRepository,
            RunRepository,
            DecisionRepository,
            MessageRepository,
            StatusRepository,
            SessionLogRepository,
            NoticeQueue,
            ClientEventLog,
            SessionStepRuns,
            CheckpointRepository,
        )
    }
    assert bound == {
        SessionRepository: SqlSessions,
        SessionLeases: SqlSessions,
        MemberSessions: SqlSessions,
        RunningSteps: SqlRuns,
        PlanRuns: SqlRuns,
        LaneRepository: SqlLanes,
        ActivityRepository: SqlActivities,
        RunRepository: SqlRuns,
        DecisionRepository: SqlDecisions,
        MessageRepository: SqlRunMessages,
        StatusRepository: SqlStatusBlocks,
        SessionLogRepository: SqlSessionLog,
        NoticeQueue: SqlNotices,
        ClientEventLog: SqlClientEvents,
        SessionStepRuns: SqlRuns,
        CheckpointRepository: SqlCheckpoints,
    }


async def test_a_session_reads_back_as_written_and_by_its_host_session(execution: Any, organization: Any) -> None:
    session = session_of(organization, host_session="host-1")

    async def work() -> tuple[Any, Any]:
        await sessions.add(session)
        return await sessions.get(organization.id, session.id), await sessions.find_live(
            organization.id, organization.device_id, "claude-code", "host-1"
        )

    got, live = await in_unit(settings(organization), work)
    assert got == session
    assert live == session


async def test_a_session_save_checks_its_version(execution: Any, organization: Any) -> None:
    session = session_of(organization)
    await in_unit(settings(organization), lambda: sessions.add(session))
    first = await in_unit(settings(organization), lambda: sessions.get(organization.id, session.id))
    second = await in_unit(settings(organization), lambda: sessions.get(organization.id, session.id))
    assert first is not None
    assert second is not None
    first.branch = "feat/x"
    await in_unit(settings(organization), lambda: sessions.save(first))
    second.branch = "feat/y"
    with pytest.raises(StaleVersion) as raised:
        await in_unit(settings(organization), lambda: sessions.save(second))
    assert raised.value.current_version == 2
    reloaded = await in_unit(settings(organization), lambda: sessions.get(organization.id, session.id))
    assert reloaded is not None
    assert (reloaded.branch, reloaded.version) == ("feat/x", 2)


async def test_a_heartbeat_and_a_lease_extension_never_shorten_the_lease(execution: Any, organization: Any) -> None:
    """AC-472 (in part: no 15-minute hold): A session keeps sending heartbeats while its agent thinks."""
    session = session_of(organization)
    await in_unit(settings(organization), lambda: sessions.add(session))
    session.lease_end = T0 + dt.timedelta(minutes=2)  # earlier than stored
    session.last_heartbeat_at = T0 + dt.timedelta(minutes=1)
    await in_unit(settings(organization), lambda: sessions.heartbeat(session))
    extended = await in_unit(
        settings(organization), lambda: sessions.extend(organization.id, session.id, dt.timedelta(minutes=30), T0)
    )
    kept = await in_unit(
        settings(organization), lambda: sessions.extend(organization.id, session.id, dt.timedelta(minutes=1), T0)
    )
    reloaded = await in_unit(settings(organization), lambda: sessions.get(organization.id, session.id))
    assert extended == kept == T0 + dt.timedelta(minutes=30)
    assert reloaded is not None
    assert reloaded.last_heartbeat_at == T0 + dt.timedelta(minutes=1)
    assert reloaded.lease_end == T0 + dt.timedelta(minutes=30)


async def test_ending_a_session_caps_its_lease_and_ends_it(execution: Any, organization: Any) -> None:
    session = session_of(organization)
    await in_unit(settings(organization), lambda: sessions.add(session))
    assert await in_unit(settings(organization), lambda: sessions.active(organization.id, session.id)) is True
    end = T0 + dt.timedelta(minutes=3)
    await in_unit(settings(organization), lambda: sessions.end(organization.id, session.id, end))
    reloaded = await in_unit(settings(organization), lambda: sessions.get(organization.id, session.id))
    assert reloaded is not None
    assert (reloaded.state, reloaded.lease_end, reloaded.ended_at) == (SessionState.ENDED, end, end)
    assert await in_unit(settings(organization), lambda: sessions.active(organization.id, session.id)) is False
    live = await in_unit(
        settings(organization), lambda: sessions.live_of_member(organization.id, organization.member_id)
    )
    assert session.id not in live


async def test_sessions_list_newest_first_in_keyset_pages(execution: Any, organization: Any) -> None:
    made = [session_of(organization, started=T0 + dt.timedelta(minutes=n)) for n in range(5)]

    async def add() -> None:
        for session in made:
            await sessions.add(session)

    await in_unit(settings(organization), add)
    query = SessionFilter(project_id=organization.project_id)
    first = await in_unit(settings(organization), lambda: sessions.list(organization.id, query, PageRequest(limit=2)))
    second = await in_unit(
        settings(organization),
        lambda: sessions.list(organization.id, query, PageRequest.of(2, first.next_cursor)),
    )
    third = await in_unit(
        settings(organization),
        lambda: sessions.list(organization.id, query, PageRequest.of(2, second.next_cursor)),
    )
    order = [session.id for page in (first, second, third) for session in page.items]
    assert order == [session.id for session in reversed(made)]
    assert third.next_cursor is None


async def test_due_finds_sessions_whose_lease_ran_out(execution: Any, organization: Any) -> None:
    lapsed, fresh = session_of(organization), session_of(organization)
    fresh.lease_end = fresh.last_heartbeat_at = fresh.last_activity_at = T0 + dt.timedelta(hours=2)

    async def add() -> None:
        await sessions.add(lapsed)
        await sessions.add(fresh)

    await in_unit(settings(organization), add)
    due = await in_unit(
        settings(organization), lambda: sessions.due(organization.id, T0 + dt.timedelta(minutes=30), 100)
    )
    assert lapsed.id in [session.id for session in due]
    assert fresh.id not in [session.id for session in due]


async def test_due_reads_a_stale_session_only_once_its_stale_end_can_have_run_out(
    execution: Any, organization: Any
) -> None:
    """A stale session is due once its organization's stale end (60 minutes by default) has passed since it went
    stale; before that the sweeper has nothing to do with it, so it does not read or lock it on every pass."""
    at = T0 + dt.timedelta(hours=3)
    recent, long_ago = session_of(organization), session_of(organization)
    for stale, since in ((recent, at - dt.timedelta(minutes=30)), (long_ago, at - dt.timedelta(minutes=90))):
        stale.state, stale.stale_since = SessionState.STALE, since
        stale.lease_end = stale.last_heartbeat_at = stale.last_activity_at = at + dt.timedelta(hours=1)

    async def add() -> None:
        await sessions.add(recent)
        await sessions.add(long_ago)

    await in_unit(settings(organization), add)
    due = await in_unit(settings(organization), lambda: sessions.due(organization.id, at, 100))
    assert [session.id for session in due] == [long_ago.id]


async def test_due_reads_an_active_session_once_its_organizations_idle_time_has_passed(
    execution: Any, organization: Any
) -> None:
    at = T0 + dt.timedelta(hours=3)
    quiet, busy = session_of(organization), session_of(organization)
    for session, last in ((quiet, at - dt.timedelta(minutes=20)), (busy, at - dt.timedelta(minutes=5))):
        session.last_activity_at = last  # the default idle time is 15 minutes
        session.lease_end, session.last_heartbeat_at = at + dt.timedelta(hours=1), at

    async def add() -> None:
        await sessions.add(quiet)
        await sessions.add(busy)

    await in_unit(settings(organization), add)
    due = await in_unit(settings(organization), lambda: sessions.due(organization.id, at, 100))
    assert [session.id for session in due] == [quiet.id]


async def test_the_due_sessions_come_whole_in_one_statement(execution: Any, organization: Any) -> None:
    lapsed, quiet = session_of(organization), session_of(organization)
    quiet.lease_end = T0 + dt.timedelta(hours=2)  # its heartbeat stopped: due, though its lease runs

    async def add() -> None:
        await sessions.add(lapsed)
        await sessions.add(quiet)

    await in_unit(settings(organization), add)
    with captured() as sent:
        due = await in_unit(
            settings(organization), lambda: sessions.due(organization.id, T0 + dt.timedelta(minutes=30), 100)
        )
    assert sorted((session.id, session.state) for session in due) == sorted(
        [(lapsed.id, SessionState.ACTIVE), (quiet.id, SessionState.ACTIVE)]
    )
    assert len([sql for sql, _ in sent if "FROM baton.sessions" in sql]) == 1


async def test_a_lane_is_found_live_by_its_host_agent_until_it_ends(execution: Any, organization: Any) -> None:
    session = session_of(organization)
    lanes = SqlLanes()
    lane = Lane(
        organization.id, uuid.uuid4(), session.id, "reviewer", T0, host_agent_id="a1", scope_patterns=("src/**",)
    )

    async def work() -> tuple[Any, Any]:
        await sessions.add(session)
        await lanes.add(lane)
        return await lanes.find_live(organization.id, session.id, "a1"), await lanes.live_of_session(
            organization.id, session.id
        )

    live, of_session = await in_unit(settings(organization), work)
    assert live == lane
    assert of_session == [lane]
    lane.ended_at, lane.outcome = T0 + dt.timedelta(minutes=5), LaneOutcome.DONE
    await in_unit(settings(organization), lambda: lanes.save(lane))
    assert await in_unit(settings(organization), lambda: lanes.find_live(organization.id, session.id, "a1")) is None


async def test_an_activitys_active_time_is_the_sum_of_its_active_intervals(
    baton: Any, execution: Any, organization: Any
) -> None:
    session = session_of(organization)
    activities = SqlActivities()
    item = await work_item(baton, organization)
    activity = Activity(organization.id, uuid.uuid4(), session.id, item, "Fix", T0)

    async def add() -> None:
        await sessions.add(session)
        await activities.add(activity)

    await in_unit(settings(organization), add)
    async with baton.transaction("baton_app", organization.id) as connection:
        for start, minutes in ((0, 3), (10, 2)):
            await connection.execute(
                "INSERT INTO baton.active_intervals (org_id, id, session_id, member_id, agent_id, activity_id, period, "
                "last_event_at) VALUES ($1, $2, $3, $4, $5, $6, tstzrange($7, $8), $8)",
                organization.id,
                uuid.uuid4(),
                session.id,
                organization.member_id,
                organization.agent_id,
                activity.id,
                T0 + dt.timedelta(minutes=start),
                T0 + dt.timedelta(minutes=start + minutes),
            )
    found = await in_unit(settings(organization), lambda: activities.get(organization.id, activity.id))
    open_ones = await in_unit(settings(organization), lambda: activities.open_of_session(organization.id, session.id))
    assert found is not None
    assert found.active_ms == 5 * 60 * 1000
    assert [a.id for a in open_ones] == [activity.id]


async def test_an_activity_reads_back_when_it_last_started_or_resumed(
    baton: Any, execution: Any, organization: Any
) -> None:
    """Started at T0 and read back; paused at +10 minutes and resumed at +30, read back; paused again at +40, read
    back: running since T0, then since +30 through the second pause."""
    session = session_of(organization)
    activities = SqlActivities()
    item = await work_item(baton, organization)
    activity, _ = Activity.start(
        org_id=organization.id, activity_id=uuid.uuid4(), session_id=session.id, item_id=item, title="Fix", now=T0
    )

    async def add() -> None:
        await sessions.add(session)
        await activities.add(activity)

    async def moved(*events: tuple[str, int]) -> dt.datetime | None:
        stored = await activities.get(organization.id, activity.id)
        assert stored is not None
        for name, minutes in events:
            stored.transition(name, T0 + dt.timedelta(minutes=minutes))
        await activities.save(stored)
        again = await activities.get(organization.id, activity.id)
        assert again is not None
        return again.running_since

    await in_unit(settings(organization), add)
    seen = [
        await in_unit(settings(organization), lambda: moved()),
        await in_unit(settings(organization), lambda: moved(("pause", 10), ("resume", 30))),
        await in_unit(settings(organization), lambda: moved(("pause", 40))),
    ]

    assert seen == [T0, T0 + dt.timedelta(minutes=30), T0 + dt.timedelta(minutes=30)]


async def test_a_running_activity_stored_without_its_last_resume_runs_only_from_its_rows_last_change(
    baton: Any, execution: Any, organization: Any
) -> None:
    """An activity stored before activities kept their last start or resume has none: it started at T0 and may have
    been paused and resumed since, at a time nobody kept. Read back while it runs, it runs from its row's last change,
    which comes no earlier than that resume, and not before, so a pause it may have had never counts to it."""
    session = session_of(organization)
    activities = SqlActivities()
    item = await work_item(baton, organization)
    activity, _ = Activity.start(
        org_id=organization.id, activity_id=uuid.uuid4(), session_id=session.id, item_id=item, title="Fix", now=T0
    )

    async def add() -> None:
        await sessions.add(session)
        await activities.add(activity)

    await in_unit(settings(organization), add)
    async with baton.transaction("baton_app", organization.id) as connection:
        changed: dt.datetime = await connection.fetchval(
            "UPDATE activities SET running_since = NULL WHERE org_id = $1 AND id = $2 RETURNING sys_from_at",
            organization.id,
            activity.id,
        )
    stored = await in_unit(settings(organization), lambda: activities.get(organization.id, activity.id))
    assert stored is not None

    assert [stored.runs_at(changed - dt.timedelta(microseconds=1)), stored.runs_at(changed)] == [False, True]


async def run_with_steps(org: Any, session: Session) -> ProgressRun:
    goal = await stored(org, "goal", "Ship the importer")
    note = await stored(org, "evidence", "tests pass")
    return ProgressRun(
        org.id,
        uuid.uuid4(),
        session.id,
        org.member_id,
        goal,
        T0,
        project_id=org.project_id,
        steps=[
            Step(uuid.uuid4(), 1, "design"),
            Step(
                uuid.uuid4(),
                2,
                "build",
                depends_on=(1,),
                state=StepState.DONE,
                evidence=Evidence("✓", note, (uuid.uuid4(),)),
                closed_at=T0 + dt.timedelta(minutes=9),
                active_minutes=12.5,
            ),
            Step(uuid.uuid4(), 3, "review", depends_on=(1, 2)),
        ],
    )


async def test_an_activitys_checkpoints_read_back_newest_first_and_never_as_a_steps(
    baton: Any, execution: Any, organization: Any
) -> None:
    session = session_of(organization)
    activities, checkpoints = SqlActivities(), SqlCheckpoints()
    item = await work_item(baton, organization)
    activity = Activity(organization.id, uuid.uuid4(), session.id, item, "Survey the grid operators", T0)
    made = [
        StepCheckpoint(
            organization.id,
            uuid.uuid4(),
            None,
            None,
            cause,
            T0 + dt.timedelta(minutes=minutes),
            result_ids=(uuid.uuid4(),),
            session_id=session.id,
            activity_id=activity.id,
        )
        for minutes, cause in ((1, CheckpointCause.CLAIM), (4, CheckpointCause.RESULT))
    ]

    async def add() -> None:
        await sessions.add(session)
        await activities.add(activity)
        for checkpoint in made:
            await checkpoints.add(checkpoint)

    await in_unit(settings(organization), add)
    latest = await in_unit(
        settings(organization), lambda: checkpoints.latest_of_activities(organization.id, [activity.id, uuid.uuid4()])
    )
    as_steps = await in_unit(
        settings(organization), lambda: checkpoints.latest_of_steps(organization.id, [activity.id])
    )
    assert latest == {activity.id: made[1]}  # a value object: every field compared
    assert as_steps == {}


async def test_a_run_reads_back_with_its_steps_dependencies_and_texts(execution: Any, organization: Any) -> None:
    session = session_of(organization)

    async def work() -> tuple[ProgressRun, Any, Any]:
        await sessions.add(session)
        run = await run_with_steps(organization, session)
        await runs.add(run)
        return run, await runs.get(organization.id, run.id), await runs.live_of_session(organization.id, session.id)

    run, got, live = await in_unit(settings(organization), work)
    assert got == run
    assert live == run


async def test_each_instance_of_a_many_step_reads_back_with_the_part_it_works_on(
    execution: Any, organization: Any
) -> None:
    """D761: a step of instances many that names its parts saves one run step per part, each with its part's text."""
    session = session_of(organization)

    async def add() -> ProgressRun:
        await sessions.add(session)
        goal = await stored(organization, "goal", "Size the market for fee pricing")
        extract = Step(uuid.uuid4(), 1, "Extract findings with citations", definition_key="extract", instance=1)
        run = ProgressRun(organization.id, uuid.uuid4(), session.id, organization.member_id, goal, T0, steps=[extract])
        await runs.add(run)
        return run

    async def name_parts(run_id: uuid.UUID) -> None:
        run = await runs.get(organization.id, run_id)
        assert run is not None
        based_on = run.revision
        parts = [await stored(organization, "part", name) for name in ("Pricing pages", "Merchant forums")]
        run.name_parts(run.steps[0].id, parts)
        await runs.save(run, based_on)

    run = await in_unit(settings(organization), add)
    await in_unit(settings(organization), lambda: name_parts(run.id))
    got = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    assert got is not None
    assert [(step.number, step.instance, step.part.text if step.part else None) for step in got.steps] == [
        (1, 1, "Pricing pages"),
        (2, 2, "Merchant forums"),
    ]


async def test_a_run_whose_session_retention_released_reads_back_with_none(
    baton: Any, execution: Any, organization: Any
) -> None:
    """D573: the sessions retention sets an unchanged run's ended session to null (revision 0071); the run reads back
    whole with no session, and no session's live run is it."""
    session = session_of(organization)

    async def add() -> ProgressRun:
        await sessions.add(session)
        run = await run_with_steps(organization, session)
        await runs.add(run)
        return run

    run = await in_unit(settings(organization), add)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.progress_runs SET session_id = NULL WHERE org_id = $1 AND id = $2", organization.id, run.id
        )

    got, live = await in_unit(
        settings(organization),
        lambda: _read_run_and_live(organization.id, run.id, session.id),
    )
    assert got == dataclasses.replace(run, session_id=None)
    assert live == {}


async def _read_run_and_live(org_id: uuid.UUID, run_id: uuid.UUID, session_id: uuid.UUID) -> tuple[Any, Any]:
    return await runs.get(org_id, run_id), await runs.live_of_sessions(org_id, [session_id])


async def test_each_run_names_its_project_or_none_in_one_read_and_unknown_runs_are_absent(
    execution: Any, organization: Any
) -> None:
    first, second = session_of(organization), session_of(organization)

    async def work() -> tuple[ProgressRun, ProgressRun, dict[uuid.UUID, uuid.UUID | None], dict[Any, Any]]:
        await sessions.add(first)
        await sessions.add(second)
        in_project = await run_with_steps(organization, first)
        personal = dataclasses.replace(await run_with_steps(organization, second), project_id=None)
        await runs.add(in_project)
        await runs.add(personal)
        found = await runs.run_projects(organization.id, [in_project.id, personal.id, uuid.uuid4()])
        return in_project, personal, found, await runs.run_projects(organization.id, [])

    in_project, personal, found, none = await in_unit(settings(organization), work)
    assert found == {in_project.id: organization.project_id, personal.id: None}
    assert none == {}


async def test_a_run_keeps_its_pinned_playbook_with_that_versions_digest(
    baton: Any, execution: Any, organization: Any
) -> None:
    ref = "baton:playbook/market-scan@2"
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.schema_documents (org_id, ref, namespace, kind, name, version, title, document, digest) "
            "VALUES ($1, $2, 'baton', 'playbook', 'market-scan', 2, 'Market scan', '{\"steps\": []}', "
            "sha256('market-scan@2'::bytea))",
            organization.id,
            ref,
        )
    session = session_of(organization)

    async def add() -> ProgressRun:
        await sessions.add(session)
        run = await run_with_steps(organization, session)
        run.playbook_ref = ref
        await runs.add(run)
        return run

    run = await in_unit(settings(organization), add)
    got = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    async with baton.connect() as connection:
        digest = await connection.fetchval(
            "SELECT playbook_digest = sha256('market-scan@2'::bytea) FROM baton.progress_runs "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            run.id,
        )
    assert got is not None
    assert got.playbook_ref == ref
    assert digest is True


async def test_a_run_save_checks_its_version_and_rewrites_the_dependencies(execution: Any, organization: Any) -> None:
    session = session_of(organization)

    async def add() -> ProgressRun:
        await sessions.add(session)
        run = await run_with_steps(organization, session)
        await runs.add(run)
        return run

    run = await in_unit(settings(organization), add)
    based_on = run.revision
    run.steps[2].depends_on = (2,)
    run.steps.append(Step(uuid.uuid4(), 4, "release", depends_on=(3,)))
    await in_unit(settings(organization), lambda: runs.save(run, based_on))
    reloaded = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    assert reloaded == run
    with pytest.raises(StaleVersion):
        await in_unit(settings(organization), lambda: runs.save(run, based_on))


async def test_of_two_writes_of_one_run_that_change_only_steps_the_second_is_stale(
    execution: Any, organization: Any
) -> None:
    session = session_of(organization)

    async def add() -> ProgressRun:
        await sessions.add(session)
        run = await run_with_steps(organization, session)
        await runs.add(run)
        return run

    run = await in_unit(settings(organization), add)
    first = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    second = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    assert first is not None
    assert second is not None
    based_on = first.revision
    first.steps[0].name, first.steps[0].version = "design the grid model", 2
    second.steps[2].name, second.steps[2].version = "review the sources", 2
    await in_unit(settings(organization), lambda: runs.save(first, based_on))
    with pytest.raises(StaleVersion) as raised:
        await in_unit(settings(organization), lambda: runs.save(second, based_on))
    reloaded = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    assert raised.value.current_version == 1  # the run's own version: only a step changed
    assert reloaded is not None
    assert [step.name for step in reloaded.steps] == ["design the grid model", "build", "review"]


async def blocked_on_a_lock(baton: Any) -> None:
    """Return once some transaction of this database waits for a lock, each poll one round trip."""
    async with baton.connect() as observer:
        for _ in range(5000):
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
            ):
                return
    raise AssertionError("no transaction ever waited for the run")


async def test_a_write_of_a_run_waits_for_a_concurrent_one_and_then_finds_it_stale(
    baton: Any, execution: Any, organization: Any
) -> None:
    session = session_of(organization)

    async def add() -> ProgressRun:
        await sessions.add(session)
        run = await run_with_steps(organization, session)
        await runs.add(run)
        return run

    run = await in_unit(settings(organization), add)
    first = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    second = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    assert first is not None
    assert second is not None
    based_on = first.revision
    first.steps[0].name, first.steps[0].version = "design the grid model", 2
    second.steps[2].name, second.steps[2].version = "review the sources", 2
    saved, release = asyncio.Event(), asyncio.Event()

    async def slow() -> None:
        await runs.save(first, based_on)
        saved.set()
        await release.wait()  # commits only once the other write waits for it

    async def concurrent() -> None:
        await saved.wait()
        waiter = asyncio.ensure_future(
            in_unit(settings(organization), lambda: runs.save(second, based_on), retried=False)
        )
        await blocked_on_a_lock(baton)
        release.set()
        with pytest.raises(StaleVersion):
            await waiter

    await asyncio.gather(in_unit(settings(organization), slow, retried=False), concurrent())
    reloaded = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    assert reloaded is not None
    assert [step.name for step in reloaded.steps] == ["design the grid model", "build", "review"]


async def test_a_run_moves_to_a_plan_without_a_version_and_a_later_step_write_keeps_it_there(
    baton: Any, execution: Any, organization: Any
) -> None:
    session = session_of(organization)
    plan_id = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO plans (org_id, id, human_id, kind, project_id, title, state, body_sha256, owner_member_id) "
            "VALUES ($1, $2, $3, 'plan', $4, 'Grid study', 'draft', sha256('plan'::bytea), $5)",
            organization.id,
            plan_id,
            f"P-{plan_id.hex[:12]}",
            organization.project_id,
            organization.member_id,
        )

    async def add() -> ProgressRun:
        await sessions.add(session)
        run = await run_with_steps(organization, session)
        await runs.add(run)
        return run

    run = await in_unit(settings(organization), add)
    based_on = run.revision  # read before the move
    await in_unit(settings(organization), lambda: runs.move_to_plan(organization.id, run.id, plan_id))
    run.steps[0].name, run.steps[0].version = "design the grid model", 2
    await in_unit(settings(organization), lambda: runs.save(run, based_on))
    reloaded = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    assert reloaded is not None
    assert (reloaded.plan_id, reloaded.version, reloaded.steps[0].name) == (plan_id, 1, "design the grid model")


async def test_a_step_needs_approval_when_a_decision_names_it_and_is_approved_when_it_is_taken(
    execution: Any, organization: Any
) -> None:
    session = session_of(organization)
    decisions = SqlDecisions()

    async def add() -> tuple[ProgressRun, Decision]:
        await sessions.add(session)
        run = await run_with_steps(organization, session)
        await runs.add(run)
        decision = Decision(
            organization.id,
            uuid.uuid4(),
            await stored(organization, "question", "Ship it?"),
            (("A", "Ship"), ("B", "Wait")),
            "A",
            RunMode.AUTO,
            T0,
            run_id=run.id,
            approves_step_ids=(run.steps[2].id,),
        )
        await decisions.add(decision)
        return run, decision

    run, decision = await in_unit(settings(organization), add)
    pending = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    waiting = await in_unit(settings(organization), lambda: decisions.waiting_of_run(organization.id, run.id))
    decision.state, decision.chosen, decision.version = DecisionState.TAKEN, "A", 2
    await in_unit(settings(organization), lambda: decisions.save(decision, 1))
    approved = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    reread = await in_unit(settings(organization), lambda: decisions.get(organization.id, decision.id))
    assert pending is not None
    assert approved is not None
    assert [(s.needs_approval, s.approved) for s in pending.steps] == [(False, False), (False, False), (True, False)]
    assert waiting == 1
    assert [(s.needs_approval, s.approved) for s in approved.steps][2] == (True, True)
    assert reread == decision


async def test_a_decision_reads_back_with_the_deadline_it_was_asked_with(execution: Any, organization: Any) -> None:
    """AC-515 (R28.15): a decision reads back with the deadline it was asked with."""
    decisions = SqlDecisions()
    due = T0 + dt.timedelta(days=3)

    async def add() -> Decision:
        decision = Decision(
            organization.id,
            uuid.uuid4(),
            await stored(organization, "question", "Which fee tier do we test first?"),
            (("A", "One percent"), ("B", "Flat fee")),
            "A",
            RunMode.GUIDED,
            T0,
            project_id=organization.project_id,
            addressee_member_id=organization.member_id,
            due_at=due,
        )
        await decisions.add(decision)
        return decision

    decision = await in_unit(settings(organization), add)
    reread = await in_unit(settings(organization), lambda: decisions.get(organization.id, decision.id))
    assert reread is not None
    assert reread.due_at == due


async def test_run_messages_read_oldest_first_and_record_their_acknowledgement(
    execution: Any, organization: Any
) -> None:
    session = session_of(organization)
    messages = SqlRunMessages()

    async def add() -> tuple[ProgressRun, list[RunMessage]]:
        await sessions.add(session)
        run = await run_with_steps(organization, session)
        await runs.add(run)
        made = [
            RunMessage(
                organization.id,
                uuid.uuid4(),
                run.id,
                "question",
                await stored(organization, "message", f"m{n}"),
                T0 + dt.timedelta(minutes=n),
            )
            for n in range(3)
        ]
        for message in made:
            await messages.add(message)
        return run, made

    run, made = await in_unit(settings(organization), add)
    made[0].acknowledged_at = T0 + dt.timedelta(minutes=5)
    await in_unit(settings(organization), lambda: messages.save(made[0]))
    first = await in_unit(
        settings(organization), lambda: messages.of_run(organization.id, run.id, PageRequest(limit=2))
    )
    rest = await in_unit(
        settings(organization), lambda: messages.of_run(organization.id, run.id, PageRequest.of(2, first.next_cursor))
    )
    assert [m.id for m in [*first.items, *rest.items]] == [m.id for m in made]
    assert first.items[0].acknowledged_at == T0 + dt.timedelta(minutes=5)


async def test_the_latest_status_block_of_each_session_and_each_project_is_returned(
    execution: Any, organization: Any
) -> None:
    one, two = session_of(organization), session_of(organization)
    blocks = SqlStatusBlocks()

    async def add() -> list[StatusBlock]:
        await sessions.add(one)
        await sessions.add(two)
        made = [
            StatusBlock(
                organization.id,
                uuid.uuid4(),
                session.id,
                organization.project_id,
                await stored(organization, "status", f"s{n}"),
                T0 + dt.timedelta(minutes=n),
            )
            for n, session in enumerate((one, one, two))
        ]
        for block in made:
            await blocks.add(block)
        return made

    made = await in_unit(settings(organization), add)
    latest = await in_unit(settings(organization), lambda: blocks.latest(organization.id, [one.id, two.id]))
    assert latest == {one.id: made[1], two.id: made[2]}
    by_project = await in_unit(
        settings(organization),
        lambda: blocks.latest_of_projects(organization.id, [organization.project_id, uuid.uuid4()]),
    )
    assert by_project == {organization.project_id: made[2]}  # projects without a block are left out


async def test_the_latest_status_block_as_of_a_moment_is_the_newest_posted_by_then(
    baton: Any, execution: Any, organization: Any
) -> None:
    """Two blocks posted before the moment and one after: as of the moment, the session and the project show the
    second one, the newest of those that existed then."""
    survey = session_of(organization)
    blocks = SqlStatusBlocks()

    async def post(*minutes: int) -> list[StatusBlock]:
        made = [
            StatusBlock(
                organization.id,
                uuid.uuid4(),
                survey.id,
                organization.project_id,
                await stored(organization, "status", f"coded {n} interviews"),
                T0 + dt.timedelta(minutes=n),
            )
            for n in minutes
        ]
        for block in made:
            await blocks.add(block)
        return made

    async def first_two() -> list[StatusBlock]:
        await sessions.add(survey)
        return await post(1, 2)

    _, second = await in_unit(settings(organization), first_two)
    moment = await position_now(baton, organization)
    (third,) = await in_unit(settings(organization), lambda: post(3))

    async def newest(moment: Any) -> tuple[Any, Any]:
        return (
            await blocks.latest(organization.id, [survey.id], moment=moment),
            await blocks.latest_of_projects(organization.id, [organization.project_id], moment=moment),
        )

    then = await as_of(baton, organization, newest, position=moment)
    now = await as_of(baton, organization, newest)
    assert then == ({survey.id: second}, {organization.project_id: second})
    assert now == ({survey.id: third}, {organization.project_id: third})


async def test_the_session_log_lists_a_project_newest_first(execution: Any, organization: Any) -> None:
    log = SqlSessionLog()

    async def add() -> list[SessionLogLine]:
        made = [
            SessionLogLine(
                organization.id,
                uuid.uuid4(),
                organization.project_id,
                await stored(organization, "outcome", f"o{n}"),
                T0 + dt.timedelta(hours=n),
                commits=("a" * 40,),
            )
            for n in range(3)
        ]
        for line in made:
            await log.add(line)
        return made

    made = await in_unit(settings(organization), add)
    page = await in_unit(
        settings(organization),
        lambda: log.list(organization.id, PageRequest(limit=5), project_id=organization.project_id),
    )
    assert list(page.items) == list(reversed(made))


async def test_each_notice_is_delivered_once_even_to_concurrent_takers(execution: Any, organization: Any) -> None:
    session = session_of(organization)
    notices = SqlNotices()

    async def add() -> list[Notice]:
        await sessions.add(session)
        made = [
            Notice(
                organization.id,
                uuid.uuid4(),
                session.id,
                "lease_warning",
                f"n{n}",
                T0 + dt.timedelta(seconds=n),
                ref=f"r{n}",
            )
            for n in range(6)
        ]
        for notice in made:
            await notices.add(notice)
        return made

    made = await in_unit(settings(organization), add)
    waiting = await in_unit(settings(organization), lambda: notices.pending(organization.id, session.id))
    taken = await asyncio.gather(
        *(in_unit(settings(organization), lambda: notices.take(organization.id, session.id, 4)) for _ in range(3))
    )
    delivered = [notice.id for batch in taken for notice in batch]
    after = await in_unit(settings(organization), lambda: notices.pending(organization.id, session.id))
    assert (waiting, after) == (6, 0)
    assert sorted(delivered) == sorted(notice.id for notice in made)
    assert all(batch == sorted(batch, key=lambda n: n.created_at) for batch in taken)
    assert next(n for batch in taken for n in batch if n.id == made[0].id).ref == "r0"


async def test_a_client_sequence_is_seen_once(execution: Any, organization: Any) -> None:
    session = session_of(organization)
    events = SqlClientEvents()

    async def work() -> list[bool]:
        await sessions.add(session)
        return [
            await events.seen(organization.id, session.id, 7, "edit.intent"),
            await events.seen(organization.id, session.id, 7, "edit.intent"),
            await events.seen(organization.id, session.id, 8, "edit.intent"),
        ]

    assert await in_unit(settings(organization), work) == [True, False, True]


async def test_a_session_and_its_log_lines_keep_their_place_and_surface(execution: Any, organization: Any) -> None:
    section = WorkPlace(organization.source_id, PartKind.SECTION, "Results / Grid load")
    session = dataclasses.replace(session_of(organization), place=section, surface="claude-cowork")
    nowhere = dataclasses.replace(session_of(organization), place=None, surface=None)
    log = SqlSessionLog()

    async def work() -> tuple[Any, ...]:
        await sessions.add(session)
        await sessions.add(nowhere)
        line = SessionLogLine(
            organization.id,
            uuid.uuid4(),
            organization.project_id,
            await stored(organization, "outcome", "drafted the results"),
            T0,
            session_id=session.id,
            place=section,
        )
        await log.add(line)
        moved = await sessions.get(organization.id, session.id)
        assert moved is not None
        moved.place = WorkPlace(None, PartKind.DATASET, "grid.load")  # save moves the version on
        await sessions.save(moved)
        page = await log.list(organization.id, PageRequest(limit=5), project_id=organization.project_id)
        return (
            await sessions.get(organization.id, nowhere.id),
            await sessions.get(organization.id, session.id),
            [item.place for item in page.items if item.id == line.id],
        )

    plain, moved, places = await in_unit(settings(organization), work)
    assert (plain.place, plain.surface) == (None, None)
    assert (moved.place, moved.surface) == (WorkPlace(None, PartKind.DATASET, "grid.load"), "claude-cowork")
    assert places == [section]


async def test_a_runs_plan_and_a_steps_team_accountable_consulted_and_informed_are_saved_as_their_difference(
    baton: Any, execution: Any, organization: Any
) -> None:
    session = session_of(organization)
    ana, team, agent = organization.member_id, organization.team_id, organization.agent_id
    plan_id = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO plans (org_id, id, human_id, kind, project_id, title, state, body_sha256, owner_member_id) "
            "VALUES ($1, $2, $3, 'plan', $4, 'Grid study', 'draft', sha256('plan'::bytea), $5)",
            organization.id,
            plan_id,
            f"P-{plan_id.hex[:12]}",
            organization.project_id,
            ana,
        )

    async def add() -> ProgressRun:
        await sessions.add(session)
        run = await run_with_steps(organization, session)
        run.plan_id = plan_id  # the run belongs to the plan (R26.9)
        review = run.steps[2]
        review.assignee_team_id, review.accountable_member_id = team, ana
        review.consulted = frozenset({Holder.person(ana), Holder.agent(agent, person=ana)})
        review.informed = frozenset({Holder.team(team)})
        await runs.add(run)
        return run

    run = await in_unit(settings(organization), add)
    assert await in_unit(settings(organization), lambda: runs.get(organization.id, run.id)) == run

    review = run.steps[2]
    review.consulted = frozenset({Holder.agent(agent, person=ana)})  # Ana leaves the consulted
    review.informed = frozenset({Holder.team(team), Holder.person(ana)})  # and joins the informed
    based_on = run.revision
    review.version += 1
    async with baton.connect() as connection:
        before = await connection.fetch(
            "SELECT role, holder_id, sys_from_txn FROM baton.run_step_roles WHERE org_id = $1 AND step_id = $2",
            organization.id,
            review.id,
        )
    await in_unit(settings(organization), lambda: runs.save(run, based_on))
    reloaded = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    assert reloaded == run
    async with baton.connect() as connection:
        after = await connection.fetch(
            "SELECT role, holder_id, sys_from_txn, created_by_member_id FROM baton.run_step_roles "
            "WHERE org_id = $1 AND step_id = $2",
            organization.id,
            review.id,
        )
        removed = await connection.fetchval(
            "SELECT count(*) FROM baton.run_step_roles_history WHERE org_id = $1 AND step_id = $2 "
            "AND role = 'consulted' AND holder_id = $3",
            organization.id,
            review.id,
            ana,
        )
    kept = {(row["role"], row["holder_id"]): row["sys_from_txn"] for row in before}
    rows = {(row["role"], row["holder_id"]): row for row in after}
    assert set(rows) == {("consulted", agent), ("informed", team), ("informed", ana)}
    # unchanged roles keep their version; the new one is Ana's, the acting member's; the removed one is history
    assert rows[("consulted", agent)]["sys_from_txn"] == kept[("consulted", agent)]
    assert rows[("informed", team)]["sys_from_txn"] == kept[("informed", team)]
    assert rows[("informed", ana)]["created_by_member_id"] == ana
    assert removed == 1


async def test_the_live_sessions_of_several_members_come_in_one_read_by_start_time(
    baton: Any, execution: Any, organization: Any
) -> None:
    bea = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Bea')",
            organization.id,
            bea,
        )
    later = session_of(organization, started=T0 + dt.timedelta(hours=1))
    earlier = session_of(organization, started=T0)
    stale = dataclasses.replace(session_of(organization, started=T0 + dt.timedelta(hours=2)), state=SessionState.STALE)
    ended = dataclasses.replace(session_of(organization), state=SessionState.ENDED, ended_at=T0)

    async def add() -> None:
        for session in (later, earlier, stale, ended):
            await sessions.add(session)

    await in_unit(settings(organization), add)
    found = await in_unit(
        settings(organization), lambda: sessions.live_of_members(organization.id, [organization.member_id, bea])
    )
    assert list(found) == [organization.member_id]  # Bea has none, so she is absent
    assert [session.id for session in found[organization.member_id]] == [earlier.id, later.id, stale.id]
    assert await in_unit(settings(organization), lambda: sessions.live_of_members(organization.id, [])) == {}


async def test_running_steps_of_people_and_agents_and_a_plans_runs_come_in_one_read_each(
    baton: Any, execution: Any, organization: Any
) -> None:
    ana, agent = organization.member_id, organization.agent_id
    plan_id = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO plans (org_id, id, human_id, kind, project_id, title, state, body_sha256, owner_member_id) "
            "VALUES ($1, $2, $3, 'plan', $4, 'Field survey', 'draft', sha256('plan'::bytea), $5)",
            organization.id,
            plan_id,
            f"P-{plan_id.hex[:12]}",
            organization.project_id,
            ana,
        )
    first_session, second_session = session_of(organization), session_of(organization)

    async def add() -> tuple[ProgressRun, ProgressRun]:
        made = []
        for session, started in ((second_session, T0 + dt.timedelta(hours=1)), (first_session, T0)):
            await sessions.add(session)
            run = await run_with_steps(organization, session)
            run.plan_id, run.started_at = plan_id, started
            design, build, review = run.steps
            design.state, design.assignee_member_id = StepState.RUNNING, ana
            build.assignee_member_id = ana  # done: not running
            review.state, review.assignee_agent_id = StepState.RUNNING, agent
            await runs.add(run)
            made.append(run)
        return made[0], made[1]

    late, early = await in_unit(settings(organization), add)
    by_person = await in_unit(
        settings(organization), lambda: runs.running_steps_of(organization.id, member_ids=[ana], agent_ids=[])
    )
    by_both = await in_unit(
        settings(organization), lambda: runs.running_steps_of(organization.id, member_ids=[ana], agent_ids=[agent])
    )
    designs = sorted(run.steps[0].id for run in (late, early))
    assert by_person == [(step, ana, None) for step in designs]  # the done build step is not running
    assert {row[0] for row in by_both} == {step.id for run in (late, early) for step in (run.steps[0], run.steps[2])}
    assert [row[0] for row in by_both] == sorted(row[0] for row in by_both)
    nobody = await in_unit(
        settings(organization), lambda: runs.running_steps_of(organization.id, member_ids=[], agent_ids=[])
    )
    assert nobody == []
    of_plan = await in_unit(settings(organization), lambda: runs.runs_of_plan(organization.id, plan_id))
    assert [run.id for run in of_plan] == [early.id, late.id]  # by start time
    assert [len(run.steps) for run in of_plan] == [3, 3]


async def test_the_agents_at_work_in_projects_ran_a_session_or_hold_an_open_step_of_their_runs(
    baton: Any, execution: Any, organization: Any
) -> None:
    """Whom a team's page lists (R46.9, D530), in one read: Claude Cowork ran a session in the project and Codex
    holds its running step; Claude Code on ana-studio ran only in another project, where a fourth agent holds a
    step; the agent of the done step is not at work in it. An agent is one per person, host kind and device (the
    full key of revision 0063), so each of Ana's five agents runs on a device of its own."""
    cowork, codex, studio, finished, idle = (uuid.uuid4() for _ in range(5))
    elsewhere = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        for agent, label in ((cowork, "cowork"), (codex, "codex"), (studio, "studio"), (finished, "done"), (idle, "")):
            device = uuid.uuid4()
            await connection.execute(
                "INSERT INTO devices (org_id, id, member_id, kind, name, platform) "
                "VALUES ($1, $2, $3, 'local', $4, 'macos')",
                organization.id,
                device,
                organization.member_id,
                f"ana-{label or 'idle'}",
            )
            await connection.execute(
                "INSERT INTO agents (org_id, id, member_id, host_kind, label, device_id) "
                "VALUES ($1, $2, $3, 'codex', $4, $5)",
                organization.id,
                agent,
                organization.member_id,
                label,
                device,
            )
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Ledger', $4)",
            organization.id,
            elsewhere,
            f"{organization.slug}/ledger",
            organization.team_id,
        )
    here = dataclasses.replace(session_of(organization), agent_id=cowork)
    there = dataclasses.replace(session_of(organization), agent_id=studio, project_id=elsewhere, source_id=None)

    async def add() -> None:
        await sessions.add(here)
        await sessions.add(there)
        run = await run_with_steps(organization, here)
        design, build, review = run.steps
        design.state, design.assignee_agent_id = StepState.RUNNING, codex
        build.assignee_agent_id = finished  # done: no open work
        review.state = StepState.PENDING
        await runs.add(run)
        ledger = await run_with_steps(organization, there)
        ledger.project_id = elsewhere
        ledger.steps[0].state, ledger.steps[0].assignee_agent_id = StepState.RUNNING, idle
        await runs.add(ledger)

    await in_unit(settings(organization), add)
    everyone = [cowork, codex, studio, finished, idle]
    found = await in_unit(
        settings(organization), lambda: runs.agents_at_work(organization.id, everyone, [organization.project_id])
    )
    both = await in_unit(
        settings(organization),
        lambda: runs.agents_at_work(organization.id, everyone, [organization.project_id, elsewhere]),
    )
    assert found == {cowork, codex}
    assert both == {cowork, codex, studio, idle}
    assert await in_unit(settings(organization), lambda: runs.agents_at_work(organization.id, everyone, [])) == set()


async def as_of(baton: Any, org: Any, read: Any, *, position: int | None = None) -> Any:
    """``read`` in one ``REPEATABLE READ READ ONLY`` unit at ``position`` (the head when None)."""
    if position is None:
        position = await position_now(baton, org)

    async def snapshot() -> Any:
        async with unit_session() as session:
            moment = await positions.resolve(session, org.id, position)
        return await read(moment)

    return await in_unit(settings(org), snapshot, snapshot=True)


async def position_now(baton: Any, org: Any) -> int:
    async with baton.connect() as connection:
        return int(
            await connection.fetchval("SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", org.id)
        )


async def test_a_plans_runs_read_as_of_a_position_with_their_steps_roles_and_approvals_then(
    baton: Any, execution: Any, organization: Any
) -> None:
    ana, team = organization.member_id, organization.team_id
    plan_id = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO plans (org_id, id, human_id, kind, project_id, title, state, body_sha256, owner_member_id) "
            "VALUES ($1, $2, $3, 'plan', $4, 'Field survey', 'draft', sha256('plan'::bytea), $5)",
            organization.id,
            plan_id,
            f"P-{plan_id.hex[:12]}",
            organization.project_id,
            ana,
        )
    session, later_session = session_of(organization), session_of(organization)
    decisions = SqlDecisions()

    async def add() -> tuple[ProgressRun, Decision]:
        await sessions.add(session)
        run = await run_with_steps(organization, session)
        run.plan_id = plan_id
        run.steps[2].informed = frozenset({Holder.team(team)})
        await runs.add(run)
        decision = Decision(
            organization.id,
            uuid.uuid4(),
            await stored(organization, "question", "Publish the survey?"),
            (("A", "Publish"), ("B", "Wait")),
            "A",
            RunMode.AUTO,
            T0,
            run_id=run.id,
            approves_step_ids=(run.steps[2].id,),
        )
        await decisions.add(decision)
        return run, decision

    run, decision = await in_unit(settings(organization), add)
    then = await as_of(baton, organization, lambda moment: runs.runs_of_plan(organization.id, plan_id, moment=moment))
    position = await position_now(baton, organization)

    async def change() -> None:
        review = run.steps[2]
        based_on = run.revision
        review.state, review.informed, review.depends_on = StepState.RUNNING, frozenset(), (1,)
        review.version += 1
        await runs.save(run, based_on)
        decision.state, decision.chosen, decision.version = DecisionState.TAKEN, "A", 2
        await decisions.save(decision, 1)
        await sessions.add(later_session)
        later = await run_with_steps(organization, later_session)
        later.plan_id, later.started_at = plan_id, T0 + dt.timedelta(hours=1)
        await runs.add(later)

    await in_unit(settings(organization), change)
    past = await as_of(
        baton,
        organization,
        lambda moment: runs.runs_of_plan(organization.id, plan_id, moment=moment),
        position=position,
    )
    now = await as_of(baton, organization, lambda moment: runs.runs_of_plan(organization.id, plan_id, moment=moment))
    current = await in_unit(settings(organization), lambda: runs.runs_of_plan(organization.id, plan_id))
    assert past == then
    assert [one.id for one in past] == [run.id]  # the later run did not exist then
    review = past[0].steps[2]
    assert (review.state, review.informed, review.depends_on, review.version) == (
        StepState.PENDING,
        frozenset({Holder.team(team)}),
        (1, 2),
        1,
    )
    assert (review.needs_approval, review.approved) == (True, False)  # the decision was not taken then
    assert now == current
    assert [(one.steps[2].state, one.steps[2].approved) for one in now][:1] == [(StepState.RUNNING, True)]


async def test_the_live_runs_with_an_open_step_of_a_person_or_their_agents_are_read_in_one_query(
    baton: Any, execution: Any, organization: Any
) -> None:
    ana, agent = organization.member_id, organization.agent_id
    elsewhere = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Desk research', $4)",
            organization.id,
            elsewhere,
            f"{organization.slug}/desk",
            organization.team_id,
        )

    async def add() -> list[ProgressRun]:
        made = []
        for number, (state, project) in enumerate(
            (
                (RunState.RUNNING, organization.project_id),  # a pending step of Ana's
                (RunState.BLOCKED, organization.project_id),  # a step only Ana's agent holds
                (RunState.DONE, organization.project_id),  # ended: nothing to hand over
                (RunState.RUNNING, elsewhere),  # in another project
                (RunState.RUNNING, organization.project_id),  # Ana's step is done
            )
        ):
            session = session_of(organization)
            await sessions.add(session)
            run = await run_with_steps(organization, session)
            run.id = uuid.UUID(int=number + 1, version=4)
            run.state, run.project_id = state, project
            if state is RunState.DONE:
                run.ended_at = T0
            design, build, review = run.steps
            if number == 1:
                review.assignee_agent_id = agent
            elif number == 4:
                design.state, design.assignee_member_id, design.evidence = StepState.DONE, ana, build.evidence
            else:
                design.assignee_member_id = ana
            await runs.add(run)
            made.append(run)
        return made

    made = await in_unit(settings(organization), add)

    def numbers(found: list[ProgressRun]) -> list[int]:
        return [run.id.int & 0xFF for run in found]

    here = await in_unit(
        settings(organization), lambda: runs.with_open_steps_of(organization.id, ana, [organization.project_id])
    )
    anywhere = await in_unit(settings(organization), lambda: runs.with_open_steps_of(organization.id, ana, None))
    nowhere = await in_unit(settings(organization), lambda: runs.with_open_steps_of(organization.id, ana, []))
    assert numbers(here) == [1, 2]  # by id, with their steps
    assert here[0] == made[0]
    assert numbers(anywhere) == [1, 2, 4]
    assert nowhere == []


async def test_the_latest_run_of_each_item_comes_with_its_steps_in_one_read(
    baton: Any, execution: Any, organization: Any
) -> None:
    survey, report, idle = [await work_item(baton, organization) for _ in range(3)]
    first_session, second_session, third_session = (session_of(organization) for _ in range(3))

    async def add() -> list[ProgressRun]:
        made = []
        for session, item_id, started in (
            (first_session, survey, T0),
            (second_session, survey, T0 + dt.timedelta(hours=2)),  # the survey's latest
            (third_session, report, T0 + dt.timedelta(hours=1)),
        ):
            await sessions.add(session)
            run = await run_with_steps(organization, session)
            run.item_id, run.started_at = item_id, started
            await runs.add(run)
            made.append(run)
        return made

    _, latest_survey, latest_report = await in_unit(settings(organization), add)
    found = await in_unit(
        settings(organization), lambda: runs.latest_runs_of_items(organization.id, [survey, report, idle])
    )
    assert {item: run.id for item, run in found.items()} == {survey: latest_survey.id, report: latest_report.id}
    assert [step.name for step in found[survey].steps] == ["design", "build", "review"]
    assert await in_unit(settings(organization), lambda: runs.latest_runs_of_items(organization.id, [])) == {}
