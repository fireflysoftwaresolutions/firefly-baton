"""Ports of the knowledge context (layout.md, "Ports per aggregate") and its read gateways.

The Database engineer implements ``LessonRepository`` and ``RecallMarks``. ``LessonCache`` is the per-replica cache
of active lessons (60 seconds, evicted by ``NOTIFY baton_lessons_changed``, keys starting with the organization,
C-BE-21). The gateways at the end are what the execution, coordination, handoffs and ledger contexts answer for
the briefing (R29.4) and the team views (R31): each returns records in their REST representation (``Session``,
``Handoff``, ``Conflict``, ``Decision``, ``Claim``, ``StatusBlock``, ``SessionLogLine`` of contracts/openapi.yaml),
so the briefing, the reports, REST and MCP show the same content.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from baton_server.identity.application.api import TeamRoster
from baton_server.knowledge.domain.lessons import Lesson, LessonStatus, ScopeKind
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal


@dataclass(frozen=True, slots=True)
class LessonQuery:
    """``listLessons``: global lessons, and lessons of visible projects and initiatives."""

    visible_projects: frozenset[uuid.UUID]
    visible_initiatives: frozenset[uuid.UUID] = frozenset()
    project_id: uuid.UUID | None = None
    status: LessonStatus | None = None
    scope: ScopeKind | None = None
    text: str | None = None
    """Case-insensitive match on title or human id."""
    shared: bool | None = None
    """True: recorded by a person or confirmed by one (D47); False: neither yet."""
    recorded_by_member_id: uuid.UUID | None = None
    recorded_trust: TrustLevel | None = None


class LessonRepository(Protocol):
    async def get(self, org_id: uuid.UUID, lesson_id: uuid.UUID) -> Lesson | None: ...
    async def get_by_human_id(self, org_id: uuid.UUID, human_id: str) -> Lesson | None: ...
    async def add(self, lesson: Lesson) -> None: ...
    async def save(self, lesson: Lesson, *, based_on: int) -> None: ...
    async def list(self, org_id: uuid.UUID, query: LessonQuery, page: PageRequest) -> Page[Lesson]:
        """Newest first by ``created_at``, then id ascending (the contract's ``x-baton-sort`` of ``listLessons``)."""
        ...

    async def human_ids(self, org_id: uuid.UUID, lesson_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        """The devkit ids (``L-…``) of these lessons, for answers that name a successor or a merge target."""
        ...

    async def count(self, org_id: uuid.UUID, query: LessonQuery) -> int:
        """Every lesson ``list`` would return across its pages."""
        ...

    async def active(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], initiative_ids: Collection[uuid.UUID]
    ) -> Sequence[Lesson]:
        """Open, dormant and prevented lessons that are global or of these projects and initiatives
        (``lessons_active_ix``)."""
        ...


class RecallMarks(Protocol):
    """``lesson_recall_marks``: when a session last saw each lesson (at most once an hour, R29.3)."""

    async def recent(
        self, org_id: uuid.UUID, session_id: uuid.UUID, lesson_ids: Collection[uuid.UUID], since: dt.datetime
    ) -> set[uuid.UUID]: ...
    async def mark(
        self, org_id: uuid.UUID, session_id: uuid.UUID, lesson_ids: Collection[uuid.UUID], at: dt.datetime
    ) -> None:
        """Upsert ``last_at`` for each lesson."""
        ...


class LessonCache(Protocol):
    async def get(self, org_id: uuid.UUID, key: str) -> Sequence[Lesson] | None: ...
    async def put(self, org_id: uuid.UUID, key: str, lessons: Sequence[Lesson]) -> None: ...
    async def evict(self, org_id: uuid.UUID) -> None: ...


# -- gateways to other contexts -------------------------------------------------------------------------------------


class MemberSummary(Protocol):
    @property
    def id(self) -> uuid.UUID: ...
    @property
    def display_name(self) -> str: ...
    @property
    def former(self) -> bool: ...


class AwayFacts(Protocol):
    @property
    def away(self) -> bool: ...


class PersonFacts(Protocol):
    """Identity's ``WorkFacts``: whether a person is away today."""

    @property
    def availability(self) -> AwayFacts: ...


class OrganizationFacts(Protocol):
    @property
    def time_zone(self) -> str | None: ...


class Directory(Protocol):
    """The identity context's read side (``IdentityApi``)."""

    async def members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, MemberSummary]: ...
    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]: ...
    async def team_roster(self, principal: Principal, team_id: uuid.UUID) -> TeamRoster:
        """The team's people in name order with role, capacity, agents and what this reader may see (D152)."""
        ...

    async def organization(self, org_id: uuid.UUID) -> OrganizationFacts:
        """The organization, for its time zone."""
        ...

    async def work_facts(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, PersonFacts]:
        """Capacity, capabilities and whether each active person is away today (routing, not reader-filtered)."""
        ...


@dataclass(frozen=True, slots=True)
class SessionFacts:
    id: uuid.UUID
    member_id: uuid.UUID | None
    project_id: uuid.UUID | None
    branch: str | None
    live: bool


@dataclass(frozen=True, slots=True)
class Listing:
    """Up to ``limit`` records in their REST representation and how many there are in all."""

    items: Sequence[Mapping[str, Any]]
    total: int


class Sessions(Protocol):
    """The execution context's sessions."""

    async def session_facts(self, principal: Principal, session_id: uuid.UUID) -> SessionFacts:
        """The caller's own session, or a session of the caller's member; ``NotFound`` otherwise (C-BE-12)."""
        ...


class BriefingSources(Protocol):
    """What the briefing lists besides items, notes and lessons (R29.4, R29.5, R35.8)."""

    async def pending_handoffs(self, principal: Principal, project_id: uuid.UUID | None, limit: int) -> Listing: ...
    async def accepted_handoffs(self, principal: Principal, project_id: uuid.UUID | None, limit: int) -> Listing: ...
    async def live_sessions(
        self, principal: Principal, project_id: uuid.UUID, exclude_session_id: uuid.UUID, limit: int
    ) -> Listing: ...
    async def claims_by_others(self, principal: Principal, session_id: uuid.UUID, limit: int) -> Listing:
        """Active claims of others overlapping the session's branch scope (``Conflict`` representations)."""
        ...

    async def recent_decisions(
        self, principal: Principal, project_id: uuid.UUID, since: dt.datetime, limit: int
    ) -> Listing: ...


@dataclass(frozen=True, slots=True)
class Contribution:
    """A result or handoff of a member in a project, for the standup (R31.2)."""

    id: uuid.UUID
    member_id: uuid.UUID | None
    project_id: uuid.UUID | None


class TeamViewSources(Protocol):
    """Live sessions, session lines, results and handoffs for the team views (R31)."""

    async def who(
        self, principal: Principal, project_ids: Collection[uuid.UUID], member_ids: Collection[uuid.UUID] | None
    ) -> Sequence[Mapping[str, Any]]:
        """Rows ``{"session": Session, "step": str | None, "claims": [Claim]}`` of every live session (R31.1)."""
        ...

    async def session_lines(
        self, principal: Principal, since: dt.datetime, project_ids: Collection[uuid.UUID], member_id: uuid.UUID | None
    ) -> Sequence[Mapping[str, Any]]:
        """``SessionLogLine`` representations since a time, oldest first."""
        ...

    async def results_since(
        self, principal: Principal, since: dt.datetime, project_ids: Collection[uuid.UUID], member_id: uuid.UUID | None
    ) -> Sequence[Contribution]: ...
    async def handoffs_since(
        self, principal: Principal, since: dt.datetime, project_ids: Collection[uuid.UUID], member_id: uuid.UUID | None
    ) -> Sequence[Contribution]: ...
    async def latest_status(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Mapping[str, Any]]:
        """The latest ``StatusBlock`` per project (R27.3)."""
        ...

    async def last_session_line(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Mapping[str, Any]]: ...
    async def live_places(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Mapping[str, Any]]:
        """The ``WorkPlace`` body of each live session of the project that names a place (ADR 0047)."""
        ...

    async def live_counts(self, org_id: uuid.UUID, project_id: uuid.UUID) -> tuple[int, int]:
        """``(live sessions, active claims)`` of a project, for the generated part of the note (R21.4)."""
        ...

    async def latest_commits(self, org_id: uuid.UUID, project_id: uuid.UUID, limit: int) -> Sequence[str]: ...


# -- the team view and the project overview (R31.6, R31.7, R58.9) --------------------------------------------------


@dataclass(frozen=True, slots=True)
class PersonNow:
    """One person's running steps (theirs and their agents') and each agent's live sessions as ``SessionRef``
    bodies; agents without a live session are absent."""

    steps_running: tuple[uuid.UUID, ...] = ()
    sessions_by_agent: Mapping[uuid.UUID, Sequence[Mapping[str, Any]]] = field(
        default_factory=dict[uuid.UUID, Sequence[Mapping[str, Any]]]
    )


@dataclass(frozen=True, slots=True)
class OpenStep:
    """An open step (pending, running, blocked, unverified) of a running or blocked run, with its roles."""

    step_id: uuid.UUID
    run_id: uuid.UUID
    number: int
    name: str
    state: str
    responsible: Holder | None
    accountable: uuid.UUID | None
    consulted: frozenset[Holder]
    informed: frozenset[Holder]
    project_id: uuid.UUID | None
    plan_id: uuid.UUID | None
    kind_of_work: str | None
    estimate_minutes: int | None
    version: int


@dataclass(frozen=True, slots=True)
class WaitingRequest:
    id: uuid.UUID
    created_at: dt.datetime


class WorkNowSources(Protocol):
    """What people and projects are doing now, from the contexts that hold it: execution's running steps, live
    sessions and runs, coordination's claims and the inbox's waiting requests."""

    async def team_now(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, PersonNow]: ...
    async def claims_held(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, int]: ...
    async def open_steps(self, principal: Principal, project_id: uuid.UUID) -> Sequence[OpenStep]:
        """The open steps of the project's running and blocked runs the reader may see, by run then number."""
        ...

    async def runs_active(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[uuid.UUID]: ...
    async def live_sessions(self, org_id: uuid.UUID, project_id: uuid.UUID) -> int: ...
    async def take_requests_waiting(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[WaitingRequest]: ...
    async def step_approvals_waiting(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[WaitingRequest]: ...
