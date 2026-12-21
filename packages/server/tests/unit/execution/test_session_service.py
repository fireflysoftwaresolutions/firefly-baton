"""Session use cases against in-memory ports: start and resume, ownership of handles, heartbeats, the end of a
session with its claims, activities, run, lanes and token, the timers and the reactions to identity facts."""

import datetime as dt
import uuid

import pytest

from baton_server.execution.application.api import subscribe
from baton_server.execution.application.ports import SessionProject
from baton_server.execution.application.runs import RunService
from baton_server.execution.application.sessions import SessionService, SessionStartRequest, StartedSession
from baton_server.execution.domain.sessions import EndReason, SessionState
from baton_server.execution.domain.work import ActivityState, RunMode, RunState
from baton_server.identity.domain.events import DeviceRevoked
from baton_server.identity.domain.organization import Organization
from baton_server.identity.domain.tokens import TokenKind
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, NotFound
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.execution.fakes import (
    Activities,
    Coordination,
    Decisions,
    Identity,
    Lanes,
    MemoryExecution,
    Messages,
    Notices,
    Projects,
    Runs,
    SessionLog,
    Sessions,
    Statuses,
)
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import START, FixedClock

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000beef")
DEVICE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000dede0")
PROJECT = SessionProject(uuid.uuid4(), uuid.uuid4(), "acme/payments", dt.timedelta(minutes=10))


def device_principal(member: uuid.UUID = ANA, device: uuid.UUID = DEVICE) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK}),
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=member,
        device_id=device,
        token_kind=TokenKind.DEVICE.value,
        org_role=OrgRole.MEMBER,
    )


def session_principal(session_id: uuid.UUID, member: uuid.UUID = ANA) -> Principal:
    base = device_principal(member)
    return Principal(
        org_id=ORG,
        kind=base.kind,
        scopes=base.scopes,
        trust=base.trust,
        surface=base.surface,
        member_id=member,
        device_id=DEVICE,
        session_id=session_id,
        token_kind=TokenKind.SESSION.value,
        org_role=OrgRole.MEMBER,
    )


class World:
    def __init__(self) -> None:
        self.clock = FixedClock()
        self.state = MemoryExecution()
        self.journal_store = MemoryJournal()
        journal = Journal(
            self.journal_store,
            self.clock,
            reader=self.journal_store,
            texts=self.journal_store,
            text_writer=self.journal_store,
        )
        organization, _ = Organization.found(
            org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=START
        )
        self.identity = Identity(organization, lambda: self.clock.current)
        self.coordination = Coordination()
        self.sessions = SessionService(
            Sessions(self.state),
            Lanes(self.state),
            Activities(self.state),
            Runs(self.state),
            Statuses(self.state),
            SessionLog(self.state),
            Notices(self.state),
            Projects(PROJECT),
            self.identity,
            self.coordination,
            journal,
            self.clock,
        )
        self.runs = RunService(
            self.sessions,
            Activities(self.state),
            Runs(self.state),
            Decisions(self.state),
            Messages(self.state),
            journal,
            self.clock,
        )
        self.facts = FactBus()
        subscribe(self.facts, self.sessions)

    def types(self) -> list[str]:
        return [entry.type for entries in self.journal_store.entries_by_chain.values() for entry in entries]

    async def start(self, host_session_id: str = "host-1") -> StartedSession:
        request = SessionStartRequest(
            host_kind="claude-code", host_session_id=host_session_id, remote="github.com/acme/payments", branch="main"
        )
        return await self.sessions.start(device_principal(), request)


async def test_a_session_starts_in_the_project_with_a_token_shown_once() -> None:
    world = World()
    started = await world.start()
    assert not started.resumed
    assert started.session.project_id == PROJECT.project_id
    assert started.session.lease_end == START + dt.timedelta(minutes=10)
    assert started.token is not None
    assert started.token.token.session_id == started.session.id
    assert world.types() == ["session.started"]


async def test_the_same_host_session_resumes_and_gets_a_new_token() -> None:
    world = World()
    first = await world.start()
    world.clock.advance(minutes=3)
    again = await world.start()
    assert again.resumed
    assert again.session.id == first.session.id
    assert len(world.identity.issued) == 2
    assert world.types()[-1] == "session.resumed"


async def test_a_session_token_cannot_start_another_session() -> None:
    world = World()
    first = await world.start()
    with pytest.raises(Forbidden):
        await world.sessions.start(session_principal(first.session.id), SessionStartRequest(host_kind="codex"))


async def test_handles_belong_to_their_session_or_device_only() -> None:
    world = World()
    mine = (await world.start()).session
    assert (await world.sessions.own(session_principal(mine.id), mine.id)).id == mine.id
    assert (await world.sessions.own(device_principal(), mine.id)).id == mine.id
    with pytest.raises(NotFound):
        await world.sessions.own(device_principal(BEN, uuid.uuid4()), mine.id)
    with pytest.raises(NotFound):
        await world.sessions.own(session_principal(uuid.uuid4(), BEN), mine.id)


async def test_a_heartbeat_is_one_update_and_a_branch_change_is_journaled() -> None:
    world = World()
    session = (await world.start()).session
    world.clock.advance(minutes=4)
    beat = await world.sessions.heartbeat(session_principal(session.id), session.id, activity=False, branch="feat/x")
    assert beat.lease_end == START + dt.timedelta(minutes=14)
    assert world.state.heartbeats == 1
    assert world.types()[-1] == "session.branch_changed"
    assert await world.sessions.renew_locks(session_principal(session.id), beat) == 1
    assert world.coordination.renewed == [(PROJECT.project_id, "feat/x")]


async def test_ending_a_session_ends_its_claims_activities_run_lanes_and_token() -> None:
    world = World()
    session = (await world.start()).session
    principal = session_principal(session.id)
    activity = await world.runs.start_activity(
        principal, item_id=uuid.uuid4(), title="refunds", project_id=PROJECT.project_id
    )
    run = await world.runs.start_run(
        principal,
        goal="ship refunds",
        mode=RunMode.AUTO,
        kind_of_work=None,
        estimate_minutes=30,
        project_id=PROJECT.project_id,
        session_id=None,
    )
    await world.sessions.start_lane(principal, session.id, label="reviewer", host_agent_id="agent-7")
    ended = await world.sessions.end(principal, session.id, reason=EndReason.HOST_END)
    assert ended.state is SessionState.ENDED
    assert world.coordination.ended == [session.id]
    assert world.state.sessions[session.id].ended_at == dt.datetime(2026, 12, 21, 11, 0, tzinfo=dt.UTC)
    assert world.state.activities[activity.id].state is ActivityState.ABANDONED
    assert world.state.runs[run.id].state is RunState.ORPHANED
    assert all(lane.outcome is not None for lane in world.state.lanes.values())
    assert world.identity.ended_tokens == [session.id]
    final = next(
        e for entries in world.journal_store.entries_by_chain.values() for e in entries if e.type == "session.ended"
    )
    assert final.payload["claims_released"] == 3
    assert final.payload["waiting_removed"] == 1
    assert final.payload["activities_abandoned"] == 1
    assert final.payload["run_orphaned"] == str(run.id)


async def test_an_admin_ends_another_session_only_with_a_reason() -> None:
    world = World()
    session = (await world.start()).session
    admin = Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=BEN,
        org_role=OrgRole.ADMIN,
    )
    with pytest.raises(Exception, match="reason"):
        await world.sessions.end(admin, session.id, reason=EndReason.ADMIN, admin_reason="short")
    await world.sessions.end(
        admin, session.id, reason=EndReason.ADMIN, admin_reason="left the laptop running overnight"
    )
    assert world.state.sessions[session.id].state is SessionState.ENDED


async def test_the_timers_make_a_quiet_session_stale_then_end_it() -> None:
    world = World()
    session = (await world.start()).session
    world.clock.advance(seconds=91)
    assert await world.sessions.sweep(ORG) == 1
    assert world.state.sessions[session.id].state is SessionState.STALE
    world.clock.advance(minutes=60)
    assert await world.sessions.sweep(ORG) == 1
    assert world.state.sessions[session.id].state is SessionState.ENDED
    assert world.state.sessions[session.id].end_reason is EndReason.STALE_TIMEOUT


async def test_a_revoked_device_ends_its_sessions() -> None:
    world = World()
    session = (await world.start()).session
    await world.facts.publish(DeviceRevoked(ORG, DEVICE, lost=True))
    assert world.state.sessions[session.id].end_reason is EndReason.DEVICE_LOST


async def test_notices_are_delivered_once() -> None:
    world = World()
    session = (await world.start()).session
    await world.sessions.add_notice(
        ORG, session.id, "granted_from_queue", "baton: your waiting claim was granted from the queue"
    )
    assert [notice.kind for notice in await world.sessions.take_notices(ORG, session.id)] == ["granted_from_queue"]
    assert await world.sessions.take_notices(ORG, session.id) == []


async def test_one_live_run_per_session_and_guided_decisions_wait() -> None:
    world = World()
    session = (await world.start()).session
    principal = session_principal(session.id)
    run = await world.runs.start_run(
        principal,
        goal="ship",
        mode=RunMode.GUIDED,
        kind_of_work=None,
        estimate_minutes=None,
        project_id=None,
        session_id=None,
    )
    with pytest.raises(Exception, match="already has a live run"):
        await world.runs.start_run(
            principal,
            goal="again",
            mode=RunMode.AUTO,
            kind_of_work=None,
            estimate_minutes=None,
            project_id=None,
            session_id=None,
        )
    decision = await world.runs.open_decision(
        principal,
        question="Empty lines?",
        options=[("A", "Skip"), ("B", "Keep")],
        recommended="A",
        mode=None,
        run_id=run.id,
        project_id=None,
        addressee_member_id=None,
    )
    assert decision.waiting
    assert decision.addressee_member_id == ANA
    with pytest.raises(Exception, match="end it with a reason"):
        await world.runs.end_run(principal, run.id, reason=None, base_version=None, active_minutes=1)
    await world.runs.decide(principal, decision.id, "A")
    ended = await world.runs.end_run(principal, run.id, reason=None, base_version=None, active_minutes=1)
    assert ended.state is RunState.DONE
