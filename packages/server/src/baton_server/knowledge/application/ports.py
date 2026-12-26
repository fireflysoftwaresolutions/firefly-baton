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
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol

from baton_server.identity.application.api import TeamRoster
from baton_server.journal.application.api import AsOf
from baton_server.knowledge.domain.lessons import Lesson, LessonStatus, ScopeKind
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal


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
    """With ``moment``, a read answers the lessons as they stood at that past moment (ADR 0036)."""

    async def get(self, org_id: uuid.UUID, lesson_id: uuid.UUID, *, moment: AsOf | None = None) -> Lesson | None: ...
    async def get_by_human_id(
        self, org_id: uuid.UUID, human_id: str, *, moment: AsOf | None = None
    ) -> Lesson | None: ...
    async def add(self, lesson: Lesson) -> None: ...
    async def save(self, lesson: Lesson, *, based_on: int) -> None: ...
    async def list(
        self, org_id: uuid.UUID, query: LessonQuery, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[Lesson]:
        """Newest first by ``created_at``, then id ascending (the contract's ``x-baton-sort`` of ``listLessons``)."""
        ...

    async def human_ids(self, org_id: uuid.UUID, lesson_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        """The devkit ids (``L-…``) of these lessons, for answers that name a successor or a merge target."""
        ...

    async def count(self, org_id: uuid.UUID, query: LessonQuery, *, moment: AsOf | None = None) -> int:
        """Every lesson ``list`` would return across its pages."""
        ...

    async def active(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], initiative_ids: Collection[uuid.UUID]
    ) -> Sequence[Lesson]:
        """Open, dormant and prevented lessons that are global or of these projects and initiatives
        (``lessons_active_ix``)."""
        ...

    async def waiting(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, WaitingLessons]:
        """Of each of these projects, its lessons that wait for a person's confirmation (``Lesson.awaits_confirmation``:
        unconfirmed, and open, dormant or prevented, through ``lessons_active_ix``), in one statement; a project with
        none is absent."""
        ...

    async def lock_waiting(self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]) -> None:
        """The transaction lock of each project's lessons ask, all in one call in ascending key order (D506): a unit
        takes it among its last statements, after its journal heads, so two units never keep two asks for a member."""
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
    async def changes(self, org_id: uuid.UUID) -> int:
        """How many times the organization's lessons changed on this replica, every organization's emptying
        included: a fill reads it before it reads the lessons, and passes it to ``put``."""
        ...

    async def put(self, org_id: uuid.UUID, key: str, lessons: Sequence[Lesson], *, since: int) -> None:
        """Keep what a fill read, unless the organization's lessons changed since it read ``changes`` (``since``):
        a read that began before a lesson write committed may hold old lessons, so it keeps nothing."""
        ...

    async def evict(self, org_id: uuid.UUID) -> None: ...
    async def clear(self) -> None:
        """Every organization's entries: notifications may have been missed while the LISTEN connection was down."""
        ...


# -- the Inbox's lessons ask (D493) ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WaitingLessons:
    """A project's lessons that wait for a person's confirmation: how many, and since when the earliest has waited
    (its ``created_at``)."""

    count: int
    since: dt.datetime


@dataclass(slots=True)
class PendingAsks:
    """The projects whose lessons ask one unit of work changed, as ``(organization, project)``: each is refreshed
    once, among the unit's last statements (D506)."""

    projects: set[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=set[tuple[uuid.UUID, uuid.UUID]])


class UnitAsks(Protocol):
    """The open unit of work's pending asks (pyfly's unit, ``shared.persistence.synchronization``)."""

    def begin(self, flush: Callable[[PendingAsks], Awaitable[None]]) -> PendingAsks:
        """The open unit's pending asks; the unit's first call registers ``flush`` among its last statements,
        before its journal position."""
        ...


class AskInbox(Protocol):
    """The inbox's standing asks (``inbox.application.api.InboxApi``)."""

    async def keep_ask(
        self,
        org_id: uuid.UUID,
        *,
        ref_type: str,
        ref_id: str,
        project_id: uuid.UUID | None,
        member_ids: Collection[uuid.UUID],
        summary: str,
        since: dt.datetime,
    ) -> None:
        """One open item per member about the record, saying ``summary``, dated ``since``; the others close."""
        ...

    async def end_ask(self, org_id: uuid.UUID, *, ref_type: str, ref_id: str) -> None:
        """Every open item about the record closes."""
        ...


class OrganizationPeople(Protocol):
    """Some people's organization roles (identity's ``members``, read by name): whom a lessons ask may name."""

    async def roles_of(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, OrgRole]:
        """Each of ``member_ids`` that is an active person, with its organization role; placeholders, former members
        and unknown ids are absent."""
        ...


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
    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]: ...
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

    async def session_facts(self, principal: Principal, session_id: uuid.UUID, *, acting: bool = False) -> SessionFacts:
        """The caller's own session, or a session of the caller's member; ``NotFound`` otherwise (C-BE-12). With
        ``acting``, only a session the caller may act in (D613), for a call that writes in the session's name."""
        ...


@dataclass(frozen=True, slots=True)
class StepToResume:
    """A step of the member's that the session running it left unverified (R52.8): its number and name in its run,
    and when its newest checkpoint was recorded (None: it has none)."""

    step_id: uuid.UUID
    number: int
    name: str
    checkpoint_at: dt.datetime | None


@dataclass(frozen=True, slots=True)
class StepsToResume:
    """Up to ``limit`` unverified steps and how many there are in all."""

    items: Sequence[StepToResume]
    total: int


@dataclass(frozen=True, slots=True)
class WorkChange:
    """A change of work the session's agent is consulted or informed on (R54.3, ADR 0057 decision 3): ``kind``
    consulted or informed, ``ref`` the work, ``state`` the state it moved to (None for a change of responsible),
    ``responsible`` who holds it after a change of responsible (None: nobody, or a change of state),
    ``actor_member_id`` the person who made it, ``at`` when the journal recorded it."""

    kind: str
    ref: str
    state: str | None
    responsible: Holder | None
    actor_member_id: uuid.UUID | None
    at: dt.datetime


@dataclass(frozen=True, slots=True)
class WorkChanges:
    """Up to ``limit`` changes, newest first, and how many there are in all."""

    items: Sequence[WorkChange]
    total: int


@dataclass(frozen=True, slots=True)
class ClaimsHere:
    """``BriefingSources.claims_here``: others' claims and the member's own elsewhere."""

    others: Listing
    own: Listing


class BriefingSources(Protocol):
    """What the briefing lists besides items, notes and lessons (R29.4, R29.5, R35.8, R35.14, R52.8)."""

    async def pending_handoffs(self, principal: Principal, project_id: uuid.UUID | None, limit: int) -> Listing: ...
    async def acknowledge_handoffs(self, principal: Principal, handles: Sequence[str]) -> None:
        """A session start's briefing showed these pending handoffs (their ``hof_`` handles) to their receiver: each
        proposed one becomes acknowledged, in the start's unit."""
        ...

    async def accepted_handoffs(self, principal: Principal, project_id: uuid.UUID | None, limit: int) -> Listing: ...
    async def live_sessions(
        self, principal: Principal, project_id: uuid.UUID, exclude_session_id: uuid.UUID, limit: int
    ) -> Listing: ...
    async def recent_decisions(
        self, principal: Principal, project_id: uuid.UUID, since: dt.datetime, limit: int
    ) -> Listing: ...
    async def adopted_claims(self, principal: Principal, claim_ids: Sequence[uuid.UUID], limit: int) -> Listing:
        """The first ``limit`` of the claims the session's start adopted (claims.md P16), as ``Claim`` bodies in the
        order given, and how many it adopted: one read of those claims."""
        ...

    async def unverified_steps(self, principal: Principal, project_id: uuid.UUID, limit: int) -> StepsToResume:
        """The member's unverified steps in the project's unfinished runs (R52.8), orphaned ones included, each with
        its newest checkpoint's time, at most ``limit`` and how many there are."""
        ...

    async def agent_changes(self, principal: Principal, session_id: uuid.UUID, limit: int) -> WorkChanges:
        """The changes of work the session's agent is consulted or informed on, recorded after the start of that
        agent's previous session and up to this session's start (R54.3, R37.6, ADR 0057 decision 3): the newest
        ``limit``, newest first, and how many there are; none for the agent's first session."""
        ...

    async def claims_here(
        self, principal: Principal, session_id: uuid.UUID, project_id: uuid.UUID, branch: str | None, limit: int
    ) -> ClaimsHere:
        """The session's project's claims the briefing lists, rendered together (one read of their queues):

        - others' live claims in the project's one source whose branch scope covers ``branch`` (``Conflict``
          representations, R29.4); none when the project has no single source;
        - the member's newest live claims in the project that ``session_id`` does not hold: their other sessions'
          and connector claims and those parked for them (R41.6), as ``Claim`` bodies.

        At most ``limit`` of each, and how many there are."""
        ...


@dataclass(frozen=True, slots=True)
class JournalCoverage:
    """The journal coverage metric (R13.7, R34.5): the live commits recorded in a window and those a session made."""

    commits: int
    with_session: int

    @property
    def share(self) -> float | None:
        """``with_session`` over ``commits``, rounded half up to two decimals; None without a commit."""
        if not self.commits:
            return None
        ratio = Decimal(self.with_session) / Decimal(self.commits)
        return float(ratio.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True, slots=True)
class Contribution:
    """A result or handoff of a member in a project, for the standup (R31.2)."""

    id: uuid.UUID
    member_id: uuid.UUID | None
    project_id: uuid.UUID | None
    kind: str | None = None
    """A result's kind."""
    title: str | None = None
    """A result's title by ``ResultRef.title``'s rule, None when its details name nothing."""
    state: str | None = None
    """A handoff's state."""
    sender_id: uuid.UUID | None = None
    """A handoff's sending member, None for an integrating system."""
    receiver_id: uuid.UUID | None = None
    """A handoff's receiving member, None when it goes to a team."""
    receiver_team_id: uuid.UUID | None = None
    """A handoff's receiving team, when it goes to one."""
    item_ids: tuple[uuid.UUID, ...] = ()
    """A handoff's items, in the order it carries them."""


class TeamViewSources(Protocol):
    """Live sessions, session lines, results and handoffs for the team views (R31)."""

    async def who(
        self,
        principal: Principal,
        project_ids: Collection[uuid.UUID],
        member_ids: Collection[uuid.UUID] | None,
        *,
        claims_per_session: int | None = None,
        listed_bytes: int | None = None,
        measure: Callable[[Any], int] | None = None,
        moment: AsOf | None = None,
    ) -> Sequence[Mapping[str, Any]]:
        """Rows ``{"session": Session, "step": str | None, "run_step": RunStepRef | None, "claims": [Claim]}`` of every
        live session (R31.1, R16.24), with every claim of each, or its newest ``claims_per_session``. With
        ``listed_bytes``, the ceiling of an answer that lists each session with the claims read and cuts sessions from
        its end, the sessions past the point where the listed ones alone pass it come with no claims; ``measure``
        counts a session's entry ``{"session", "claims"}`` as that answer does, compact JSON when None. As of
        ``moment``, the sessions live then and the claims they held then, each as it stood then."""
        ...

    async def session_lines(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None,
        *,
        moment: AsOf | None = None,
    ) -> Sequence[Mapping[str, Any]]:
        """``SessionLogLine`` representations since a time, oldest first; as of ``moment``, those written by then."""
        ...

    async def journal_coverage(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        *,
        moment: AsOf | None = None,
    ) -> JournalCoverage:
        """The live commits recorded since a time in the projects the caller may see, and those a session made; as of
        ``moment``, those recorded by then (R13.7, R34.5)."""
        ...

    async def results_since(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None,
        *,
        member_ids: Collection[uuid.UUID] | None = None,
        moment: AsOf | None = None,
    ) -> Sequence[Contribution]:
        """The results recorded since a time; with ``member_ids``, only those members' (a team's), left out of the
        read before its cap and never a commit only a push brought; as of ``moment``, those recorded by then."""
        ...

    async def handoffs_since(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None,
        *,
        moment: AsOf | None = None,
    ) -> Sequence[Contribution]:
        """The handoffs created or decided since a time; as of ``moment``, as they stood then."""
        ...

    async def latest_status(
        self, principal: Principal, project_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Mapping[str, Any]]:
        """The latest ``StatusBlock`` per project (R27.3); as of ``moment``, the latest posted by then."""
        ...

    async def last_session_line(
        self, principal: Principal, project_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Mapping[str, Any]]:
        """The newest ``SessionLogLine`` per project; as of ``moment``, the newest written by then."""
        ...

    async def live_places(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[Mapping[str, Any]]:
        """The ``WorkPlace`` body of each live session of the project that names a place (ADR 0047); as of
        ``moment``, of the sessions live then."""
        ...

    async def live_counts(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> tuple[int, int]:
        """``(live sessions, active claims)`` of a project, for the generated part of the note (R21.4); as of
        ``moment``, those live then."""
        ...

    async def latest_commits(
        self, org_id: uuid.UUID, project_id: uuid.UUID, limit: int, *, moment: AsOf | None = None
    ) -> Sequence[str]:
        """The SHAs of the project's latest commit results; as of ``moment``, of those recorded by then."""
        ...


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
    item_id: uuid.UUID | None = None
    """The item its run serves; the overview names it as the reader may see it."""
    goal: TextField | None = None
    """Its run's goal."""
    waits_for: tuple[int, str] | None = None
    """The first open step it waits for while pending (D516)."""


@dataclass(frozen=True, slots=True)
class WaitingRequest:
    id: uuid.UUID
    created_at: dt.datetime


class WorkNowSources(Protocol):
    """What people and projects are doing now, from the contexts that hold it: execution's running steps, live
    sessions and runs, coordination's claims and the inbox's waiting requests."""

    async def team_now(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, PersonNow]: ...
    async def agents_at_work(
        self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        """The agents among ``agent_ids`` that ran a session in one of the projects or are responsible for an open
        step of one of their runs (R46.9, D530)."""
        ...

    async def claims_held(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, int]: ...
    async def open_steps(self, principal: Principal, project_id: uuid.UUID) -> Sequence[OpenStep]:
        """The open steps of the project's running and blocked runs the reader may see, by run then number."""
        ...

    async def runs_active(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[uuid.UUID]: ...
    async def live_sessions(self, org_id: uuid.UUID, project_id: uuid.UUID) -> int: ...
    async def take_requests_waiting(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[WaitingRequest]: ...
    async def step_approvals_waiting(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[WaitingRequest]: ...
