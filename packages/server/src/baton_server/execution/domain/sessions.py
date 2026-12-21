"""Sessions, lanes, status blocks and the session log (ADR 0005, ADR 0017, R1.4, R27).

A session is one agent on one device for one member, in one project or none. Its lease end is the database time a
heartbeat or a call last pushed out; session-bound claims run out with it. Timers (idle, stale, ended) are driven
by the sweeper; heartbeats only move a session back to active when they carry activity.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from enum import StrEnum

from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField

STALE_AFTER_HEARTBEAT = dt.timedelta(seconds=90)
STATUS_LIMIT = 2000
LOG_OUTCOME_LIMIT = 500


class SessionState(StrEnum):
    ACTIVE = "active"
    IDLE = "idle"
    STALE = "stale"
    ENDED = "ended"


class Liveness(StrEnum):
    HEARTBEAT = "heartbeat"
    CALLS = "calls"


class EndReason(StrEnum):
    HOST_END = "host_end"
    CLI = "cli"
    ADMIN = "admin"
    STALE_TIMEOUT = "stale_timeout"
    TOKEN_REVOKED = "token_revoked"  # noqa: S105 (an end reason)
    DEVICE_LOST = "device_lost"
    MEMBER_REMOVED = "member_removed"
    CONSOLE_LOGOUT = "console_logout"


@dataclass(frozen=True, slots=True)
class SessionTimers:
    """The organization's timers and the project's lease time (R8.1, overview "Identity and access")."""

    lease_time: dt.timedelta = dt.timedelta(minutes=10)
    idle_after: dt.timedelta = dt.timedelta(minutes=15)
    stale_end: dt.timedelta = dt.timedelta(minutes=60)


@dataclass(slots=True)
class Session:
    org_id: uuid.UUID
    id: uuid.UUID
    agent_id: uuid.UUID
    host_kind: str
    liveness: Liveness
    trust: TrustLevel
    started_at: dt.datetime
    last_heartbeat_at: dt.datetime
    last_activity_at: dt.datetime
    lease_end: dt.datetime
    member_id: uuid.UUID | None = None
    service_account_id: uuid.UUID | None = None
    on_behalf_member_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    source_id: uuid.UUID | None = None
    host_session_id: str | None = None
    host_detected: str = "declared"
    host_version: str | None = None
    hooks_state: str = "unknown"
    enforcement_cap: str = "none"
    branch: str | None = None
    state: SessionState = SessionState.ACTIVE
    stale_since: dt.datetime | None = None
    turn_started_at: dt.datetime | None = None
    ended_at: dt.datetime | None = None
    end_reason: EndReason | None = None
    forked_from_session_id: uuid.UUID | None = None
    client_seq_high: int = 0
    version: int = 1

    @classmethod
    def start(
        cls,
        *,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        agent_id: uuid.UUID,
        host_kind: str,
        liveness: Liveness,
        trust: TrustLevel,
        now: dt.datetime,
        lease_time: dt.timedelta,
        member_id: uuid.UUID | None,
        service_account_id: uuid.UUID | None = None,
        on_behalf_member_id: uuid.UUID | None = None,
        device_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        source_id: uuid.UUID | None = None,
        host_session_id: str | None = None,
        host_detected: str = "declared",
        host_version: str | None = None,
        hooks_state: str = "unknown",
        enforcement_cap: str = "none",
        branch: str | None = None,
        forked_from: uuid.UUID | None = None,
    ) -> tuple[Session, list[DomainEvent]]:
        if member_id is None and service_account_id is None:
            raise ValueError("a session acts for a member or a service account")
        if branch is not None and not 1 <= len(branch) <= 255:
            raise ValidationFailed("A branch is 1 to 255 characters.", errors=[("/repo/branch", "length")])
        session = cls(
            org_id=org_id,
            id=session_id,
            agent_id=agent_id,
            host_kind=host_kind,
            liveness=liveness,
            trust=trust,
            started_at=now,
            last_heartbeat_at=now,
            last_activity_at=now,
            lease_end=now + lease_time,
            member_id=member_id,
            service_account_id=service_account_id,
            on_behalf_member_id=on_behalf_member_id,
            device_id=device_id,
            project_id=project_id,
            source_id=source_id,
            host_session_id=host_session_id,
            host_detected=host_detected,
            host_version=host_version,
            hooks_state=hooks_state,
            enforcement_cap=enforcement_cap,
            branch=branch,
            forked_from_session_id=forked_from,
        )
        event = DomainEvent(
            "session.started",
            "session",
            session_id,
            {
                "host_kind": host_kind,
                "host_detected": host_detected,
                "host_version": host_version,
                "branch": branch,
                "liveness": liveness.value,
                "hooks_state": hooks_state,
                "resumed_from": None,
                "forked_from": forked_from,
            },
        )
        return session, [event]

    @property
    def live(self) -> bool:
        return self.state is not SessionState.ENDED

    def _move(self, to: SessionState, reason: str) -> DomainEvent:
        before = self.state
        self.state = to
        self.stale_since = None if to is not SessionState.STALE else self.stale_since
        self.version += 1
        return DomainEvent(
            "session.state_changed", "session", self.id, {"from": before.value, "to": to.value, "reason": reason}
        )

    def heartbeat(
        self, *, now: dt.datetime, activity: bool, lease_time: dt.timedelta, turn_started_at: dt.datetime | None = None
    ) -> list[DomainEvent]:
        """A heartbeat or any call of the session: the lease never shrinks; only activity wakes an idle session."""
        if not self.live:
            raise TransitionNotAllowed("session", self.state.value, "heartbeat", [])
        self.last_heartbeat_at = now
        self.lease_end = max(self.lease_end, now + lease_time)
        if turn_started_at is not None:
            self.turn_started_at = turn_started_at
        events: list[DomainEvent] = []
        if activity:
            self.last_activity_at = now
            if self.state is not SessionState.ACTIVE:
                events.append(self._move(SessionState.ACTIVE, "activity"))
        elif self.state is SessionState.STALE:
            events.append(self._move(SessionState.IDLE, "heartbeat"))
        return events

    def resume(self, *, now: dt.datetime, lease_time: dt.timedelta, source: str) -> list[DomainEvent]:
        """The host resumed, cleared or compacted the same live session (``session.resumed``)."""
        events = self.heartbeat(now=now, activity=True, lease_time=lease_time)
        events.append(DomainEvent("session.resumed", "session", self.id, {"source": source}))
        return events

    def tick(self, *, now: dt.datetime, timers: SessionTimers) -> list[DomainEvent]:
        """The sweeper's timers: idle after the idle time, stale after 90 s without a heartbeat (or the lease time
        without a call), ended after the stale timeout (R27, D28)."""
        if not self.live or self.stale_timeout_reached(now=now, timers=timers):
            return []
        quiet_limit = STALE_AFTER_HEARTBEAT if self.liveness is Liveness.HEARTBEAT else timers.lease_time
        if self.state is SessionState.STALE:
            return []
        if now - self.last_heartbeat_at >= quiet_limit:
            event = self._move(SessionState.STALE, "timeout")
            self.stale_since = now
            return [event]
        if self.state is SessionState.ACTIVE and now - self.last_activity_at >= timers.idle_after:
            return [self._move(SessionState.IDLE, "timeout")]
        return []

    def stale_timeout_reached(self, *, now: dt.datetime, timers: SessionTimers) -> bool:
        """A stale session ends after the organization's stale timeout (15 minutes to 24 hours)."""
        return (
            self.state is SessionState.STALE
            and self.stale_since is not None
            and now - self.stale_since >= timers.stale_end
        )

    def end(self, *, now: dt.datetime, reason: EndReason) -> list[DomainEvent]:
        """The state change only; claims, activities and the run are ended by their owners in the same work."""
        if not self.live:
            return []
        self.state = SessionState.ENDED
        self.ended_at = now
        self.end_reason = reason
        self.lease_end = min(self.lease_end, now)
        self.version += 1
        return []

    def ended_event(
        self, *, claims_released: int, waiting_removed: int, activities_abandoned: int, run_orphaned: uuid.UUID | None
    ) -> DomainEvent:
        return DomainEvent(
            "session.ended",
            "session",
            self.id,
            {
                "reason": self.end_reason.value if self.end_reason else "host_end",
                "claims_released": claims_released,
                "waiting_removed": waiting_removed,
                "activities_abandoned": activities_abandoned,
                "run_orphaned": run_orphaned,
            },
        )

    def change_branch(self, branch: str) -> list[DomainEvent]:
        if not 1 <= len(branch) <= 255:
            raise ValidationFailed("A branch is 1 to 255 characters.", errors=[("/branch", "length")])
        if branch == self.branch:
            return []
        before = self.branch
        self.branch = branch
        self.version += 1
        return [DomainEvent("session.branch_changed", "session", self.id, {"from": before, "to": branch})]

    def change_hooks_state(self, hooks_state: str) -> list[DomainEvent]:
        if hooks_state not in ("active", "inactive", "unknown", "none"):
            raise ValidationFailed("Unknown hooks state.", errors=[("/hooks_state", "unknown")])
        if hooks_state == self.hooks_state:
            return []
        self.hooks_state = hooks_state
        self.version += 1
        return [DomainEvent("session.hooks_state_changed", "session", self.id, {"hooks_state": hooks_state})]

    def seconds_remaining(self, now: dt.datetime) -> int:
        return max(0, int((self.lease_end - now).total_seconds()))


class LaneOutcome(StrEnum):
    DONE = "done"
    UNVERIFIED = "unverified"
    STOPPED = "stopped"
    LOST = "lost"


@dataclass(slots=True)
class Lane:
    """A sub-agent of a session: it shares the session's claims (OQ-12) and never is a session itself."""

    org_id: uuid.UUID
    id: uuid.UUID
    session_id: uuid.UUID
    label: str
    started_at: dt.datetime
    agent_type: str | None = None
    host_agent_id: str | None = None
    step_id: uuid.UUID | None = None
    scope_patterns: tuple[str, ...] = ()
    ended_at: dt.datetime | None = None
    outcome: LaneOutcome | None = None

    @classmethod
    def start(
        cls,
        *,
        org_id: uuid.UUID,
        lane_id: uuid.UUID,
        session_id: uuid.UUID,
        label: str,
        now: dt.datetime,
        agent_type: str | None = None,
        host_agent_id: str | None = None,
        step_id: uuid.UUID | None = None,
        scope_patterns: tuple[str, ...] = (),
    ) -> tuple[Lane, DomainEvent]:
        name = " ".join(label.split())
        if not 1 <= len(name) <= 120:
            raise ValidationFailed("A lane label is 1 to 120 characters.", errors=[("/label", "length")])
        if len(scope_patterns) > 100:
            raise ValidationFailed("At most 100 scope patterns.", errors=[("/scope_patterns", "too many")])
        lane = cls(org_id, lane_id, session_id, name, now, agent_type, host_agent_id, step_id, scope_patterns)
        event = DomainEvent(
            "lane.started", "lane", lane_id, {"label": name, "agent_type": agent_type, "step": step_id, "outcome": None}
        )
        return lane, event

    def end(self, *, now: dt.datetime, outcome: LaneOutcome) -> DomainEvent:
        if self.ended_at is not None:
            raise TransitionNotAllowed("lane", "ended", "end", [])
        self.ended_at = now
        self.outcome = outcome
        return DomainEvent(
            "lane.ended",
            "lane",
            self.id,
            {"label": self.label, "agent_type": self.agent_type, "step": self.step_id, "outcome": outcome.value},
        )


@dataclass(frozen=True, slots=True)
class StatusBlock:
    org_id: uuid.UUID
    id: uuid.UUID
    session_id: uuid.UUID
    project_id: uuid.UUID | None
    text: TextField
    posted_at: dt.datetime

    @classmethod
    def post(
        cls,
        *,
        org_id: uuid.UUID,
        status_id: uuid.UUID,
        session_id: uuid.UUID,
        project_id: uuid.UUID | None,
        text: str,
        author_member_id: uuid.UUID | None,
        now: dt.datetime,
    ) -> tuple[StatusBlock, DomainEvent]:
        if not 1 <= len(text) <= STATUS_LIMIT:
            raise ValidationFailed("A status block is 1 to 2,000 characters.", errors=[("/text", "length")])
        field = TextField("status", text, author_member_id)
        block = cls(org_id, status_id, session_id, project_id, field, now)
        return block, DomainEvent("status.posted", "status_block", status_id, {"session": session_id}, (field,))


@dataclass(frozen=True, slots=True)
class SessionLogLine:
    org_id: uuid.UUID
    id: uuid.UUID
    project_id: uuid.UUID
    outcome: TextField
    at: dt.datetime
    session_id: uuid.UUID | None = None
    member_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    branch: str | None = None
    commits: tuple[str, ...] = ()
    imported: bool = False

    @classmethod
    def write(
        cls,
        *,
        org_id: uuid.UUID,
        line_id: uuid.UUID,
        project_id: uuid.UUID,
        outcome: str,
        author_member_id: uuid.UUID | None,
        now: dt.datetime,
        session_id: uuid.UUID | None,
        device_id: uuid.UUID | None,
        agent_id: uuid.UUID | None,
        branch: str | None,
        commits: tuple[str, ...],
    ) -> tuple[SessionLogLine, DomainEvent]:
        if not 1 <= len(outcome) <= LOG_OUTCOME_LIMIT:
            raise ValidationFailed("An outcome is 1 to 500 characters.", errors=[("/outcome", "length")])
        if len(commits) > 100:
            raise ValidationFailed("At most 100 commits.", errors=[("/commits", "too many")])
        field = TextField("outcome", outcome, author_member_id)
        line = cls(
            org_id, line_id, project_id, field, now, session_id, author_member_id, device_id, agent_id, branch, commits
        )
        event = DomainEvent(
            "session.log_written",
            "session_log_line",
            line_id,
            {"project": project_id, "branch": branch, "commits": list(commits)},
            (field,),
        )
        return line, event
