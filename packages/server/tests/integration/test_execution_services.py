"""Execution's services on PostgreSQL 17 with row-level security: the Database engineer's repositories, the
journal's text store and the database clock, the other contexts as in-memory gateways.

What the unit tests cannot show: every record that keeps a free text references it by its stored id (a status, a
log line's outcome, a goal, a step's evidence, a question, a message), the session's end writes its log line, a run
and its steps read back as they were left, and the session timers find a quiet session through the sweeper's query.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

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
from baton_server.execution.application.assignments import AssigneeSpec, RoleChange, StepAssignments
from baton_server.execution.application.ports import SessionProject
from baton_server.execution.application.runs import RunService
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.execution.domain.sessions import EndReason, SessionState
from baton_server.execution.domain.work import RunMode, RunState, Step, StepState
from baton_server.identity.domain.devices import Agent
from baton_server.identity.domain.organization import Organization as OrganizationRecord
from baton_server.identity.domain.tokens import TokenKind
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.journal.application.ports import EntryQuery
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.unit.execution.fakes import Coordination, Identity, Inbox, Items, Ledger, Projects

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
    JournalRepository,
    ChainRepository,
    TextRepository,
)


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=4) as started:
        yield started


@dataclasses.dataclass
class Services:
    org: Any
    identity: Identity
    ledger: Ledger
    sessions: SessionService
    runs: RunService
    assignments: StepAssignments
    projects: Projects
    journal: Journal
    clock: PostgresDatabaseClock

    def settings(self) -> TransactionSettings:
        return TransactionSettings(self.org.id, self.org.member_id, "execution-services")

    async def unit(self, work: Any) -> Any:
        return await in_unit(self.settings(), work)


def services_for(org: Any) -> Services:
    clock = PostgresDatabaseClock()
    texts = TextRepository()
    journal = Journal(JournalRepository(), clock, reader=ChainRepository(), texts=texts, text_writer=texts)
    organization, _ = OrganizationRecord.found(
        org_id=org.id, slug=org.slug, name="Test organization", default_team_id=org.team_id, now=dt.datetime.now(dt.UTC)
    )
    identity = Identity(organization, lambda: dt.datetime.now(dt.UTC))
    identity.known_agents[(org.member_id, "claude-code", "")] = Agent(
        org_id=org.id,
        id=org.agent_id,
        host_kind="claude-code",
        label="",
        created_at=dt.datetime.now(dt.UTC),
        member_id=org.member_id,
    )
    ledger = Ledger()
    project = SessionProject(org.project_id, org.source_id, f"{org.slug}/repo", dt.timedelta(minutes=10))
    projects = Projects(project)
    sessions = SessionService(
        SqlSessions(),
        SqlLanes(),
        SqlActivities(),
        SqlRuns(),
        SqlStatusBlocks(),
        SqlSessionLog(),
        SqlNotices(),
        projects,
        identity,
        Coordination(),
        ledger,
        journal,
        clock,
    )
    assignments = StepAssignments(identity, projects, SqlSessions(), SqlLanes())
    runs = RunService(
        sessions,
        SqlActivities(),
        SqlRuns(),
        SqlDecisions(),
        SqlRunMessages(),
        Items(),
        ledger,
        Inbox(),
        journal,
        clock,
        assignments,
        projects,
    )
    return Services(org, identity, ledger, sessions, runs, assignments, projects, journal, clock)


def device_principal(org: Any, session_id: uuid.UUID | None = None) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK, Scope.LEDGER}),
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=org.member_id,
        device_id=org.device_id,
        session_id=session_id,
        token_kind=(TokenKind.SESSION if session_id else TokenKind.DEVICE).value,
        org_role=OrgRole.ADMIN,
    )


async def started(services: Services) -> uuid.UUID:
    request = SessionStartRequest(
        host_kind="claude-code", host_session_id=uuid.uuid4().hex, remote="github.com/x/repo", branch="main"
    )
    return (await services.unit(lambda: services.sessions.start(device_principal(services.org), request))).session.id


async def test_a_session_posts_its_status_and_ends_with_its_log_line_and_commits(
    context: ApplicationContext, organization: Any
) -> None:
    services = services_for(organization)
    session_id = await started(services)
    principal = device_principal(organization, session_id)
    status = "- **Done:** refund rounding fixed\n- **Check:** ✓ 12 tests"
    await services.unit(lambda: services.sessions.post_status(principal, session_id, status))
    services.ledger.commits[session_id] = ["a" * 40]
    await services.unit(lambda: services.sessions.end(principal, session_id, reason=EndReason.HOST_END))

    async def read() -> tuple[Any, Any, Any]:
        session = await SqlSessions().get(organization.id, session_id)
        latest = await SqlStatusBlocks().latest(organization.id, [session_id])
        lines = await SqlSessionLog().list(
            organization.id, PageRequest.of(10, None), project_id=organization.project_id
        )
        return session, latest, lines

    session, latest, lines = await services.unit(read)
    assert session.state is SessionState.ENDED
    assert latest[session_id].text.text == status
    (line,) = lines.items
    assert (line.outcome.text, line.session_id, line.commits) == ("refund rounding fixed", session_id, ("a" * 40,))


async def test_a_run_and_its_steps_evidence_decision_and_message_read_back_as_left(
    context: ApplicationContext, organization: Any
) -> None:
    services = services_for(organization)
    session_id = await started(services)
    principal = device_principal(organization, session_id)

    async def work() -> uuid.UUID:
        run = await services.runs.start_run(
            principal,
            goal="ship refunds",
            mode=RunMode.AUTO,
            kind_of_work="backend",
            estimate_minutes=30,
            project_id=None,
            session_id=None,
            steps=[Step(uuid.uuid4(), 0, "api", estimate_minutes=20)],
        )
        step_id = run.steps[0].id
        await services.runs.transition_step(principal, run.id, step_id, "start")
        await services.runs.transition_step(principal, run.id, step_id, "close", glyph="✓", text="12 tests pass")
        await services.runs.open_decision(
            principal,
            question="Ship the api?",
            options=[("A", "Yes"), ("B", "Not yet")],
            recommended="A",
            mode=None,
            run_id=run.id,
            project_id=None,
            addressee_member_id=None,
        )
        await services.runs.send_message(principal, run.id, kind="notice", text="api is done")
        await services.runs.end_run(principal, run.id, reason=None, base_version=None)
        return run.id

    run_id = await services.unit(work)

    async def read() -> tuple[Any, Any, Any]:
        run = await SqlRuns().get(organization.id, run_id)
        decisions = await SqlDecisions().list(organization.id, PageRequest.of(10, None), run_id=run_id)
        messages = await SqlRunMessages().of_run(organization.id, run_id, PageRequest.of(10, None))
        return run, decisions, messages

    run, decisions, messages = await services.unit(read)
    assert (run.state, run.goal.text) == (RunState.DONE, "ship refunds")
    (step,) = run.steps
    assert step.state is StepState.DONE
    assert step.evidence is not None
    assert (step.evidence.glyph, step.evidence.text.text if step.evidence.text else None) == ("✓", "12 tests pass")
    (decision,) = decisions.items
    assert (decision.question.text, decision.chosen, decision.automatic) == ("Ship the api?", "A", True)
    (message,) = messages.items
    assert message.text.text == "api is done"


async def test_a_steps_roles_change_through_the_rule_and_read_back_with_their_journal_entries(
    context: ApplicationContext, organization: Any
) -> None:
    """assignStep on PostgreSQL: the responsible team, the accountable, the consulted rows of run_step_roles and the
    step.assigned and step.roles_changed entries, in one unit (ADR 0044)."""
    services = services_for(organization)
    services.identity.names[organization.member_id] = "Ana"
    services.identity.teams[organization.team_id] = {organization.member_id}
    services.identity.team_titles[organization.team_id] = "Core"
    session_id = await started(services)
    principal = device_principal(organization, session_id)

    async def work() -> tuple[uuid.UUID, uuid.UUID]:
        run = await services.runs.start_run(
            principal,
            goal="market brief",
            mode=RunMode.AUTO,
            kind_of_work=None,
            estimate_minutes=None,
            project_id=None,
            session_id=None,
            steps=[Step(uuid.uuid4(), 0, "desk research")],
        )
        step_id = run.steps[0].id
        team = AssigneeSpec(team_id=organization.team_id)
        change = RoleChange(responsible=team, consulted_add=(team,))
        await services.runs.assign_step(principal, run.id, step_id, change, base_version=None)
        return run.id, step_id

    run_id, step_id = await services.unit(work)

    async def read() -> tuple[Any, list[Any]]:
        run = await SqlRuns().get(organization.id, run_id)
        entries = await ChainRepository().entries(
            organization.id, EntryQuery(subject_type="step", subject_id=str(step_id)), PageRequest.of(10, None)
        )
        return run, list(entries.items)

    run, entries = await services.unit(read)
    (step,) = run.steps
    assert (step.assignee_team_id, step.assignee_member_id, step.accountable_member_id) == (
        organization.team_id,
        None,
        organization.member_id,
    )
    assert step.consulted == frozenset({Holder.team(organization.team_id)})
    types = sorted(entry.type for entry in entries)
    assert "step.assigned" in types
    assert "step.roles_changed" in types
    (assigned,) = [entry for entry in entries if entry.type == "step.assigned"]
    assert (assigned.payload["to_team"], assigned.payload["via"]) == (str(organization.team_id), "assign")


async def test_the_sweeper_finds_a_quiet_session_and_makes_it_stale(
    context: ApplicationContext, organization: Any
) -> None:
    services = services_for(organization)
    session_id = await started(services)

    async def quiet() -> None:
        session = await SqlSessions().get(organization.id, session_id)
        assert session is not None
        session.last_heartbeat_at -= dt.timedelta(minutes=5)
        session.last_activity_at -= dt.timedelta(minutes=5)
        await SqlSessions().save(session)

    await services.unit(quiet)
    with_resolver = TransactionSettings.resolver("session-sweep")
    due = await in_unit(with_resolver, lambda: services.sessions.due_organizations())
    assert organization.id in due
    assert await services.unit(lambda: services.sessions.sweep(organization.id)) == 1

    async def state() -> SessionState:
        session = await SqlSessions().get(organization.id, session_id)
        assert session is not None
        return session.state

    assert await services.unit(state) is SessionState.STALE
