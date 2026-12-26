"""Ports of the inbox context (layout.md, "Ports per aggregate").

The Database engineer implements ``RequestRepository``, ``InboxRepository`` and ``MentionRepository`` in
``inbox/adapters/persistence``; the identity context's ``IdentityApi`` satisfies ``Directory``. The conventions of
``portfolio.application.ports`` hold: the caller's unit of work, the organization passed explicitly, versioned
saves raising ``StaleVersion``, texts as ``TextField`` values, ``Page`` results from ``page_of``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.inbox.domain.requests import Request, RequestState
from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.api import EvidenceKind, Verdict
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal


class Direction(StrEnum):
    SENT = "sent"
    RECEIVED = "received"


@dataclass(frozen=True, slots=True)
class RequestQuery:
    """``listRequests``: sent by ``member_id``, or received by it, its teams or its agents."""

    member_id: uuid.UUID
    direction: Direction | None = None
    team_ids: frozenset[uuid.UUID] = frozenset()
    agent_ids: frozenset[uuid.UUID] = frozenset()
    state: RequestState | None = None
    project_id: uuid.UUID | None = None


class RequestHistory(Protocol):
    """``requests`` as of a past moment (ADR 0036, R51), through the history tables, in the current reads' orders."""

    async def get(self, org_id: uuid.UUID, request_id: uuid.UUID, *, moment: AsOf) -> Request | None: ...
    async def list(self, org_id: uuid.UUID, query: RequestQuery, page: PageRequest, *, moment: AsOf) -> Page[Request]:
        """``listRequests``' filters and order at the moment."""
        ...

    async def open_about(self, org_id: uuid.UUID, subject_ref: str, *, moment: AsOf) -> Sequence[Request]:
        """The requests about one subject that were open at the moment, oldest first."""
        ...

    async def open_take_counts(
        self, org_id: uuid.UUID, subject_refs: Collection[str], *, moment: AsOf
    ) -> Mapping[str, int]:
        """How many take requests about each subject were open at the moment, in one statement."""
        ...


class DuplicateTakeRequest(Exception):  # noqa: N818 - named for the refusal, as the kernel's errors are
    """Another open take request of the same requester and unit was stored first (``requests_take_open_uq``): the
    repository's ``add`` raises it in place of the unique violation, so a race answers as the limit does."""


@dataclass(frozen=True, slots=True)
class RequestSubject:
    """What a request is about (``step:<stp_ id>`` for a run step's approval) and its project."""

    subject_ref: str | None
    project_id: uuid.UUID | None


class RequestSubjects(Protocol):
    """The subjects of many requests in one read: an inbox page's approval items name their requests by id only."""

    async def subjects(
        self, org_id: uuid.UUID, request_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, RequestSubject]:
        """The requests of these ids that exist, in one query; the others are absent."""
        ...


@dataclass(frozen=True, slots=True)
class SubjectInWords:
    """A request's subject as people name it, from the context that holds it, and the project it lies in (None for
    one in no project)."""

    words: str
    project_id: uuid.UUID | None


class SubjectWords(Protocol):
    """A request's subject named in words for baton's own summary of it: ``claim:<clm_ id>`` by the claim's resource,
    ``result:<res_ id>`` by the result's kind and title. A name, never text to show as it is: it reaches the summary
    only through ``sanitize_inline()`` in a fixed slot."""

    async def words(self, org_id: uuid.UUID, subject: str) -> SubjectInWords | None:
        """The subject in words; None for a subject of another kind, an id that does not parse, or one that names
        nothing in the organization."""
        ...


class StepRuns(Protocol):
    """The run of each run step, from the execution context: a step approval request names its step's run
    (``Request.run``)."""

    async def step_runs(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]:
        """The run of each of these steps that exists, in one read; unknown steps are absent."""
        ...


class StepMarks(Protocol):
    """``Step.marks`` of run steps, as the ledger computes them when read (R37.9, R44.4, R44.5)."""

    async def steps_marks(
        self, org_id: uuid.UUID, steps: Mapping[uuid.UUID, uuid.UUID | None]
    ) -> Mapping[uuid.UUID, list[dict[str, Any]]]:
        """The marks of each step (with its run's project), in one read for all of them; [] for a step without."""
        ...


class RequestRepository(Protocol):
    async def get(self, org_id: uuid.UUID, request_id: uuid.UUID) -> Request | None: ...
    async def add(self, request: Request) -> None:
        """Insert; a second open take request of one requester and unit raises ``DuplicateTakeRequest``."""
        ...

    async def save(self, request: Request, *, based_on: int) -> None: ...
    async def list(self, org_id: uuid.UUID, query: RequestQuery, page: PageRequest) -> Page[Request]:
        """Newest first by ``(created_at, id)``; with no direction, both sent and received."""
        ...

    async def open_about(self, org_id: uuid.UUID, subject_ref: str) -> Sequence[Request]:
        """The open requests about one subject (a run step's approval requests, ``step:<stp_ id>``), oldest first."""
        ...

    async def open_take_counts(self, org_id: uuid.UUID, subject_refs: Collection[str]) -> Mapping[str, int]:
        """How many open take requests each subject has, in one statement; a subject with none is left out."""
        ...

    async def open_takes_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> Sequence[Request]:
        """The open take requests one requester sent in a project: a person's own (no agent) or one agent's
        (``requests_take_requester_ix``), oldest first."""
        ...

    async def open_takes_by(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> Sequence[Request]:
        """The open take requests the member, or one of their agents, sent in ``project_ids`` (every project when
        None; none for an empty collection), oldest first, in one read: what a removal withdraws (D190)."""
        ...

    async def open_takes_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Request]:
        """Every open take request of a project, oldest first (an archive withdraws them)."""
        ...

    async def open_step_approvals(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Request]:
        """The project's open requests of kind approval whose subject is a run step, oldest first."""
        ...

    async def due(self, org_id: uuid.UUID, now: dt.datetime, limit: int) -> Sequence[Request]:
        """Open requests whose ``due_at`` passed, ``ORDER BY due_at FOR UPDATE SKIP LOCKED`` (the sweeper)."""
        ...


@dataclass(frozen=True, slots=True)
class InboxQuery:
    member_id: uuid.UUID
    done: bool | None = None
    kind: InboxKind | None = None
    project_id: uuid.UUID | None = None
    visible_projects: frozenset[uuid.UUID] | None = None
    """When set, items of other projects are left out (items without a project always stay)."""


class InboxRepository(Protocol):
    async def get(self, org_id: uuid.UUID, item_id: uuid.UUID) -> InboxItem | None: ...
    async def add(self, item: InboxItem) -> None: ...
    async def save(self, item: InboxItem) -> None:
        """Stores ``taken_by_member_id``, ``done_at``, ``waiting_since`` and ``ends_at`` (personal state; no
        version), and the ``summary`` and ``created_at`` a standing ask restates (D493)."""
        ...

    async def list(self, org_id: uuid.UUID, query: InboxQuery, page: PageRequest) -> Page[InboxItem]:
        """In the contract's ``x-baton-sort`` of ``listInbox`` (D196): ``waiting_since`` then ``ends_at``, both
        ascending with nulls last, then ``created_at`` newest first, then the id; ``done=True`` (the Done tab) newest
        first, then the id. ``done=False`` keeps the open items only."""
        ...

    async def open_lock_warnings(
        self, org_id: uuid.UUID, member_id: uuid.UUID, claim_id: uuid.UUID
    ) -> Sequence[InboxItem]:
        """The member's open ``lock_expiring`` items about one lock, whatever lease end each warns of."""
        ...

    async def group(self, org_id: uuid.UUID, group_key: str) -> Sequence[InboxItem]:
        """The open items of a team fan-out (``inbox_items_group_ix``)."""
        ...

    async def open_for_ref(self, org_id: uuid.UUID, ref_type: str, ref_id: str) -> Sequence[InboxItem]:
        """Open items pointing at one record (the addressees' copies of a request)."""
        ...

    async def has_open(
        self, org_id: uuid.UUID, member_id: uuid.UUID, kind: InboxKind, ref_type: str, ref_id: str
    ) -> bool: ...
    async def open_count(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int: ...


@dataclass(frozen=True, slots=True)
class MentionTarget:
    """A resolved mention: a member or a team."""

    member_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None


class MentionRepository(Protocol):
    async def replace(
        self, org_id: uuid.UUID, source_type: str, source_id: uuid.UUID, targets: Sequence[MentionTarget]
    ) -> None:
        """The mentions of one source, as of its latest text (``mentions`` rows deleted and inserted)."""
        ...

    async def for_sources(
        self, org_id: uuid.UUID, source_type: str, source_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[MentionTarget]]: ...


class MemberSummary(Protocol):
    @property
    def id(self) -> uuid.UUID: ...
    @property
    def display_name(self) -> str: ...
    @property
    def former(self) -> bool: ...


class AgentFacts(Protocol):
    """What a request to an agent reads of it (identity's ``Agent``): its person, None for a service account's, and
    its host kind (``direct`` is the person's own record, never an addressee, D729)."""

    @property
    def member_id(self) -> uuid.UUID | None: ...
    @property
    def host_kind(self) -> str: ...


@dataclass(frozen=True, slots=True)
class PersonLoad:
    """A person's open work over the projects the reader may see, and their capacity (``Load``, R59.6)."""

    open: int
    capacity: int


class RequesterLoads(Protocol):
    """The load of the people who ask to take work, as the reader may see it (R56.9): the work context counts their
    open work over the reader's projects and the identity context gives their capacity."""

    async def loads(self, reader: Principal, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, PersonLoad]:
        """Each active person's load; people baton does not know as active are absent."""
        ...


class Directory(Protocol):
    """The identity context's read side (``IdentityApi``)."""

    async def members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, MemberSummary]: ...
    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Mapping[uuid.UUID, str]: ...
    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]: ...
    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]: ...
    async def resolve_handles(
        self, org_id: uuid.UUID, handles: Collection[str], candidates: Collection[uuid.UUID] | None = None
    ) -> Mapping[str, uuid.UUID]: ...
    async def resolve_team_names(self, org_id: uuid.UUID, names: Collection[str]) -> Mapping[str, uuid.UUID]: ...
    async def agents(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, AgentFacts]:
        """The agents by id, a person's direct record included; unknown ids are absent."""
        ...

    async def agents_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[uuid.UUID]: ...


# -- run step approvals (D115, ADR 0042 decision 10, ADR 0043) ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RoleApprovals:
    """One role a step's approvals name (``requester`` or a project role) and how many approvals by its holders are
    still missing: 0 once they are given (D848)."""

    role: str
    missing: int


@dataclass(frozen=True, slots=True)
class StepApprovalState:
    """What the inbox needs of a run step that waits for its approvals, as the execution context's playbook runs
    know it: who may approve (each role its approvals name: a project role, or ``requester`` for the member who
    started the run), what counts as evidence (checks, or the step's results where it requires no check, D124) and
    how many approvals by each role's holders are missing (D848)."""

    step_id: uuid.UUID
    run_id: uuid.UUID
    project_id: uuid.UUID | None
    owner_member_id: uuid.UUID
    """The run's owner: the ``from`` of the requests baton opens, with trust system, and who gets their notices."""
    label: str
    """The step as the run names it (``6. Review and approve``), sanitized into fixed words."""
    roles: tuple[RoleApprovals, ...]
    """Each role the step's approvals name, in its order, with what is still missing of it."""
    requester_member_id: uuid.UUID | None
    kind_of_work: str | None
    requires_checks: bool
    running: bool
    given_by: frozenset[uuid.UUID] = field(default_factory=frozenset[uuid.UUID])
    """The members whose approvals count now: each meets one role (D859), so none of them may give another (D861)."""
    required_checks: tuple[str, ...] = ()
    """The kinds of check the step's definition requires; an approval names a check of one of them (R37.10)."""

    @property
    def approvals_needed(self) -> int:
        """Approvals still missing, every role's together; 0 once the step has them."""
        return sum(need.missing for need in self.roles)

    @property
    def missing_roles(self) -> tuple[str, ...]:
        """The roles whose approvals the step still needs."""
        return tuple(need.role for need in self.roles if need.missing > 0)


class StepApprovalFacts(Protocol):
    """The execution context's playbook runs, which own each step's approval facts (bound by the playbook-runs
    step; resolved only when a step approval request exists or is opened)."""

    async def step_approval(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalState | None:
        """The step's approval facts; None for a step that is not a playbook run's step."""
        ...

    async def require_approver(self, org_id: uuid.UUID, step_id: uuid.UUID, member_id: uuid.UUID | None) -> None:
        """approveStep's check of an approver, for an answer in the inbox: 403 ``forbidden`` naming in ``missing``
        the approvals the step still needs when ``member_id``'s approval would count toward none of them (D858,
        D861)."""
        ...


class StepLedger(Protocol):
    """The ledger context's step approvals (``ledger.application.api.LedgerApi``)."""

    async def approve_step(
        self,
        principal: Principal,
        *,
        step_id: uuid.UUID,
        run_id: uuid.UUID,
        project_id: uuid.UUID | None,
        kind_of_work: str | None,
        producer_member_id: uuid.UUID | None,
        producer_session_id: uuid.UUID | None,
        verdict: Verdict,
        evidence: Sequence[uuid.UUID],
        reason: str | None,
        covers_version: int | None,
        session_id: uuid.UUID | None,
        evidence_kind: EvidenceKind,
        requires_checks: bool | None,
        as_person: bool,
        required_checks: Sequence[str] = (),
    ) -> Mapping[str, Any]:
        """The approval or rejection as the contract's ``Approval``; 409 ``self-approval`` for a producer; 422 for
        an approval that names none of the ``required_checks``."""
        ...

    async def step_producers(
        self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> tuple[frozenset[uuid.UUID], frozenset[uuid.UUID]]:
        """The members and sessions that produced the step's results or the checks on them."""
        ...

    async def approver_inputs(
        self, reader: Principal, step_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID
    ) -> Mapping[str, Any] | None:
        """``ApproverInputs`` without its ``member``: what the step uses that the member wrote and what it approves
        that they produced, computed when read (R37.9, R44.7); None when ``reader`` cannot see the run's project
        now, though the request stays readable to them."""
        ...
