"""Sessions, lanes, status blocks and the session log (ADR 0005, ADR 0017, R1.4, R27).

A session is one agent on one device for one member, in one project or none. Its lease end is the database time a
heartbeat or a call last pushed out; session-bound claims run out with it. Timers (idle, stale, ended) are driven
by the sweeper; heartbeats only move a session back to active when they carry activity.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pyfly.domain import AggregateRoot, DomainEvent, ValueObject

from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, TextField
from baton_server.shared.kernel.text import is_removed, sanitize_inline

STALE_AFTER_HEARTBEAT = dt.timedelta(seconds=90)
REPLAY_WINDOW = dt.timedelta(days=7)
"""How far back an outage replay reaches: a device's outage buffer keeps 7 days of events (contracts/hooks.md,
"Outage buffer"; the CLI's ``MAX_AGE_SECONDS``), so a session born offline counts its outage from no earlier. The
CLI drops a buffer segment only once its newest event is older than that, so a start buffered more than 7 days
before the replay can still arrive with newer events in its segment: its outage then counts from this floor, and a
claim granted between that start and the floor is not reported as ``conflict.after_outage``."""
STATUS_LIMIT = 2000
LOG_OUTCOME_LIMIT = 500
PART_LABEL_LIMIT = 300
_DONE_LINE = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?Done:(?:\*\*)?\s*(.*)$")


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
    CONSOLE_REPLACED = "console_replaced"


class PartKind(StrEnum):
    """The kinds of part of a source a session works in (openapi ``WorkPlace.part.kind``)."""

    FOLDER = "folder"
    DOCUMENT = "document"
    SECTION = "section"
    DATASET = "dataset"
    PARTITION = "partition"
    PATH = "path"
    BRANCH = "branch"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class WorkPlace(ValueObject):
    """Where a session works: a source and a part of it, either unknown (ADR 0044 decision 11). A git branch is one
    kind of part; a researcher's section of a document or an analyst's dataset are others."""

    source_id: uuid.UUID | None = None
    part_kind: PartKind | None = None
    part_label: str | None = None

    def __post_init__(self) -> None:
        if (self.part_kind is None) != (self.part_label is None):
            raise ValidationFailed("A part has a kind and a label.", errors=[("/place/part", "kind and label")])
        if self.part_label is None:
            return
        label = unicodedata.normalize("NFC", self.part_label)
        if not 1 <= len(label) <= PART_LABEL_LIMIT:
            raise ValidationFailed(
                f"A part's label is 1 to {PART_LABEL_LIMIT} characters.", errors=[("/place/part/label", "length")]
            )
        if any(is_removed(character) for character in label):
            raise ValidationFailed(
                "A part's label has no control or invisible characters.",
                errors=[("/place/part/label", "control characters")],
            )
        object.__setattr__(self, "part_label", label)

    @classmethod
    def of_branch(cls, source_id: uuid.UUID | None, branch: str) -> WorkPlace:
        return cls(source_id=source_id, part_kind=PartKind.BRANCH, part_label=branch)

    @property
    def branch(self) -> str | None:
        return self.part_label if self.part_kind is PartKind.BRANCH else None

    @property
    def empty(self) -> bool:
        return self.source_id is None and self.part_kind is None

    def payload(self) -> dict[str, Any]:
        """``session.started.place``: ids and the label as people read it, sanitized (no contents)."""
        return {
            "source": self.source_id,
            "part_kind": self.part_kind.value if self.part_kind is not None else None,
            "part": sanitize_inline(self.part_label, PART_LABEL_LIMIT) if self.part_label is not None else None,
        }


_SURFACES = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "claude-agent-sdk": "Claude Agent SDK",
    "openai-agents-sdk": "OpenAI Agents SDK",
    "direct": "API",
}
_MCP_SURFACES = {
    "claude-ai": "claude.ai",  # claude.ai and Claude Desktop sign in through the same Claude connector (D791)
    "claude-desktop": "Claude Desktop",
    "chatgpt": "ChatGPT",
    "vscode": "VS Code",
    "claude-code": "Claude Code",
    "codex": "Codex",
}


def surface_of(host_kind: str) -> str:
    """The surface a host kind runs on, by the names of R38 and R12.1, shown beside the agent (R46.5)."""
    if host_kind.startswith("mcp:"):
        return _MCP_SURFACES.get(host_kind.removeprefix("mcp:"), "MCP client")
    return _SURFACES.get(host_kind, "Other")


@dataclass(frozen=True, slots=True)
class SessionTimers(ValueObject):
    """The organization's timers and the project's lease time (R8.1, overview "Identity and access")."""

    lease_time: dt.timedelta = dt.timedelta(minutes=10)
    idle_after: dt.timedelta = dt.timedelta(minutes=15)
    stale_end: dt.timedelta = dt.timedelta(minutes=60)


@dataclass(frozen=True)
class SessionEnded(DomainEvent):
    """Raised when a session ends; pyfly publishes it when the unit that saved the session commits."""

    org_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    member_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    reason: str = ""


@dataclass(slots=True, eq=False)
class Session(AggregateRoot[uuid.UUID]):
    """``version`` is the version read: the session repository writes over it and moves it on, so no change here
    moves it."""

    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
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
    place: WorkPlace | None = None
    surface: str | None = None
    state: SessionState = SessionState.ACTIVE
    stale_since: dt.datetime | None = None
    turn_started_at: dt.datetime | None = None
    ended_at: dt.datetime | None = None
    end_reason: EndReason | None = None
    forked_from_session_id: uuid.UUID | None = None
    client_seq_high: int = 0
    outage_from: dt.datetime | None = None
    """The start of the outage in which a replay created the session (a session born offline); None for one started
    live."""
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
        place: WorkPlace | None = None,
        outage_from: dt.datetime | None = None,
    ) -> tuple[Session, list[EntryDraft]]:
        """``place`` is where the session works; a git session that names only its branch works in that branch of
        its source, and a place whose part is a branch sets the branch the git rules read. ``outage_from`` is the
        start a device buffered for a session born offline, which its replay creates: kept, never after the session's
        own start (a device clock ahead of baton's) and never more than :data:`REPLAY_WINDOW` before it (a start older
        than the buffer's 7 days, which would count every claim granted since as granted during the outage; such a
        start still replays when its buffer segment holds newer events, and the claims granted before the floor are
        then not reported, as :data:`REPLAY_WINDOW` says)."""
        if member_id is None and service_account_id is None:
            raise ValueError("a session acts for a member or a service account")
        if place is not None and place.empty:
            place = None
        if branch is None and place is not None:
            branch = place.branch
        if branch is not None and not 1 <= len(branch) <= 255:
            raise ValidationFailed("A branch is 1 to 255 characters.", errors=[("/repo/branch", "length")])
        if place is None and branch is not None:
            place = WorkPlace.of_branch(source_id, branch)
        surface = surface_of(host_kind)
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
            place=place,
            surface=surface,
            forked_from_session_id=forked_from,
            outage_from=max(min(outage_from, now), now - REPLAY_WINDOW) if outage_from is not None else None,
        )
        event = EntryDraft(
            "session.started",
            "session",
            session_id,
            {
                "host_kind": host_kind,
                "host_detected": host_detected,
                "host_version": host_version,
                "branch": branch,
                "place": place.payload() if place is not None else None,
                "surface": surface,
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

    @property
    def last_seen_at(self) -> dt.datetime:
        """The session's latest contact: a heartbeat, a call, or an event with activity."""
        return max(self.last_heartbeat_at, self.last_activity_at)

    def _move(self, to: SessionState, reason: str) -> EntryDraft:
        before = self.state
        self.state = to
        self.stale_since = None if to is not SessionState.STALE else self.stale_since
        return EntryDraft(
            "session.state_changed", "session", self.id, {"from": before.value, "to": to.value, "reason": reason}
        )

    def heartbeat(
        self, *, now: dt.datetime, activity: bool, lease_time: dt.timedelta, turn_started_at: dt.datetime | None = None
    ) -> list[EntryDraft]:
        """A heartbeat or any call of the session: the lease never shrinks; only activity wakes an idle session."""
        if not self.live:
            raise TransitionNotAllowed("session", self.state.value, "heartbeat", [])
        self.last_heartbeat_at = now
        self.lease_end = max(self.lease_end, now + lease_time)
        if turn_started_at is not None:
            self.turn_started_at = turn_started_at
        events: list[EntryDraft] = []
        if activity:
            self.last_activity_at = now
            if self.state is not SessionState.ACTIVE:
                events.append(self._move(SessionState.ACTIVE, "activity"))
        elif self.state is SessionState.STALE:
            events.append(self._move(SessionState.IDLE, "heartbeat"))
        return events

    def resume(self, *, now: dt.datetime, lease_time: dt.timedelta, source: str) -> list[EntryDraft]:
        """The host resumed, cleared or compacted the same live session (``session.resumed``)."""
        events = self.heartbeat(now=now, activity=True, lease_time=lease_time)
        events.append(EntryDraft("session.resumed", "session", self.id, {"source": source}))
        return events

    def tick(self, *, now: dt.datetime, timers: SessionTimers) -> list[EntryDraft]:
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

    def stale_timeout_reached(
        self, *, now: dt.datetime, timers: SessionTimers, connector_lease_end: dt.datetime | None = None
    ) -> bool:
        """A stale session ends after the organization's stale timeout (15 minutes to 24 hours). A connector
        session's timeout counts from the later of its staleness and the latest lease end of its connector claims
        (claims.md P13, ADR 0040); a coding session's claims run out with its own lease."""
        if self.state is not SessionState.STALE or self.stale_since is None:
            return False
        since = self.stale_since
        if self.liveness is Liveness.CALLS and connector_lease_end is not None:
            since = max(since, connector_lease_end)
        return now - since >= timers.stale_end

    def end(self, *, now: dt.datetime, reason: EndReason) -> list[EntryDraft]:
        """The state change only; claims, activities and the run are ended by their owners in the same work."""
        if not self.live:
            return []
        self.state = SessionState.ENDED
        self.ended_at = now
        self.end_reason = reason
        self.lease_end = min(self.lease_end, now)
        self.raise_event(
            SessionEnded(
                org_id=self.org_id,
                session_id=self.id,
                member_id=self.member_id,
                project_id=self.project_id,
                reason=reason.value,
            )
        )
        return []

    def ended_event(
        self, *, claims_released: int, waiting_removed: int, activities_abandoned: int, run_orphaned: uuid.UUID | None
    ) -> EntryDraft:
        return EntryDraft(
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

    def change_branch(self, branch: str) -> list[EntryDraft]:
        """A git session moved to another branch: its place is that branch of the same source."""
        source = self.place.source_id if self.place is not None else self.source_id
        return self.change_place(WorkPlace.of_branch(source, branch))

    def change_place(self, place: WorkPlace) -> list[EntryDraft]:
        """The session works somewhere else now (``session.place_changed``); a branch part changes the branch the
        git rules read too (``session.branch_changed``)."""
        branch = place.branch
        if branch is not None and not 1 <= len(branch) <= 255:
            raise ValidationFailed("A branch is 1 to 255 characters.", errors=[("/branch", "length")])
        new = None if place.empty else place
        if new == self.place:
            return []
        before = self.place
        events: list[EntryDraft] = []
        if branch is not None and branch != self.branch:
            events.append(EntryDraft("session.branch_changed", "session", self.id, {"from": self.branch, "to": branch}))
            self.branch = branch
        self.place = new
        payload = new.payload() if new is not None else WorkPlace().payload()
        payload["from_source"] = before.source_id if before is not None else None
        payload["from_part"] = before.payload()["part"] if before is not None else None
        events.append(EntryDraft("session.place_changed", "session", self.id, payload))
        return events

    def surface_name(self) -> str:
        """The surface recorded at start, else the one its host kind runs on (sessions from before the column)."""
        return self.surface or surface_of(self.host_kind)

    def change_hooks_state(self, hooks_state: str) -> list[EntryDraft]:
        if hooks_state not in ("active", "inactive", "unknown", "none"):
            raise ValidationFailed("Unknown hooks state.", errors=[("/hooks_state", "unknown")])
        if hooks_state == self.hooks_state:
            return []
        self.hooks_state = hooks_state
        return [EntryDraft("session.hooks_state_changed", "session", self.id, {"hooks_state": hooks_state})]

    def seconds_remaining(self, now: dt.datetime) -> int:
        return max(0, int((self.lease_end - now).total_seconds()))


class LaneOutcome(StrEnum):
    DONE = "done"
    UNVERIFIED = "unverified"
    STOPPED = "stopped"
    LOST = "lost"


@dataclass(slots=True, eq=False)
class Lane(AggregateRoot[uuid.UUID]):
    """A sub-agent of a session: it shares the session's claims (OQ-12) and never is a session itself."""

    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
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
    ) -> tuple[Lane, EntryDraft]:
        name = " ".join(label.split())
        if not 1 <= len(name) <= 120:
            raise ValidationFailed("A lane label is 1 to 120 characters.", errors=[("/label", "length")])
        if len(scope_patterns) > 100:
            raise ValidationFailed("At most 100 scope patterns.", errors=[("/scope_patterns", "too many")])
        lane = cls(org_id, lane_id, session_id, name, now, agent_type, host_agent_id, step_id, scope_patterns)
        event = EntryDraft(
            "lane.started", "lane", lane_id, {"label": name, "agent_type": agent_type, "step": step_id, "outcome": None}
        )
        return lane, event

    def end(self, *, now: dt.datetime, outcome: LaneOutcome) -> EntryDraft:
        if self.ended_at is not None:
            raise TransitionNotAllowed("lane", "ended", "end", [])
        self.ended_at = now
        self.outcome = outcome
        return EntryDraft(
            "lane.ended",
            "lane",
            self.id,
            {"label": self.label, "agent_type": self.agent_type, "step": self.step_id, "outcome": outcome.value},
        )


@dataclass(frozen=True, slots=True)
class StatusBlock(ValueObject):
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
        text: TextField,
        now: dt.datetime,
    ) -> tuple[StatusBlock, EntryDraft]:
        """``text`` is the stored text (``Journal.store_text``) the block and its entry both reference."""
        if not 1 <= len(text.text) <= STATUS_LIMIT:
            raise ValidationFailed("A status block is 1 to 2,000 characters.", errors=[("/text", "length")])
        field = text
        block = cls(org_id, status_id, session_id, project_id, field, now)
        return block, EntryDraft("status.posted", "status_block", status_id, {"session": session_id}, (field,))

    def done_line(self) -> str | None:
        """The block's Done line (``- **Done:** …``), the outcome of its session's log line (R27.1)."""
        for line in self.text.text.splitlines():
            found = _DONE_LINE.match(line)
            if found is not None and found.group(1).strip():
                return " ".join(found.group(1).split())[:LOG_OUTCOME_LIMIT]
        return None


@dataclass(frozen=True, slots=True)
class SessionLogLine(ValueObject):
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
    place: WorkPlace | None = None

    @classmethod
    def write(
        cls,
        *,
        org_id: uuid.UUID,
        line_id: uuid.UUID,
        project_id: uuid.UUID,
        outcome: TextField,
        author_member_id: uuid.UUID | None,
        now: dt.datetime,
        session_id: uuid.UUID | None,
        device_id: uuid.UUID | None,
        agent_id: uuid.UUID | None,
        branch: str | None,
        commits: tuple[str, ...],
        place: WorkPlace | None = None,
    ) -> tuple[SessionLogLine, EntryDraft]:
        """``place`` is where the work was done; a git line that names only its branch keeps the branch alone."""
        if not 1 <= len(outcome.text) <= LOG_OUTCOME_LIMIT:
            raise ValidationFailed("An outcome is 1 to 500 characters.", errors=[("/outcome", "length")])
        if len(commits) > 100:
            raise ValidationFailed("At most 100 commits.", errors=[("/commits", "too many")])
        field = outcome
        if branch is None and place is not None:
            branch = place.branch
        line = cls(
            org_id,
            line_id,
            project_id,
            field,
            now,
            session_id,
            author_member_id,
            device_id,
            agent_id,
            branch,
            commits,
            place=None if place is None or place.empty else place,
        )
        event = EntryDraft(
            "session.log_written",
            "session_log_line",
            line_id,
            {"project": project_id, "branch": branch, "commits": list(commits)},
            (field,),
        )
        return line, event
