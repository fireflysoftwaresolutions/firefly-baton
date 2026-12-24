"""In-memory ports of the handoffs context: rows are copied in and out, so a change the service forgets to save is
lost, as it would be with the database; a save based on another version is refused, as the repository's guard is."""

from __future__ import annotations

import copy
import datetime as dt
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from baton_server.handoffs.application.ports import (
    HandoffQuery,
    ItemFacts,
    RunFacts,
    SessionFacts,
)
from baton_server.handoffs.domain.handoffs import Handoff
from baton_server.identity.application.api import HistoryOperation, HistoryRead
from baton_server.identity.domain.history import permit_history_read
from baton_server.inbox.domain.inbox import SUMMARY_LIMIT
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of
from baton_server.shared.kernel.principal import Principal, ProjectRole


class MemoryHandoffs:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Handoff] = {}
        self.locked: list[uuid.UUID] = []
        self.reads = 0
        """How many reads of handoffs by id were made (``get`` and ``get_many``)."""

    async def add(self, handoff: Handoff) -> None:
        assert handoff.id not in self.rows
        self.rows[handoff.id] = copy.deepcopy(handoff)

    async def get(self, org_id: uuid.UUID, handoff_id: uuid.UUID) -> Handoff | None:
        self.reads += 1
        found = self.rows.get(handoff_id)
        return copy.deepcopy(found) if found is not None and found.org_id == org_id else None

    async def get_many(self, org_id: uuid.UUID, handoff_ids: Collection[uuid.UUID]) -> list[Handoff]:
        self.reads += 1
        found = [self.rows[i] for i in dict.fromkeys(handoff_ids) if i in self.rows and self.rows[i].org_id == org_id]
        return copy.deepcopy(found)

    async def lock(self, org_id: uuid.UUID, handoff_id: uuid.UUID) -> Handoff | None:
        self.locked.append(handoff_id)
        return await self.get(org_id, handoff_id)

    async def save(self, handoff: Handoff, *, based_on: int) -> None:
        stored = self.rows[handoff.id]
        if stored.version != based_on:
            raise StaleVersion(stored.version)
        self.rows[handoff.id] = copy.deepcopy(handoff)

    def _matches(self, handoff: Handoff, query: HandoffQuery) -> bool:
        sent = query.sent_by_member is not None and handoff.sender.member_id == query.sent_by_member
        received = query.received_by_member is not None and (
            handoff.receiver.member_id == query.received_by_member
            or handoff.receiver.team_id in query.received_team_ids
        )
        if not (sent or received):
            return False
        if query.project_id is not None and handoff.project_id != query.project_id:
            return False
        if query.state is not None and handoff.state is not query.state:
            return False
        if query.pending is not None and handoff.state.pending is not query.pending:
            return False
        return (
            query.visible_project_ids is None
            or handoff.project_id is None
            or handoff.project_id in query.visible_project_ids
        )

    async def list(self, org_id: uuid.UUID, query: HandoffQuery, page: PageRequest) -> Page[Handoff]:
        found = sorted(
            (h for h in self.rows.values() if h.org_id == org_id and self._matches(h, query)),
            key=lambda h: (-h.created_at.timestamp(), h.id),
        )
        after = page.after.id if page.after is not None else None
        if after is not None:
            ids = [h.id for h in found]
            found = found[ids.index(after) + 1 :] if after in ids else []
        rows = [copy.deepcopy(h) for h in found[: page.limit + 1]]
        return page_of(rows, page, lambda h: Cursor((h.created_at.isoformat(),), h.id))

    async def due(self, org_id: uuid.UUID, at: dt.datetime, limit: int) -> list[uuid.UUID]:
        due = [h for h in self.rows.values() if h.org_id == org_id and h.state.pending and h.expires_at <= at]
        return [h.id for h in sorted(due, key=lambda h: (h.expires_at, h.id))][:limit]

    async def reminders_due(self, org_id: uuid.UUID, at: dt.datetime, limit: int) -> list[uuid.UUID]:
        due = [
            h
            for h in self.rows.values()
            if h.org_id == org_id and h.state.pending and h.next_reminder_at is not None and h.next_reminder_at <= at
        ]
        return [h.id for h in sorted(due, key=lambda h: (h.next_reminder_at, h.id))][:limit]

    async def due_organizations(self) -> list[uuid.UUID]:
        return sorted({h.org_id for h in self.rows.values() if h.state.pending})

    async def pending_for(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        team_ids: Collection[uuid.UUID],
        project_id: uuid.UUID | None,
        limit: int,
    ) -> list[Handoff]:
        query = HandoffQuery(received_by_member=member_id, received_team_ids=frozenset(team_ids), pending=True)
        found = [
            h
            for h in self.rows.values()
            if h.org_id == org_id and self._matches(h, query) and project_id in (None, h.project_id)
        ]
        return [copy.deepcopy(h) for h in sorted(found, key=lambda h: (-h.created_at.timestamp(), h.id))][:limit]

    async def accepted_for(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID, since: dt.datetime, limit: int
    ) -> list[Handoff]:
        found = [
            h
            for h in self.rows.values()
            if h.org_id == org_id
            and h.decided_by_member_id == member_id
            and h.project_id == project_id
            and h.dismissed_at is None
            and h.decided_at is not None
            and h.decided_at >= since
        ]
        return [copy.deepcopy(h) for h in sorted(found, key=lambda h: h.decided_at or since, reverse=True)][:limit]

    async def since(
        self,
        org_id: uuid.UUID,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None = None,
        *,
        moment: Any = None,
    ) -> list[Handoff]:
        """As ``SqlHandoffs.since``: created or decided at or after ``since``, in ``project_ids``, the member's as its
        sender, receiving member or decider, newest first by the later of the two times, then id (descending)."""

        def latest(h: Handoff) -> dt.datetime:
            return max(h.created_at, h.decided_at) if h.decided_at is not None else h.created_at

        def members(h: Handoff) -> set[uuid.UUID | None]:
            return {h.sender.member_id, h.receiver.member_id, h.decided_by_member_id}

        found = [
            h
            for h in self.rows.values()
            if h.org_id == org_id
            and h.project_id in set(project_ids)
            and latest(h) >= since
            and (member_id is None or member_id in members(h))
        ]
        return [copy.deepcopy(h) for h in sorted(found, key=lambda h: (latest(h), h.id), reverse=True)]


class MemoryPeople:
    """Identity's reads, and its history-read rule (D51) on the identity domain's own function; each permitted read
    is kept in ``history_reads``, as identity journals it."""

    def __init__(self) -> None:
        self.member_ids: set[uuid.UUID] = set()
        self.teams: dict[uuid.UUID, tuple[str, list[uuid.UUID]]] = {}
        self.team_viewers: set[tuple[uuid.UUID, uuid.UUID]] = set()
        """(team, member) pairs where the member is the team's viewer."""
        self.agent_people: dict[uuid.UUID, uuid.UUID] = {}
        self.direct_records: set[uuid.UUID] = set()
        """Agents of ``agent_people`` that are their person's direct record (host kind ``direct``)."""
        self.history_reads: list[HistoryRead] = []
        self.device_names: dict[uuid.UUID, str] = {}

    async def permit_history_read(
        self,
        principal: Principal,
        *,
        subject_member_id: uuid.UUID,
        operation: HistoryOperation,
        filters: Sequence[str],
        reason_header: str | None,
    ) -> HistoryRead | None:
        if principal.member_id is not None and principal.member_id == subject_member_id:
            return None
        read = permit_history_read(
            reader_role=principal.org_role,
            reader_member_id=principal.member_id,
            subject_member_id=subject_member_id,
            operation=operation,
            filters=filters,
            reason_header=reason_header,
        )
        self.history_reads.append(read)
        return read

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, object]:
        return {member: member for member in member_ids if member in self.member_ids}

    async def devices(self, org_id: uuid.UUID, device_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, object]:
        return {
            device: SimpleNamespace(name=self.device_names[device])
            for device in device_ids
            if device in self.device_names
        }

    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Mapping[uuid.UUID, str]:
        return {
            team: "viewer" if (team, member_id) in self.team_viewers else "member"
            for team, (_, members) in self.teams.items()
            if member_id in members
        }

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID, *, working: bool = False) -> list[uuid.UUID]:
        members = list(self.teams[team_id][1]) if team_id in self.teams else []
        return [member for member in members if not working or (team_id, member) not in self.team_viewers]

    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {team: self.teams[team][0] for team in team_ids if team in self.teams}

    async def agents(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Any]:
        return {
            agent: SimpleNamespace(
                id=agent,
                member_id=self.agent_people[agent],
                host_kind="direct" if agent in self.direct_records else "claude-code",
            )
            for agent in agent_ids
            if agent in self.agent_people
        }


class MemoryHandoffHistory:
    """``HandoffHistory`` over snapshots: ``record(position)`` keeps a copy of every handoff as it stands; a read
    as of a position sees the latest snapshot at or below it."""

    def __init__(self, store: MemoryHandoffs) -> None:
        self.store = store
        self.snapshots: dict[int, dict[uuid.UUID, Handoff]] = {}

    def record(self, position: int) -> None:
        self.snapshots[position] = copy.deepcopy(self.store.rows)

    def _at(self, moment: AsOf) -> MemoryHandoffs:
        kept = [position for position in self.snapshots if position <= moment.position]
        past = MemoryHandoffs()
        past.rows = copy.deepcopy(self.snapshots[max(kept)]) if kept else {}
        return past

    async def get(self, org_id: uuid.UUID, handoff_id: uuid.UUID, *, moment: AsOf) -> Handoff | None:
        return await self._at(moment).get(org_id, handoff_id)

    async def list(self, org_id: uuid.UUID, query: HandoffQuery, page: PageRequest, *, moment: AsOf) -> Page[Handoff]:
        return await self._at(moment).list(org_id, query, page)


class MemorySessions:
    """Sessions by id with their member and project; a caller owns the sessions of its member."""

    def __init__(self) -> None:
        self.sessions: dict[uuid.UUID, SessionFacts] = {}
        self.run_rows: dict[uuid.UUID, RunFacts] = {}
        self.ended_members: list[uuid.UUID] = []
        self.on_end: Callable[[uuid.UUID], None] | None = None
        self.held_steps: dict[uuid.UUID, uuid.UUID] = {}  # step -> member, in other people's runs
        self.handed_steps: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID]] = []  # (step, from, to)
        self.step_handoffs: list[uuid.UUID | None] = []  # the handoff each handover of steps named

    async def own(self, principal: Principal, session_id: uuid.UUID) -> SessionFacts | None:
        found = self.sessions.get(session_id)
        if found is None:
            return None
        mine = principal.session_id == session_id or (
            principal.session_id is None and found.member_id == principal.member_id
        )
        return found if mine else None

    async def refuse_direct_at_mcp(self, principal: Principal, session_id: uuid.UUID) -> None:
        return None

    async def visible(
        self, principal: Principal, session_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, SessionFacts]:
        return {key: self.sessions[key] for key in session_ids if key in self.sessions}

    async def runs(self, principal: Principal, run_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, RunFacts]:
        return {key: self.run_rows[key] for key in run_ids if key in self.run_rows}

    async def live_runs_of(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[uuid.UUID]:
        return sorted(
            run.id
            for run in self.run_rows.values()
            if run.owner_member_id == member_id and (project_ids is None or run.project_id in project_ids)
        )

    async def hand_over_steps(
        self,
        org_id: uuid.UUID,
        *,
        member_id: uuid.UUID,
        receiver_id: uuid.UUID,
        project_ids: Collection[uuid.UUID] | None,
        attribution: Attribution,
        handoff_id: uuid.UUID | None = None,
    ) -> list[uuid.UUID]:
        self.step_handoffs.append(handoff_id)
        moved = sorted(step for step, member in self.held_steps.items() if member == member_id)
        for step in moved:
            self.held_steps[step] = receiver_id
            self.handed_steps.append((step, member_id, receiver_id))
        return moved

    async def end_member_sessions(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Records the end; ``on_end`` sees the state at that moment (what a session end would release)."""
        self.ended_members.append(member_id)
        if self.on_end is not None:
            self.on_end(member_id)
        return sum(1 for session in self.sessions.values() if session.member_id == member_id)


class MemoryHandoffItems:
    def __init__(self) -> None:
        self.items: dict[uuid.UUID, ItemFacts] = {}
        self.responsible: dict[uuid.UUID, uuid.UUID] = {}

    def add(self, human_id: str, project_id: uuid.UUID | None) -> uuid.UUID:
        item_id = uuid.uuid5(uuid.NAMESPACE_URL, f"item:{human_id}")
        self.items[item_id] = ItemFacts(item_id, human_id, project_id)
        return item_id

    async def by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, ItemFacts]:
        return {item.human_id: item for item in self.items.values() if item.human_id in human_ids}

    async def by_id(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, ItemFacts]:
        return {key: self.items[key] for key in item_ids if key in self.items}

    async def responsible_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[uuid.UUID]:
        return sorted(
            item_id
            for item_id, responsible in self.responsible.items()
            if responsible == member_id and (project_ids is None or self.items[item_id].project_id in project_ids)
        )


class MemoryProjects:
    def __init__(self, *projects: uuid.UUID) -> None:
        self.visible: set[uuid.UUID] = set(projects)
        self.window = 16
        self.roles: dict[uuid.UUID, set[uuid.UUID]] = {}

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        return frozenset(self.visible)

    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        return ProjectRole.CONTRIBUTOR if project_id in self.visible else None

    async def window_hours(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> int:
        return self.window

    async def works_in(self, org_id: uuid.UUID, member_id: uuid.UUID) -> frozenset[uuid.UUID]:
        return frozenset(self.roles.get(member_id, ()))


@dataclass(frozen=True, slots=True)
class Delivered:
    member_id: uuid.UUID
    kind: str
    ref_id: str
    summary: str
    group_key: str | None
    ends_at: dt.datetime | None = None


@dataclass
class MemoryInbox:
    """The inbox's notify and close: one open item per delivery until its reference closes, keeping the first
    ``SUMMARY_LIMIT`` characters of a summary as ``InboxService.notify`` stores them."""

    items: list[Delivered] = field(default_factory=list[Delivered])
    closed: dict[str, uuid.UUID | None] = field(default_factory=dict[str, uuid.UUID | None])
    withdrawn_takes: list[tuple[uuid.UUID, tuple[uuid.UUID, ...] | None, str]] = field(
        default_factory=list[tuple[uuid.UUID, tuple[uuid.UUID, ...] | None, str]]
    )

    async def withdraw_takes_of(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        project_ids: Collection[uuid.UUID] | None,
        reason: str = "requester_ineligible",
    ) -> int:
        projects = tuple(sorted(project_ids)) if project_ids is not None else None
        self.withdrawn_takes.append((member_id, projects, reason))
        return 0

    async def notify(
        self,
        org_id: uuid.UUID,
        *,
        member_ids: Collection[uuid.UUID],
        kind: str,
        ref_type: str,
        ref_id: str,
        summary: str,
        project_id: uuid.UUID | None,
        group_key: str | None = None,
        exclude: uuid.UUID | None = None,
        ends_at: dt.datetime | None = None,
    ) -> Sequence[Any]:
        added = [
            Delivered(member, kind, ref_id, summary[:SUMMARY_LIMIT], group_key, ends_at)
            for member in dict.fromkeys(member_ids)
            if member != exclude
        ]
        self.items.extend(added)
        return added

    async def close(
        self, org_id: uuid.UUID, *, ref_type: str, ref_id: str, taken_by_member_id: uuid.UUID | None = None
    ) -> int:
        self.closed[ref_id] = taken_by_member_id
        return sum(1 for item in self.items if item.ref_id == ref_id)

    def of(self, member_id: uuid.UUID) -> list[Delivered]:
        return [item for item in self.items if item.member_id == member_id]
