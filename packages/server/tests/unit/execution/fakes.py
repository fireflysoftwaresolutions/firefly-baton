"""In-memory execution ports and gateways for unit tests."""

from __future__ import annotations

import copy
import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Sequence

from baton_server.execution.application.ports import SessionFilter, SessionProject
from baton_server.execution.domain.sessions import Lane, Session, SessionLogLine, StatusBlock
from baton_server.execution.domain.work import (
    Activity,
    ActivityState,
    Decision,
    DecisionState,
    Notice,
    ProgressRun,
    RunMessage,
)
from baton_server.identity.application.api import Agent, Organization, TokenSecret
from baton_server.identity.domain.tokens import TokenKind, generate_token, new_token
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, Scope


class MemoryExecution:
    def __init__(self) -> None:
        self.sessions: dict[uuid.UUID, Session] = {}
        self.lanes: dict[uuid.UUID, Lane] = {}
        self.activities: dict[uuid.UUID, Activity] = {}
        self.runs: dict[uuid.UUID, ProgressRun] = {}
        self.decisions: dict[uuid.UUID, Decision] = {}
        self.messages: dict[uuid.UUID, RunMessage] = {}
        self.statuses: list[StatusBlock] = []
        self.log_lines: list[SessionLogLine] = []
        self.notices: list[Notice] = []
        self.heartbeats = 0


class Sessions:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, session_id: uuid.UUID | None) -> Session | None:
        found = self.state.sessions.get(session_id) if session_id else None
        return copy.copy(found) if found else None

    async def find_live(
        self, org_id: uuid.UUID, device_id: uuid.UUID | None, host_kind: str, host_session_id: str
    ) -> Session | None:
        for session in self.state.sessions.values():
            if (session.device_id, session.host_kind, session.host_session_id) == (
                device_id,
                host_kind,
                host_session_id,
            ) and session.live:
                return copy.copy(session)
        return None

    async def add(self, session: Session) -> None:
        self.state.sessions[session.id] = copy.copy(session)

    async def save(self, session: Session) -> None:
        self.state.sessions[session.id] = copy.copy(session)

    async def heartbeat(self, session: Session) -> None:
        self.state.heartbeats += 1
        await self.save(session)

    async def list(self, org_id: uuid.UUID, session_filter: SessionFilter, page: PageRequest) -> Page[Session]:
        return Page([s for s in self.state.sessions.values() if s.state in session_filter.states], None)

    async def due(self, org_id: uuid.UUID, at: dt.datetime, limit: int) -> list[uuid.UUID]:
        return [s.id for s in self.state.sessions.values() if s.live][:limit]

    async def live_of_device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> list[uuid.UUID]:
        return [s.id for s in self.state.sessions.values() if s.device_id == device_id and s.live]

    async def live_of_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[uuid.UUID]:
        return [s.id for s in self.state.sessions.values() if s.member_id == member_id and s.live]

    async def claims_held(self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
        return dict.fromkeys(session_ids, 0)


class Lanes:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, lane_id: uuid.UUID) -> Lane | None:
        return self.state.lanes.get(lane_id)

    async def find_live(self, org_id: uuid.UUID, session_id: uuid.UUID, host_agent_id: str) -> Lane | None:
        return next(
            (
                lane
                for lane in self.state.lanes.values()
                if lane.session_id == session_id and lane.host_agent_id == host_agent_id and lane.ended_at is None
            ),
            None,
        )

    async def add(self, lane: Lane) -> None:
        self.state.lanes[lane.id] = lane

    async def save(self, lane: Lane) -> None:
        self.state.lanes[lane.id] = lane

    async def live_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Lane]:
        return [lane for lane in self.state.lanes.values() if lane.session_id == session_id and lane.ended_at is None]


class Activities:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, activity_id: uuid.UUID) -> Activity | None:
        return self.state.activities.get(activity_id)

    async def add(self, activity: Activity) -> None:
        self.state.activities[activity.id] = activity

    async def save(self, activity: Activity) -> None:
        self.state.activities[activity.id] = activity

    async def open_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Activity]:
        return [
            a
            for a in self.state.activities.values()
            if a.session_id == session_id and a.state in (ActivityState.RUNNING, ActivityState.PAUSED)
        ]

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        item_id: uuid.UUID | None = None,
        session_id: uuid.UUID | None = None,
    ) -> Page[Activity]:
        return Page(list(self.state.activities.values()), None)


class Runs:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, run_id: uuid.UUID) -> ProgressRun | None:
        return self.state.runs.get(run_id)

    async def live_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> ProgressRun | None:
        return next((r for r in self.state.runs.values() if r.session_id == session_id and r.live), None)

    async def add(self, run: ProgressRun) -> None:
        self.state.runs[run.id] = run

    async def save(self, run: ProgressRun, based_on: int) -> None:
        self.state.runs[run.id] = run

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        session_id: uuid.UUID | None = None,
        member_id: uuid.UUID | None = None,
    ) -> Page[ProgressRun]:
        return Page(list(self.state.runs.values()), None)


class Decisions:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, decision_id: uuid.UUID) -> Decision | None:
        return self.state.decisions.get(decision_id)

    async def add(self, decision: Decision) -> None:
        self.state.decisions[decision.id] = decision

    async def save(self, decision: Decision, based_on: int) -> None:
        self.state.decisions[decision.id] = decision

    async def waiting_of_run(self, org_id: uuid.UUID, run_id: uuid.UUID) -> int:
        return sum(1 for d in self.state.decisions.values() if d.run_id == run_id and d.state is DecisionState.OPEN)

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        run_id: uuid.UUID | None = None,
        addressee_member_id: uuid.UUID | None = None,
    ) -> Page[Decision]:
        return Page(list(self.state.decisions.values()), None)


class Messages:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, message_id: uuid.UUID) -> RunMessage | None:
        return self.state.messages.get(message_id)

    async def add(self, message: RunMessage) -> None:
        self.state.messages[message.id] = message

    async def save(self, message: RunMessage) -> None:
        self.state.messages[message.id] = message

    async def of_run(self, org_id: uuid.UUID, run_id: uuid.UUID, page: PageRequest) -> Page[RunMessage]:
        return Page([m for m in self.state.messages.values() if m.run_id == run_id], None)


class Statuses:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def add(self, block: StatusBlock) -> None:
        self.state.statuses.append(block)

    async def latest(self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, StatusBlock]:
        return {block.session_id: block for block in self.state.statuses if block.session_id in session_ids}


class SessionLog:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def add(self, line: SessionLogLine) -> None:
        self.state.log_lines.append(line)

    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, project_id: uuid.UUID | None = None
    ) -> Page[SessionLogLine]:
        return Page(self.state.log_lines, None)


class Notices:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def add(self, notice: Notice) -> None:
        self.state.notices.append(notice)

    async def take(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int) -> list[Notice]:
        mine = [notice for notice in self.state.notices if notice.session_id == session_id][:limit]
        self.state.notices = [notice for notice in self.state.notices if notice not in mine]
        return mine


class Projects:
    def __init__(self, project: SessionProject | None) -> None:
        self.project = project

    async def resolve(self, org_id: uuid.UUID, remote_url: str | None, path: str | None) -> SessionProject | None:
        return self.project if remote_url else None

    async def lease_time(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> dt.timedelta:
        return dt.timedelta(minutes=10)


class Identity:
    def __init__(self, organization: Organization, now: Callable[[], dt.datetime]) -> None:
        self._organization = organization
        self._now = now
        self.agents: dict[tuple[uuid.UUID | None, str, str], Agent] = {}
        self.issued: list[TokenSecret] = []
        self.ended_tokens: list[uuid.UUID] = []

    async def organization(self, org_id: uuid.UUID) -> Organization:
        return self._organization

    async def resolve_agent(self, principal: Principal, *, host_kind: str, label: str = "") -> tuple[Agent, bool]:
        key = (principal.member_id, host_kind, label)
        if key in self.agents:
            return self.agents[key], False
        agent, _ = Agent.register(
            org_id=principal.org_id,
            agent_id=uuid.uuid4(),
            host_kind=host_kind,
            label=label,
            now=self._now(),
            member_id=principal.member_id,
        )
        self.agents[key] = agent
        return agent, True

    async def issue_session_token(
        self, principal: Principal, *, session_id: uuid.UUID, device_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> TokenSecret:
        secret = generate_token(TokenKind.SESSION)
        token = new_token(
            org_id=principal.org_id,
            token_id=uuid.uuid4(),
            secret=secret,
            scopes=principal.scopes - {Scope.ADMIN},
            now=self._now(),
            subject_member_id=principal.member_id,
            device_id=device_id,
            session_id=session_id,
        )
        issued = TokenSecret(token, secret.plaintext)
        self.issued.append(issued)
        return issued

    async def end_session_tokens(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int:
        self.ended_tokens.append(session_id)
        return 1


class Coordination:
    def __init__(self) -> None:
        self.ended: list[uuid.UUID] = []
        self.renewed: list[tuple[uuid.UUID, str]] = []

    async def end_session(
        self,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        reason: str,
        attribution: Attribution,
        first_batch: Callable[[dt.datetime], Awaitable[None]] | None = None,
    ) -> tuple[int, int]:
        self.ended.append(session_id)
        if first_batch is not None:
            await first_batch(dt.datetime(2026, 12, 21, 11, 0, tzinfo=dt.UTC))
        return 3, 1

    async def renew_locks_on_branch(self, principal: Principal, *, project_id: uuid.UUID, branch: str) -> int:
        self.renewed.append((project_id, branch))
        return 1
