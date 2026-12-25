"""Ports of the ledger context (layout.md, "Ports per aggregate").

The Database engineer implements the repositories, the trace graph and the interval store in
``ledger/adapters/persistence`` as pyfly ``@repository`` beans; the gateways at the end are answered by the
execution, identity and coordination contexts. Conventions of the other contexts' ports hold: every call runs in
the handler's ``@transactional`` unit, the organization is passed explicitly, ``save(record, based_on=n)`` raises
``StaleVersion`` with the stored version, and pages are ``Page`` results of a ``PageRequest``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from baton_server.journal.application.api import AsOf
from baton_server.ledger.domain.accounting import ActiveInterval
from baton_server.ledger.domain.approvals import Approval, TargetKind
from baton_server.ledger.domain.checks import Check
from baton_server.ledger.domain.findings import Citation, CitationCheck, Finding
from baton_server.ledger.domain.refs import Direction, NodeRef, Relation
from baton_server.ledger.domain.results import DatasetRef, Result, ResultKind, ResultState
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal


@dataclass(frozen=True, slots=True)
class ResultQuery:
    """Filters of ``listResults``; rows of invisible projects never return, and results without a project only
    when ``projectless`` says the reader may see them. Newest first: ``(recorded_at, id)`` descending."""

    visible_projects: frozenset[uuid.UUID]
    projectless: bool = True
    project_id: uuid.UUID | None = None
    item_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    kind: ResultKind | None = None
    state: ResultState | None = None
    unattributed: bool | None = None
    sha: str | None = None
    member_id: uuid.UUID | None = None
    member_ids: frozenset[uuid.UUID] | None = None
    """Results of any of these members, by ``member_id``'s rule (the producer's member, else whom it acted for): a
    team's work, read at once; none named, none answered."""
    since: dt.datetime | None = None
    step_id: uuid.UUID | None = None
    item_ids: frozenset[uuid.UUID] | None = None
    """Results of any of these items (a board page's cards, read at once)."""
    step_ids: frozenset[uuid.UUID] | None = None
    """Results of any of these run steps (the approval items of an inbox page, read at once)."""
    brought_by_push: bool | None = None
    """Only the commits a push brought (``Result.brought_by_push``), or with ``False`` none of them."""


class ResultRepository(Protocol):
    """With ``moment``, a read answers the results as they stood at that past moment (ADR 0036)."""

    async def get(self, org_id: uuid.UUID, result_id: uuid.UUID, *, moment: AsOf | None = None) -> Result | None: ...
    async def get_live(self, org_id: uuid.UUID, natural_key: str) -> Result | None:
        """The result of this natural key that is not superseded (``results_natural_uq``)."""
        ...

    async def add_unless_live(self, result: Result) -> bool:
        """Insert the result unless a live one has its natural key (``ON CONFLICT DO NOTHING``); True if added."""
        ...

    async def add_many_unless_live(self, results: Sequence[Result]) -> set[uuid.UUID]:
        """Insert each result unless a live one has its natural key, as ``add_unless_live`` does one; answers the ids
        of those added."""
        ...

    async def save(self, result: Result, *, based_on: int) -> None: ...
    async def many(
        self, org_id: uuid.UUID, result_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Result]: ...
    async def list(
        self, org_id: uuid.UUID, query: ResultQuery, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[Result]: ...
    async def by_nodes(
        self, org_id: uuid.UUID, refs: Collection[NodeRef], *, moment: AsOf | None = None
    ) -> Mapping[NodeRef, Result]:
        """The live result each node names: ``commit:<sha>`` and ``file:<blob hash>`` by their details (the newest
        when several repositories hold one), the others by id."""
        ...

    async def by_commit(self, org_id: uuid.UUID, sha_prefix: str, limit: int) -> Sequence[Result]:
        """Commit results whose SHA starts with the prefix, newest first."""
        ...

    async def commit_coverage(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], since: dt.datetime, *, moment: AsOf | None = None
    ) -> tuple[int, int]:
        """The journal coverage metric (R13.7, R34.5): of the live commit results recorded since ``since`` in these
        projects, how many there are and how many a session produced; as of ``moment``, those recorded by then as
        they stood then."""
        ...

    async def by_file(
        self, org_id: uuid.UUID, *, path: str | None, content_hash: str | None, limit: int
    ) -> Sequence[Result]:
        """File results of a repository-relative path or a blob hash, newest first."""
        ...

    async def commit_shas_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int) -> Sequence[str]:
        """The SHAs of the session's live commit results, oldest first (``recorded_at``, then id)."""
        ...

    async def newest_dataset_versions(
        self, org_id: uuid.UUID, datasets: Collection[DatasetRef], *, moment: AsOf | None = None
    ) -> Mapping[DatasetRef, Result]:
        """The newest live ``dataset_version`` result of each dataset (``details.dataset`` equal: namespace, name and
        partition), newest by ``(recorded_at, id)``; datasets without one are absent (R44.5)."""
        ...


@dataclass(frozen=True, slots=True)
class PushedCommit:
    """A commit a push named: its sha, and the natural key its commit result has (``commit:{repository}:{sha}``)."""

    sha: str
    natural_key: str


@dataclass(frozen=True, slots=True)
class QueuedPush:
    """The commits one ``push.intent`` batch names, with what each is recorded with: the source, the project, the
    branch and the pusher's attribution (contracts/hooks.md "Pushed commits")."""

    org_id: uuid.UUID
    source_id: uuid.UUID
    project_id: uuid.UUID
    branch: str
    pushed_by: Attribution
    commits: Sequence[PushedCommit]


@dataclass(frozen=True, slots=True)
class QueuedCommit:
    """A queued commit, as the recorder takes it."""

    source_id: uuid.UUID
    sha: str
    project_id: uuid.UUID
    branch: str
    pushed_by: Attribution


class PushedCommitQueue(Protocol):
    """The commits pushes named that wait for their commit results (``pushed_commits``, data-model.md "Ledger")."""

    async def queue(self, push: QueuedPush) -> int:
        """One statement: each commit of the push that has no live result of its natural key and is not queued yet is
        queued; answers how many were."""
        ...

    async def take(self, org_id: uuid.UUID, limit: int) -> list[QueuedCommit]:
        """The organization's recorder lock for the unit (``baton:pushed-commits:<org>``, waiting for another unit
        that holds it), then at most ``limit`` of its queued commits, oldest first."""
        ...

    async def remove(self, org_id: uuid.UUID, commits: Sequence[QueuedCommit]) -> None:
        """Delete the queued rows of these commits."""
        ...

    async def organizations(self) -> list[uuid.UUID]:
        """The organizations with a queued commit (``baton_pushed_commit_organizations()``), in a resolver unit."""
        ...


class CheckRepository(Protocol):
    async def add(self, check: Check) -> None: ...
    async def for_results(
        self, org_id: uuid.UUID, result_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, list[Check]]:
        """Each result's checks, newest first (``checks_result_ix``); as of ``moment``, those recorded by then."""
        ...

    async def many(self, org_id: uuid.UUID, check_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Check]: ...


class FindingMark(StrEnum):
    """``listFindings``' ``mark`` filter, over the citations' latest fact check outcomes."""

    SOURCE_CHANGED = "source_changed"
    """A citation whose latest outcome is changed."""
    SOURCE_MISSING = "source_missing"
    """A citation whose latest outcome is gone or unreachable."""
    UNCHECKED = "unchecked"
    """No citation has a latest outcome."""


@dataclass(frozen=True, slots=True)
class FindingQuery:
    """Filters of ``listFindings``, over the finding and its result row; rows of invisible projects never return, and
    findings without a project only when ``projectless``. Order: the result's ``recorded_at`` descending, then id."""

    visible_projects: frozenset[uuid.UUID]
    projectless: bool = True
    project_id: uuid.UUID | None = None
    item_id: uuid.UUID | None = None
    step_id: uuid.UUID | None = None
    topic: str | None = None
    cites: str | None = None
    """A citation's ``target_key``: findings that cite this source (``citations_target_ix``, R44.6)."""
    mark: FindingMark | None = None


class FindingRepository(Protocol):
    """Findings with their citations (``findings``, ``citations``, ``check_citation_outcomes``); a finding's result row
    is the ``ResultRepository``'s, recorded in the same unit first."""

    async def add(self, finding: Finding) -> None:
        """The ``findings`` row and one ``citations`` row per citation; texts as their text ids."""
        ...

    async def get(self, org_id: uuid.UUID, result_id: uuid.UUID, *, moment: AsOf | None = None) -> Finding | None:
        """With its citations in ordinal order; an erased text reads as None; as of ``moment``, the finding and its
        citations as they stood then."""
        ...

    async def many(
        self, org_id: uuid.UUID, result_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Finding]: ...
    async def list(
        self, org_id: uuid.UUID, query: FindingQuery, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[Finding]: ...
    async def citations(self, org_id: uuid.UUID, citation_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Citation]:
        """Citations by id, with the finding they belong to (``finding_result_id``)."""
        ...

    async def record_check(
        self, org_id: uuid.UUID, check_id: uuid.UUID, outcomes: Sequence[CitationCheck], latest: Sequence[Citation]
    ) -> None:
        """A fact check's ``check_citation_outcomes`` rows (the check row is the ``CheckRepository``'s, added first),
        and ``latest_outcome``, ``latest_check_id`` and ``latest_checked_at`` of the citations in ``latest`` (those an
        independent check covered)."""
        ...


class ApprovalRepository(Protocol):
    async def add(self, approval: Approval) -> None: ...
    async def for_targets(
        self,
        org_id: uuid.UUID,
        target_kind: TargetKind,
        target_ids: Collection[uuid.UUID],
        *,
        moment: AsOf | None = None,
    ) -> Mapping[uuid.UUID, list[Approval]]:
        """Each target's approvals, newest first (``approvals_target_ix``); as of ``moment``, as they stood then."""
        ...

    async def many(self, org_id: uuid.UUID, approval_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Approval]: ...


@dataclass(frozen=True, slots=True)
class TraceEdge:
    id: uuid.UUID
    org_id: uuid.UUID
    from_ref: NodeRef
    relation: Relation
    to_ref: NodeRef
    entry_id: uuid.UUID
    created_at: dt.datetime
    project_id: uuid.UUID | None = None
    plan_ref: str | None = None


@dataclass(frozen=True, slots=True)
class WalkStep:
    edge: TraceEdge
    depth: int


@dataclass(frozen=True, slots=True)
class WalkQuery:
    start: tuple[NodeRef, ...]
    direction: Direction
    hops: int
    relations: frozenset[Relation] = frozenset()
    """Empty: every relation."""
    visible_projects: frozenset[uuid.UUID] = frozenset()
    """Edges of other projects are not followed; edges without a project are."""
    stop: Callable[[frozenset[NodeRef]], Awaitable[frozenset[NodeRef]]] | None = None
    """Of the nodes a depth reaches, those the walk does not go past (the records the reader may not see): their edges
    of that depth are read, but no edge beyond them."""


class TraceGraph(Protocol):
    async def add(self, edges: Sequence[TraceEdge]) -> None:
        """Insert the edges; one already there (``trace_edges_uq``) is kept as it is."""
        ...

    async def walk(
        self, org_id: uuid.UUID, query: WalkQuery, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[WalkStep]:
        """ADR 0012's recursive walk: up follows edges from a node, down edges to it and on to who did the work
        (``Direction.DOWN``), both either way; at most
        ``hops`` deep; each edge once, at its smallest depth; paged by ``(depth, created_at, id)``; an edge that a
        ``baton:retracts`` edge names is not followed. As of ``moment``, only the edges written by then."""
        ...


@dataclass(frozen=True, slots=True)
class IntervalQuery:
    """Which intervals a figure covers; every filter given must hold (``member_ids`` and ``step_ids`` any of)."""

    session_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    step_ids: frozenset[uuid.UUID] | None = None
    item_ids: frozenset[uuid.UUID] | None = None
    member_ids: frozenset[uuid.UUID] | None = None
    agent_id: uuid.UUID | None = None
    project_ids: frozenset[uuid.UUID] | None = None


class IntervalStore(Protocol):
    async def around(
        self, org_id: uuid.UUID, session_id: uuid.UUID, at: dt.datetime
    ) -> tuple[ActiveInterval | None, ActiveInterval | None]:
        """The session's interval starting at or before ``at`` and the next one after it, both locked."""
        ...

    async def add(self, interval: ActiveInterval) -> None: ...
    async def save(self, interval: ActiveInterval) -> None: ...
    async def overlapping(
        self, org_id: uuid.UUID, query: IntervalQuery, start: dt.datetime, end: dt.datetime
    ) -> Sequence[ActiveInterval]:
        """Intervals that overlap ``[start, end)`` and match the query."""
        ...

    async def retention_cutoff(self, org_id: uuid.UUID, at: dt.datetime, months: int | None) -> dt.datetime | None:
        """The furthest of the organization's activity retention floor (the furthest cutoff its retention of ended
        sessions and active intervals applied, never lowered) and ``at`` less ``months`` calendar months, computed as
        that retention computes its cutoff from its ``now()``: in the database session's calendar, the day clamped to
        the target month's length. ``months`` is None under a legal hold, which applies no new cutoff but keeps the
        floor; None when there is neither."""
        ...


# -- gateways to other contexts ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NodeFacts:
    """What another context tells about one of its nodes, for the walk's nodes and the link check."""

    label: str
    state: str | None = None
    record_id: uuid.UUID | None = None
    """The record's UUID, the subject of an explicit link's journal entry."""
    project_id: uuid.UUID | None = None
    attribution: Attribution | None = None
    at: dt.datetime | None = None
    member_id: uuid.UUID | None = None
    """For a session: the member it worked for, so the walk applies D51."""
    ended_at: dt.datetime | None = None
    """For a session: when it ended, or None while it is live."""
    unattributed: bool = False
    """For a result: no producing session (R34.5)."""


class ImportedChecks(Protocol):
    """Whether baton verified the devkit audit records an import journaled for each item or plan, from the
    journal's ``imported.audit_record`` entries (D339, D364). Optional: while no adapter is bound, the trace answers
    no checks."""

    async def imported_checks(self, org_id: uuid.UUID, targets: Collection[str]) -> Mapping[str, tuple[bool, bool]]:
        """For each target (an item's ``T-…`` or a plan's ``P-…`` human id) that one or more of the organization's
        ``imported.audit_record`` entries name in ``payload.target``: (every one of them has ``hash_checked``,
        every one has ``link_checked``). A target no entry names is absent; an empty ``targets`` reads nothing."""
        ...


class ActivityAgents(Protocol):
    """The agent of each activity, its session's (execution's ``activity_sessions``): what an activity was
    associated with when the entry that started it names no agent, as a device token that names its session in the
    request rather than in its attribution journals it. Unknown activities are absent."""

    async def activity_agents(
        self, org_id: uuid.UUID, activity_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, uuid.UUID]: ...


class CarriedProjects(Protocol):
    """The project of each claim (coordination's), run and session (execution's) a fact's edge points to or from,
    read without a reader inside the appending transaction: a carried edge is filed under the project of the work it
    points to (D463), a decision's under its run's, and a session's ``wasInformedBy`` to a handoff of no project
    under the session's (D497). Unknown ids are absent; a known claim, run or session of no project maps to None."""

    async def claim_projects(
        self, org_id: uuid.UUID, claim_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, uuid.UUID | None]: ...

    async def run_projects(
        self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, uuid.UUID | None]: ...

    async def session_projects(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, uuid.UUID | None]: ...


class RunPlanSource(Protocol):
    """The plan of each run (execution's ``run_plans``): a decision taken in a run of a plan decides the plan too
    (ADR 0012 as amended for D1014). Runs of no plan and unknown runs are absent."""

    async def run_plans(self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]: ...


class ExecutionNodes(Protocol):
    """The execution, identity, coordination and handoffs contexts' nodes: sessions, activities, steps, runs, agents,
    devices, members, service accounts, decisions, handoffs and claims. Unknown or invisible nodes are absent."""

    async def describe(self, principal: Principal, refs: Collection[NodeRef]) -> Mapping[NodeRef, NodeFacts]: ...


@dataclass(frozen=True, slots=True)
class ProducingSession:
    """A session as a result or a check names it: whose it is and what it was doing."""

    session_id: uuid.UUID
    member_id: uuid.UUID | None
    agent_id: uuid.UUID | None
    device_id: uuid.UUID | None
    project_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class WorkSite:
    """Where an activity or a step belongs: its project and item, and the kind of work of its step."""

    project_id: uuid.UUID | None
    item_id: uuid.UUID | None
    kind_of_work: str | None = None
    activity_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class Planned:
    """An estimate to compare with actual time (R36.3): a step, a run or an item, and what its time is made of.
    ``calibrates``: whether it counts toward its kind of work's calibration, which a step of an ended run does not
    (D534)."""

    ref: NodeRef
    estimate_minutes: int | None
    kind_of_work: str | None = None
    step_ids: frozenset[uuid.UUID] = field(default_factory=frozenset[uuid.UUID])
    item_id: uuid.UUID | None = None
    calibrates: bool = True
    closed_at: dt.datetime | None = None
    """Its first close (a step's, or a run's end): the month it belongs to, and the end of the time it counts, so work
    after a reopen never moves it or adds to it (C-SN-07)."""
    project_id: uuid.UUID | None = None
    run_started_at: dt.datetime | None = None
    """When its run started, the earliest of an item's runs: no time of its steps precedes it, so a row whose run
    started before the first month the reads answer may hold time retention removes."""


class Execution(Protocol):
    """The execution context: sessions, activities, steps and runs as the ledger needs them."""

    async def session(self, principal: Principal, session_id: uuid.UUID) -> ProducingSession | None:
        """The caller's own session (its member's, for a delegated token); None for any other (a 404)."""
        ...

    async def site(
        self, principal: Principal, *, activity_id: uuid.UUID | None, step_id: uuid.UUID | None
    ) -> WorkSite | None:
        """Where a visible activity or step belongs; None when it is unknown or invisible."""
        ...

    async def run_steps(self, org_id: uuid.UUID, run_id: uuid.UUID) -> frozenset[uuid.UUID]: ...
    async def kinds_of_work(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        """The kind of work of each step that has one."""
        ...

    async def step_runs(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]:
        """The run of each of these steps that exists, in one read (``Result.run``)."""
        ...

    async def run_starts(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, dt.datetime]:
        """When the run of each of these steps started, in one read; absent for a step no run holds."""
        ...

    async def planned(
        self,
        principal: Principal,
        *,
        project_ids: Collection[uuid.UUID],
        run_id: uuid.UUID | None,
        kind_of_work: str | None,
        start: dt.datetime,
        end: dt.datetime,
    ) -> Sequence[Planned]:
        """Steps whose first close and done runs whose end fall in ``[start, end)``, with their estimates, oldest
        first: a reopened step stays in its first close's month, whatever its run's state or end (C-SN-07)."""
        ...

    async def calibration_blocks(
        self, principal: Principal, kinds: Collection[tuple[uuid.UUID | None, str]], *, end: dt.datetime
    ) -> Mapping[tuple[uuid.UUID | None, str], Sequence[Planned]]:
        """Per project and kind of work, its calibration samples of the last block of 20 complete before ``end``,
        numbered by first close from the kind's first in the project; absent before the first block completes."""
        ...


class Directory(Protocol):
    """The identity context: members, teams and the organization's size."""

    async def active_members(self, org_id: uuid.UUID) -> int: ...
    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]: ...
    async def agent_member(self, org_id: uuid.UUID, agent_id: uuid.UUID) -> uuid.UUID | None: ...
    async def agent_kinds(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        """Each found agent's host kind (``claude-code``, ``codex``, ``direct``, ``mcp:<host>``), fixed when it
        registered: what the accounting groups of agent kind are keyed by."""
        ...

    async def time_zone(self, org_id: uuid.UUID) -> str | None:
        """The organization's IANA time zone, which the accounting months follow (D986); None for UTC."""
        ...

    async def retention_months(self, org_id: uuid.UUID) -> int | None:
        """The organization's retention in months, past which its ended sessions and their active intervals are
        removed; None while a legal hold stops removal."""
        ...
