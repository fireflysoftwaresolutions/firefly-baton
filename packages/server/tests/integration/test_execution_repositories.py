"""The execution context's repositories against its ports, in units of a started pyfly context, on the real schema:
sessions (and coordination's session leases), lanes, activities with their derived active time, runs with steps and
dependencies, decisions, run messages, status blocks, the session log, notices delivered once, and client events.
"""

from __future__ import annotations

import asyncio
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
    ClientEventLog,
    DecisionRepository,
    LaneRepository,
    MessageRepository,
    NoticeQueue,
    RunRepository,
    SessionFilter,
    SessionLogRepository,
    SessionRepository,
    StatusRepository,
)
from baton_server.execution.domain.sessions import (
    Lane,
    LaneOutcome,
    Liveness,
    Session,
    SessionLogLine,
    SessionState,
    StatusBlock,
)
from baton_server.execution.domain.work import (
    Activity,
    Decision,
    DecisionState,
    Evidence,
    Notice,
    ProgressRun,
    RunMessage,
    RunMode,
    Step,
    StepState,
)
from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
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
            LaneRepository,
            ActivityRepository,
            RunRepository,
            DecisionRepository,
            MessageRepository,
            StatusRepository,
            SessionLogRepository,
            NoticeQueue,
            ClientEventLog,
        )
    }
    assert bound == {
        SessionRepository: SqlSessions,
        SessionLeases: SqlSessions,
        LaneRepository: SqlLanes,
        ActivityRepository: SqlActivities,
        RunRepository: SqlRuns,
        DecisionRepository: SqlDecisions,
        MessageRepository: SqlRunMessages,
        StatusRepository: SqlStatusBlocks,
        SessionLogRepository: SqlSessionLog,
        NoticeQueue: SqlNotices,
        ClientEventLog: SqlClientEvents,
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
    assert lapsed.id in due
    assert fresh.id not in due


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


async def test_a_run_save_checks_its_version_and_rewrites_the_dependencies(execution: Any, organization: Any) -> None:
    session = session_of(organization)

    async def add() -> ProgressRun:
        await sessions.add(session)
        run = await run_with_steps(organization, session)
        await runs.add(run)
        return run

    run = await in_unit(settings(organization), add)
    run.steps[2].depends_on = (2,)
    run.steps.append(Step(uuid.uuid4(), 4, "release", depends_on=(3,)))
    run.version = 2
    await in_unit(settings(organization), lambda: runs.save(run, 1))
    reloaded = await in_unit(settings(organization), lambda: runs.get(organization.id, run.id))
    assert reloaded == run
    run.version = 3
    with pytest.raises(StaleVersion):
        await in_unit(settings(organization), lambda: runs.save(run, 1))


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
