"""Ports of the execution context (layout.md: ``SessionRepository`` with the heartbeat as one update, lanes,
activities, runs with their steps, decisions, messages, status blocks, the session log, notices, client events)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from baton_server.execution.domain.sessions import Lane, Session, SessionLogLine, SessionState, StatusBlock
from baton_server.execution.domain.work import Activity, Decision, Notice, ProgressRun, RunMessage
from baton_server.identity.application.api import Agent, Organization, TokenSecret
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal


@dataclass(frozen=True, slots=True)
class SessionFilter:
    project_id: uuid.UUID | None = None
    member_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    states: tuple[SessionState, ...] = (SessionState.ACTIVE, SessionState.IDLE, SessionState.STALE)
    ended_since: dt.datetime | None = None


class SessionRepository(Protocol):
    async def get(self, org_id: uuid.UUID, session_id: uuid.UUID) -> Session | None: ...
    async def find_live(
        self, org_id: uuid.UUID, device_id: uuid.UUID | None, host_kind: str, host_session_id: str
    ) -> Session | None:
        """The live session of a host session on a device (unique while live)."""
        ...

    async def add(self, session: Session) -> None: ...
    async def save(self, session: Session) -> None: ...
    async def heartbeat(self, session: Session) -> None:
        """One update of ``last_heartbeat_at``, ``last_activity_at``, ``lease_end`` (never shrinking) and ``state``."""
        ...

    async def list(self, org_id: uuid.UUID, session_filter: SessionFilter, page: PageRequest) -> Page[Session]: ...
    async def due(self, org_id: uuid.UUID, at: dt.datetime, limit: int) -> list[uuid.UUID]:
        """Live sessions whose idle, stale or end timer may have run out (the sweeper)."""
        ...

    async def live_of_device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> list[uuid.UUID]: ...
    async def live_of_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[uuid.UUID]: ...
    async def claims_held(self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]: ...


class LaneRepository(Protocol):
    async def get(self, org_id: uuid.UUID, lane_id: uuid.UUID) -> Lane | None: ...
    async def find_live(self, org_id: uuid.UUID, session_id: uuid.UUID, host_agent_id: str) -> Lane | None: ...
    async def add(self, lane: Lane) -> None: ...
    async def save(self, lane: Lane) -> None: ...
    async def live_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Lane]: ...


class ActivityRepository(Protocol):
    async def get(self, org_id: uuid.UUID, activity_id: uuid.UUID) -> Activity | None: ...
    async def add(self, activity: Activity) -> None: ...
    async def save(self, activity: Activity) -> None: ...
    async def open_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Activity]: ...
    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        item_id: uuid.UUID | None = None,
        session_id: uuid.UUID | None = None,
    ) -> Page[Activity]: ...


class RunRepository(Protocol):
    async def get(self, org_id: uuid.UUID, run_id: uuid.UUID) -> ProgressRun | None:
        """The run with its steps."""
        ...

    async def live_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> ProgressRun | None: ...
    async def add(self, run: ProgressRun) -> None: ...
    async def save(self, run: ProgressRun, based_on: int) -> None:
        """Write the run and its steps; raise ``StaleVersion`` when the run moved since ``based_on``."""
        ...

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        session_id: uuid.UUID | None = None,
        member_id: uuid.UUID | None = None,
    ) -> Page[ProgressRun]: ...


class DecisionRepository(Protocol):
    async def get(self, org_id: uuid.UUID, decision_id: uuid.UUID) -> Decision | None: ...
    async def add(self, decision: Decision) -> None: ...
    async def save(self, decision: Decision, based_on: int) -> None: ...
    async def waiting_of_run(self, org_id: uuid.UUID, run_id: uuid.UUID) -> int: ...
    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        run_id: uuid.UUID | None = None,
        addressee_member_id: uuid.UUID | None = None,
    ) -> Page[Decision]: ...


class MessageRepository(Protocol):
    async def get(self, org_id: uuid.UUID, message_id: uuid.UUID) -> RunMessage | None: ...
    async def add(self, message: RunMessage) -> None: ...
    async def save(self, message: RunMessage) -> None: ...
    async def of_run(self, org_id: uuid.UUID, run_id: uuid.UUID, page: PageRequest) -> Page[RunMessage]: ...


class StatusRepository(Protocol):
    async def add(self, block: StatusBlock) -> None: ...
    async def latest(self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, StatusBlock]: ...


class SessionLogRepository(Protocol):
    async def add(self, line: SessionLogLine) -> None: ...
    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, project_id: uuid.UUID | None = None
    ) -> Page[SessionLogLine]: ...


class NoticeQueue(Protocol):
    async def add(self, notice: Notice) -> None: ...
    async def take(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int) -> list[Notice]:
        """Remove and return the session's pending notices, oldest first (each is delivered once)."""
        ...


class ClientEventLog(Protocol):
    async def seen(self, org_id: uuid.UUID, session_id: uuid.UUID, client_seq: int, kind: str) -> bool:
        """Record a client sequence; False when it was recorded before (replays are idempotent)."""
        ...


@dataclass(frozen=True, slots=True)
class SessionProject:
    """The project a session works in, resolved from its repository remote and path (R2.2, R2.4)."""

    project_id: uuid.UUID
    source_id: uuid.UUID
    key: str
    lease_time: dt.timedelta


class ProjectResolver(Protocol):
    """What execution needs of the portfolio, adapted from ``portfolio.application.api`` by the composition root."""

    async def resolve(self, org_id: uuid.UUID, remote_url: str | None, path: str | None) -> SessionProject | None: ...
    async def lease_time(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> dt.timedelta: ...


class IdentityGateway(Protocol):
    """What execution asks of identity (``identity.application.api.IdentityApi`` satisfies it)."""

    async def organization(self, org_id: uuid.UUID) -> Organization: ...
    async def resolve_agent(self, principal: Principal, *, host_kind: str, label: str = "") -> tuple[Agent, bool]: ...
    async def issue_session_token(
        self, principal: Principal, *, session_id: uuid.UUID, device_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> TokenSecret: ...
    async def end_session_tokens(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int: ...


class CoordinationGateway(Protocol):
    """What execution asks of coordination (``coordination.application.api.CoordinationApi`` satisfies it)."""

    async def end_session(
        self,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        reason: str,
        attribution: Attribution,
        first_batch: Callable[[dt.datetime], Awaitable[None]] | None = None,
    ) -> tuple[int, int]: ...
    async def renew_locks_on_branch(self, principal: Principal, *, project_id: uuid.UUID, branch: str) -> int: ...
