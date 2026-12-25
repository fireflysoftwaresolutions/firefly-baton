"""Ports of the work context (layout.md, "Ports per aggregate").

The Database engineer implements the repositories, the dependency graph and the search index in
``work/adapters/persistence``; the coordination, identity, inbox and ledger contexts satisfy the gateways at the end.
The conventions of ``portfolio.application.ports`` hold here too: the caller's unit of work, the organization passed
explicitly, ``save(record, based_on=n)`` raising ``StaleVersion`` with the stored version, ``add`` raising
``DuplicateRecord`` for a taken unique name, texts as ``TextField`` values written by ``*_text_id`` and read back
with their body, ``Page`` results from ``page_of``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from baton_server.coordination.domain.events import ItemLockChanged
from baton_server.inbox.domain.events import Decider, TakeFor
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.assignment import Assignment, Holder, WorkLimits
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal
from baton_server.work.domain.comments import Comment
from baton_server.work.domain.items import Bucket, ItemState, ItemType, Priority, WorkItem
from baton_server.work.domain.labels import Label
from baton_server.work.domain.plans import Plan, PlanKind, PlanState, Revision
from baton_server.work.domain.search import DocumentKind, SearchDocument


class DuplicateRecord(ValidationFailed):
    """A unique name the caller chose is taken (a label name)."""

    def __init__(self, pointer: str) -> None:
        super().__init__(f"{pointer.rsplit('/', 1)[-1]} is already in use.", errors=[(pointer, "already in use")])


class ItemSort(StrEnum):
    PRIORITY = "priority"  # high first, then updated_at descending
    UPDATED = "updated"  # updated_at descending
    DUE = "due"  # due_date ascending, items without a due date last
    CREATED = "created"  # created_at descending
    RANK = "rank"  # board_rank ascending (COLLATE "C"), then id: the board's shared order (D150)


@dataclass(frozen=True, slots=True)
class ItemQuery:
    """Filters of ``listItems``; ``visible`` limits rows to items of visible projects (or initiatives of them)."""

    visible_projects: frozenset[uuid.UUID]
    visible_initiatives: frozenset[uuid.UUID] = frozenset()
    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None
    state: ItemState | None = None
    open: bool | None = None
    bucket: Bucket | None = None
    assignee_member_id: uuid.UUID | None = None
    label_id: uuid.UUID | None = None
    type: ItemType | None = None
    blocked: bool | None = None
    """True: items with at least one open blocker (R25.1); False: items without one."""
    overdue_before: dt.date | None = None
    """Items whose due date is before this date and that are open."""
    parent_id: uuid.UUID | None = None
    linked_branch: str | None = None
    text: str | None = None
    """Case-insensitive match on the title or the human id."""
    sort: ItemSort = ItemSort.PRIORITY
    template_ref: str | None = None
    """Items that follow exactly this template version (``work_items_template_ix``)."""
    plan_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    assignee_team_id: uuid.UUID | None = None
    assignee_agent_id: uuid.UUID | None = None
    accountable_member_id: uuid.UUID | None = None
    unassigned: bool | None = None
    """True: items with no member, team or agent responsible; False: items with one."""
    priority: Priority | None = None
    due_before: dt.date | None = None
    """Open items whose due date is before this date (``due_within_days``)."""
    states: frozenset[ItemState] | None = None
    done_since: dt.datetime | None = None
    """A board's window: open items, and done items closed since this moment; canceled ones never."""


class AssignmentRole(StrEnum):
    """The role My work lists (``listAssignments`` ``role``)."""

    RESPONSIBLE = "responsible"
    ACCOUNTABLE = "accountable"
    CONSULTED = "consulted"
    INFORMED = "informed"


@dataclass(frozen=True, slots=True)
class HeldBy:
    """Who holds a role in a My work read: the people, agents and teams that count as the holder (a person with
    their agents, an agent alone, or a team) and the role. Only a person is ever accountable (R54.2)."""

    role: AssignmentRole
    people: frozenset[uuid.UUID] = frozenset()
    agents: frozenset[uuid.UUID] = frozenset()
    teams: frozenset[uuid.UUID] = frozenset()

    @property
    def ids(self) -> frozenset[uuid.UUID]:
        return self.people | self.agents | self.teams

    @property
    def holds_nothing(self) -> bool:
        """No unit can match: nobody named, or an accountable that is not a person."""
        return not (self.people if self.role is AssignmentRole.ACCOUNTABLE else self.ids)


@dataclass(frozen=True, slots=True)
class Seen:
    """What a reader may see of the work, the one rule My work's list, its counts and every load read (R25.7, R59.6,
    D525): items of ``projects``, and items with no project of ``initiatives``; steps of runs of ``projects``, and
    of runs in no project, which ``every_run`` sees (an admin or an auditor) and ``member_id`` sees as its owner or
    as the person responsible, themselves or through an agent, for one of its open steps at the time of the read.
    ``member_id`` is None for a token limited to some projects, which sees no run outside them."""

    projects: frozenset[uuid.UUID]
    initiatives: frozenset[uuid.UUID] = frozenset()
    member_id: uuid.UUID | None = None
    every_run: bool = False

    @property
    def nothing(self) -> bool:
        return not (self.projects or self.initiatives or self.member_id is not None or self.every_run)


@dataclass(frozen=True, slots=True)
class UnitQuery:
    """My work's units: the items and steps on which ``held`` holds its role, among those ``seen`` lets the reader
    see, narrowed to a project or a plan (a step by its run's). ``open``: items ready, in progress, blocked or in
    review (not the backlog), and steps pending, running, blocked or unverified (R57.14, R59.6)."""

    held: HeldBy
    seen: Seen
    project_id: uuid.UUID | None = None
    plan_id: uuid.UUID | None = None
    open: bool = True


class UnitKind(StrEnum):
    """A unit's kind, in My work's order: items before steps at one due date."""

    ITEM = "item"
    STEP = "step"


@dataclass(frozen=True, slots=True)
class UnitPlace:
    """A unit's place in My work's order (``x-baton-sort``: ``due_date`` ascending with undated units last, ``kind``,
    ``run``, ``number``, ``unit``): its due date (a step's is its run's item's, when the reader may see the item), its
    kind, a step's run and number, and the unit's own key (an item's human id compared byte by byte, a step's id)."""

    due_date: dt.date | None
    kind: UnitKind
    run_id: uuid.UUID | None
    number: int | None
    key: str


@dataclass(frozen=True, slots=True)
class UnitRow:
    """One unit of a page of My work, in its place: the item's or the step's id, and for a step the id of its run's
    item when the reader may see it (None otherwise, and then nothing of the item reaches the unit)."""

    place: UnitPlace
    id: uuid.UUID
    item_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class UnitCounts:
    """My work's context line (``WorkUnitCounts``, R57.16): the units every page of the read lists, items and steps
    apart, and the open work given to the holder's teams that nobody took (D472)."""

    items: int
    steps: int
    team_items: int = 0
    team_steps: int = 0


@dataclass(frozen=True, slots=True)
class ListedStep:
    """A step of My work as a page shows it, with its run's goal and the first step not yet closed that
    it waits for while pending (number and name, D516)."""

    run_id: uuid.UUID
    item_id: uuid.UUID | None
    step_id: uuid.UUID
    number: int
    name: str
    state: str
    kind_of_work: str | None
    estimate_minutes: int | None
    version: int
    responsible: Holder | None
    accountable: uuid.UUID | None
    consulted: frozenset[Holder]
    informed: frozenset[Holder]
    project_id: uuid.UUID | None
    plan_id: uuid.UUID | None
    goal: TextField | None
    waits_for: tuple[int, str] | None


class HeldUnits(Protocol):
    """My work (``listAssignments``): one order over items and steps, the page's records in batches, and its counts."""

    async def page(
        self, org_id: uuid.UUID, query: UnitQuery, *, after: UnitPlace | None, limit: int, moment: AsOf | None = None
    ) -> Sequence[UnitRow]:
        """At most ``limit`` units ``query`` names after ``after``, in My work's order; as of ``moment``, the units
        and roles as they stood then, seen by the reader's rights at the time of the read (ADR 0036)."""
        ...

    async def counts(self, org_id: uuid.UUID, query: UnitQuery, *, teams: Collection[uuid.UUID]) -> UnitCounts:
        """The units ``query`` names on every page, and the open items and steps given to ``teams`` that the reader
        may see, now."""
        ...

    async def items(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, WorkItem]:
        """The items of a page by id, as of ``moment`` too."""
        ...

    async def steps(
        self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, ListedStep]:
        """The steps of a page by id with their runs' goals and what they wait for, as of ``moment`` too."""
        ...

    async def type_names(self, org_id: uuid.UUID, keys: Collection[str]) -> Mapping[str, str]:
        """The display name the organization gives each item type key (``ItemType.name``); unknown keys are
        absent."""
        ...


@dataclass(frozen=True, slots=True)
class TitleRow:
    id: uuid.UUID
    human_id: str
    title: str


@dataclass(frozen=True, slots=True)
class ScopedTitle:
    """An item's title with the project or initiative that decides who may read it."""

    human_id: str
    title: str
    project_id: uuid.UUID | None
    initiative_id: uuid.UUID | None


class ItemTitles(Protocol):
    """Titles of items by their human ids, for the answers that name items of other records (the live board's
    pending handoffs); the reader's visibility is applied by the caller."""

    async def titles_by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, ScopedTitle]:
        """The items of these human ids that exist, in one query (``work_items`` unique on ``human_id``)."""
        ...


@dataclass(frozen=True, slots=True)
class ItemCounts:
    open: int
    now: int
    done: int


@dataclass(frozen=True, slots=True)
class BoardRow:
    """What a board groups of an item: its column, rank and the keys of its lanes (``board_rows``)."""

    id: uuid.UUID
    state: ItemState
    rank: str
    project_id: uuid.UUID | None
    plan_id: uuid.UUID | None
    milestone_id: uuid.UUID | None
    priority: Priority
    assignee_member_id: uuid.UUID | None
    assignee_agent_id: uuid.UUID | None
    assignee_team_id: uuid.UUID | None
    due_date: dt.date | None


@dataclass(frozen=True, slots=True)
class MilestoneCounts:
    """A milestone's items (R58.5): total, done, open per state and overdue."""

    total: int = 0
    done: int = 0
    open_by_state: Mapping[str, int] = dataclasses.field(default_factory=dict[str, int])
    overdue: int = 0


class WorkItemRepository(Protocol):
    async def get(self, org_id: uuid.UUID, item_id: uuid.UUID) -> WorkItem | None: ...
    async def get_by_human_id(self, org_id: uuid.UUID, human_id: str) -> WorkItem | None: ...
    async def many(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, WorkItem]: ...
    async def many_by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, WorkItem]:
        """The items of these human ids that exist, in one query (``work_items`` unique on ``human_id``)."""
        ...

    async def add(self, item: WorkItem) -> None:
        """Insert the item with its labels (``work_item_labels``)."""
        ...

    async def save(self, item: WorkItem, *, based_on: int) -> None:
        """Update the row and replace its labels, ``WHERE version = based_on``."""
        ...

    async def list(self, org_id: uuid.UUID, query: ItemQuery, page: PageRequest) -> Page[WorkItem]: ...
    async def count_matching(self, org_id: uuid.UUID, query: ItemQuery) -> int:
        """Every item the query matches across pages (listItems' total with a template or type filter)."""
        ...

    async def children(self, org_id: uuid.UUID, parent_id: uuid.UUID, page: PageRequest) -> Page[WorkItem]:
        """Direct children ordered by ``(created_at, id)``."""
        ...

    async def open_children(self, org_id: uuid.UUID, parent_id: uuid.UUID) -> Sequence[str]:
        """Human ids of the open direct children."""
        ...

    async def child_counts(self, org_id: uuid.UUID, parent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, int]:
        """Open children per parent (``WorkItem.children_open``)."""
        ...

    async def subtree_height(self, org_id: uuid.UUID, item_id: uuid.UUID) -> int:
        """Levels below the item: 0 for a leaf (a recursive query bounded to five levels)."""
        ...

    async def is_ancestor(self, org_id: uuid.UUID, ancestor_id: uuid.UUID, item_id: uuid.UUID) -> bool:
        """True when ``ancestor_id`` is on the parent chain of ``item_id``."""
        ...

    async def shift_depths(self, org_id: uuid.UUID, root_id: uuid.UUID, delta: int) -> None:
        """Add ``delta`` to the depth of every descendant of ``root_id`` (not the root itself)."""
        ...

    async def open_on_branch(self, org_id: uuid.UUID, project_id: uuid.UUID, branch: str) -> Sequence[WorkItem]:
        """Open items whose linked branch is ``branch`` (``work_items_branch_ix``)."""
        ...

    async def in_progress(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[WorkItem]: ...
    async def open_branches(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[str]:
        """Distinct linked branches of open items; as of ``moment``, of the items open then."""
        ...

    async def open_titles(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[TitleRow]: ...
    async def counts(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None) -> ItemCounts: ...
    async def initiative_counts(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> ItemCounts:
        """Items linked to the initiative (R22.3)."""
        ...

    async def now_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID], limit: int
    ) -> Page[WorkItem]:
        """The member's open items in bucket Now of those projects, priority first (the briefing, R29.4)."""
        ...

    async def set_rank(self, org_id: uuid.UUID, item_id: uuid.UUID, rank: str) -> None:
        """Write ``board_rank`` only: a position-only move changes no version (``item.reranked``, D150)."""
        ...

    async def board_rows(self, org_id: uuid.UUID, query: ItemQuery, *, limit: int) -> Sequence[BoardRow]:
        """The rows a board groups: the items the query matches in ``(board_rank, id)`` order, at most ``limit``."""
        ...

    async def milestone_counts(
        self,
        org_id: uuid.UUID,
        milestone_ids: Collection[uuid.UUID],
        *,
        today: dt.date,
        visible_projects: Collection[uuid.UUID],
    ) -> Mapping[uuid.UUID, MilestoneCounts]:
        """Each milestone's items in the visible projects (``work_items_milestone_ix``); overdue: open items due
        before ``today``. Milestones without an item are absent."""
        ...

    async def open_of(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID] | None
    ) -> Sequence[WorkItem]:
        """Open items of those projects (every project when None) whose responsible is one of these people or one
        of their agents (``assignee_member_id``), by human id: the work to hand over when people leave a team or a
        project moves."""
        ...


@dataclass(frozen=True, slots=True)
class DependencyRow:
    blocker_id: uuid.UUID
    blocked_id: uuid.UUID
    blocker_human_id: str
    blocked_human_id: str
    blocker_state: ItemState
    created_at: dt.datetime


class DependencyGraph(Protocol):
    """Blocker edges, acyclic per organization (R25.1); every change runs under ``lock``."""

    async def lock(self, org_id: uuid.UUID) -> None:
        """``pg_advisory_xact_lock(hashtextextended('baton:deps:' || org_id, 0))``; parent changes take it too."""
        ...

    async def reaches(self, org_id: uuid.UUID, start: uuid.UUID, goal: uuid.UUID) -> bool:
        """True when following ``blocker → blocked`` edges from ``start`` reaches ``goal`` (bounded to 10,000 rows)."""
        ...

    async def add(self, org_id: uuid.UUID, blocker: uuid.UUID, blocked: uuid.UUID, member_id: uuid.UUID | None) -> bool:
        """False when the edge exists."""
        ...

    async def remove(self, org_id: uuid.UUID, blocker: uuid.UUID, blocked: uuid.UUID) -> bool: ...
    async def blockers(self, org_id: uuid.UUID, item_id: uuid.UUID) -> Sequence[DependencyRow]:
        """Edges where the item is ``blocked``."""
        ...

    async def blocking(self, org_id: uuid.UUID, item_id: uuid.UUID) -> Sequence[DependencyRow]:
        """Edges where the item is ``blocker``."""
        ...

    async def open_blockers(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[str]]:
        """Human ids of each item's open blockers (``WorkItem.blocked_by_open``)."""
        ...


@dataclass(frozen=True, slots=True)
class PlanQuery:
    visible_projects: frozenset[uuid.UUID]
    visible_initiatives: frozenset[uuid.UUID] = frozenset()
    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None
    kind: PlanKind | None = None
    state: PlanState | None = None
    text: str | None = None


class PlanRepository(Protocol):
    async def get(self, org_id: uuid.UUID, plan_id: uuid.UUID) -> Plan | None:
        """The plan with its current body (``plan_revisions`` of ``current_version``), its anchors and the member of
        the last revision with a changed body (``last_revised_by_member_id``)."""
        ...

    async def many(self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Plan]:
        """The plans of ``plan_ids`` that exist, by id, in one read; no read for none."""
        ...

    async def get_by_human_id(self, org_id: uuid.UUID, human_id: str) -> Plan | None: ...
    async def get_imported_by_path(self, org_id: uuid.UUID, path: str) -> Plan | None:
        """The imported plan or doc whose ``path_hint`` is ``path`` (an unversioned devkit file has no human id)."""
        ...

    async def human_ids(self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        """The P- ids of these plans that exist, in one statement."""
        ...

    async def many_by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, Plan]:
        """The plans of these human ids that exist, with their current body, in one query."""
        ...

    async def add(self, plan: Plan, revision: Revision) -> None: ...
    async def save(self, plan: Plan, *, based_on: int, revision: Revision | None) -> None:
        """Update the plan and its anchors ``WHERE current_version = based_on``; insert ``revision`` when given."""
        ...

    async def list(self, org_id: uuid.UUID, query: PlanQuery, page: PageRequest) -> Page[Plan]:
        """Ordered by ``updated_at`` descending, then id; bodies are not needed in lists."""
        ...

    async def revisions(
        self, org_id: uuid.UUID, plan_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[Revision]:
        """Newest first."""
        ...

    async def revision(self, org_id: uuid.UUID, plan_id: uuid.UUID, version: int) -> Revision | None: ...
    async def save_settings(self, plan: Plan, *, based_on_settings: int) -> None:
        """Update the owner and the settings ``WHERE settings_version = based_on_settings`` (``StaleVersion`` with
        the stored one); never the body's ``current_version`` or its approval (R26.9)."""
        ...


@dataclass(frozen=True, slots=True)
class WipLimit:
    """A board's WIP limit of one column, optionally per lane (R57.6, D140)."""

    state: ItemState
    limit: int
    lane_limit: int | None = None
    version: int = 1


class BoardScopeKind(StrEnum):
    PROJECT = "project"
    PLAN = "plan"
    TEAM = "team"


class BoardLocks(Protocol):
    """A board's lock for the rest of the unit (``pg_advisory_xact_lock`` on the board), taken before a write of its
    limits reads them, so the version it checks and the one it writes are its own."""

    async def lock(self, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID) -> None: ...


class BoardLimitRepository(Protocol):
    """``board_wip_limits``: one row per board and column."""

    async def limits(self, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID) -> Sequence[WipLimit]:
        """The board's limits in state order."""
        ...

    async def replace(
        self, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID, limits: Sequence[WipLimit]
    ) -> int:
        """Replace the board's rows in one statement batch: rows not named are deleted; answers the new highest
        version (``BoardLimits.version``)."""
        ...


@dataclass(frozen=True, slots=True)
class LoadCount:
    """A person's open work they or their agents are responsible for, in the projects the reader may see."""

    items: int = 0
    steps: int = 0

    @property
    def open(self) -> int:
        return self.items + self.steps


class WorkLoad(Protocol):
    """Load counted when read, never stored (D152), and the item lock's renewal cause (claims.md P4)."""

    async def load(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, seen: Seen
    ) -> Mapping[uuid.UUID, LoadCount]:
        """Each person's open items and open steps (their own and their agents') that ``seen`` lets the reader see,
        by the rule My work counts with; people with nothing open are absent."""
        ...

    async def record_lock_renewal(self, org_id: uuid.UUID, item_id: uuid.UUID, cause: str) -> None:
        """``work_items.lock_renewed_by``: written in the renewal's unit, no version change."""
        ...


@dataclass(frozen=True, slots=True)
class OpenTake:
    """One open take request of a unit as a board card names it (``BoardCard.take_requested_by``, D403): the person
    who asked (the member an agent asked for, too) and the project the request was filed under."""

    requester_member_id: uuid.UUID
    project_id: uuid.UUID | None


class TakeRequesters(Protocol):
    """Who asks to take the cards of a page: the inbox's open take requests of their units, read by the table's name
    as the board reads other contexts' rows, in one statement for the page."""

    async def open_take_requests(
        self, org_id: uuid.UUID, units: Collection[str], *, moment: AsOf | None = None
    ) -> Mapping[str, Sequence[OpenTake]]:
        """Each unit's open take requests (``item:<human id>``), oldest first, now or as of ``moment``; a unit with
        none is absent."""
        ...


class LabelRepository(Protocol):
    async def list(self, org_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None) -> Page[Label]:
        """Ordered by ``(lower(name), id)``; as of ``moment``, the labels then."""
        ...

    async def add(self, label: Label) -> None:
        """Raises ``DuplicateRecord("/name")`` when ``lower(name)`` is taken."""
        ...

    async def by_keys(self, org_id: uuid.UUID, keys: Collection[str]) -> Mapping[str, Label]:
        """Labels by ``label_key(name)``."""
        ...

    async def many(self, org_id: uuid.UUID, label_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Label]: ...


class CommentRepository(Protocol):
    async def get(self, org_id: uuid.UUID, comment_id: uuid.UUID) -> Comment | None:
        """With ``mentions`` as stored in ``mentions`` (source ``comment``), members and teams."""
        ...

    async def add(self, comment: Comment) -> None: ...
    async def save(self, comment: Comment, *, based_on: int) -> None: ...
    async def for_item(
        self, org_id: uuid.UUID, item_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[Comment]:
        """Oldest first, deleted comments included (their text is not returned); as of ``moment``, the comments
        then."""
        ...

    async def items_of(self, org_id: uuid.UUID, comment_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]:
        """Each comment's item, by comment id, in one read; an id with no comment is left out."""
        ...


class WatchRepository(Protocol):
    async def add(self, org_id: uuid.UUID, item_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        """False when the member already watches the item."""
        ...

    async def remove(self, org_id: uuid.UUID, item_id: uuid.UUID, member_id: uuid.UUID) -> bool: ...
    async def watchers(self, org_id: uuid.UUID, item_id: uuid.UUID) -> Sequence[uuid.UUID]: ...
    async def watching(
        self, org_id: uuid.UUID, member_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]: ...


@dataclass(frozen=True, slots=True)
class SearchHit:
    kind: DocumentKind
    record_id: uuid.UUID
    title: str
    snippet: str
    project_id: uuid.UUID | None
    initiative_id: uuid.UUID | None
    rank: float
    item: str | None = None
    """A comment's item (``T-1``), which its hit's ref names before the comment; None for every other kind."""


class SearchIndex(Protocol):
    """``search_documents``, read only through ``baton_search_documents`` (data-model.md, "Search")."""

    async def upsert(self, org_id: uuid.UUID, document: SearchDocument) -> None: ...
    async def remove(self, org_id: uuid.UUID, kind: DocumentKind, record_id: uuid.UUID) -> None: ...
    async def search(
        self,
        org_id: uuid.UUID,
        query: str,
        *,
        project_ids: Collection[uuid.UUID],
        kinds: Collection[DocumentKind],
        limit: int,
        offset: int,
    ) -> Sequence[SearchHit]:
        """Ranked matches (``ts_rank_cd`` descending, then record id) whose project is in ``project_ids``, and matches
        without a project (initiative documents), which the caller keeps only for initiatives it may see. ``offset``
        and ``limit`` page through at most the first 100 matches."""
        ...


# -- gateways to other contexts -------------------------------------------------------------------------------------


class ItemLock(Protocol):
    """``coordination.application.api.ItemLockView``."""

    @property
    def claim_id(self) -> uuid.UUID: ...
    @property
    def item_id(self) -> uuid.UUID: ...
    @property
    def holder_member_id(self) -> uuid.UUID: ...
    @property
    def linked_branch(self) -> str | None: ...
    @property
    def lease_end(self) -> dt.datetime: ...
    @property
    def seconds_remaining(self) -> int: ...
    @property
    def last_renewed_at(self) -> dt.datetime | None: ...


@dataclass(slots=True)
class LockChanges:
    """The work item locks one unit of work ended or moved (ADR 0051 decision 5): coordination's facts by item, in
    the order they came, and, for each item the unit journaled, the lock claim its latest entry's ``after`` holds."""

    ended: dict[uuid.UUID, list[ItemLockChanged]] = dataclasses.field(
        default_factory=dict[uuid.UUID, list[ItemLockChanged]]
    )
    journaled: dict[uuid.UUID, uuid.UUID | None] = dataclasses.field(default_factory=dict[uuid.UUID, uuid.UUID | None])


class UnitLockChanges(Protocol):
    """The open unit of work's ``LockChanges``, kept for the unit's length."""

    def current(self) -> LockChanges | None:
        """The open unit's lock changes; None when it has none yet, or when no unit is open."""
        ...

    def begin(self, flush: Callable[[LockChanges], Awaitable[None]]) -> LockChanges:
        """The open unit's lock changes, begun when it had none: ``flush`` then runs among the unit's last
        statements, before its journal position, with the changes it is given no longer current."""
        ...


class ItemLocks(Protocol):
    """The coordination context's work item locks (R24): member-bound exclusive claims on ``item:`` scopes."""

    async def lock_item(
        self, principal: Principal, *, item_id: uuid.UUID, project_id: uuid.UUID, branch: str | None
    ) -> ItemLock: ...
    async def release_item_lock(self, principal: Principal, *, item_id: uuid.UUID, reason: str) -> bool: ...
    async def item_locks(
        self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, ItemLock]:
        """The live lock of each item; as of ``moment``, each as it stood then, its time remaining counted from then."""
        ...

    async def renew_lock_by_action(self, principal: Principal, *, item_id: uuid.UUID) -> bool:
        """In the unit of any write of the item: renews its lock when the writer holds it (claims.md P4)."""
        ...

    async def renew_item_lock(self, principal: Principal, *, item_id: uuid.UUID) -> object:
        """``renewItemLock``: 409 ``claim-no-longer-held`` once the lock ran out, 403 for anyone but its holder."""
        ...


class MemberSummary(Protocol):
    @property
    def id(self) -> uuid.UUID: ...
    @property
    def display_name(self) -> str: ...
    @property
    def former(self) -> bool: ...


class AgentFacts(Protocol):
    """What the assignment rule reads of an agent (identity's ``Agent``): its person, host kind (``direct`` is the
    person's own record, never a holder), capabilities and capacity."""

    @property
    def id(self) -> uuid.UUID: ...
    @property
    def member_id(self) -> uuid.UUID | None: ...
    @property
    def host_kind(self) -> str: ...
    @property
    def capabilities(self) -> tuple[str, ...]: ...
    @property
    def capacity(self) -> int: ...
    @property
    def label(self) -> str:
        """What its person calls it ("Claude Cowork"); empty when they gave it no name."""
        ...


class Availability(Protocol):
    @property
    def away(self) -> bool: ...
    @property
    def until(self) -> dt.date | None: ...


class PersonFacts(Protocol):
    """Identity's ``WorkFacts``: a person's capacity, capabilities and whether they are away today."""

    @property
    def capacity(self) -> int: ...
    @property
    def capabilities(self) -> tuple[str, ...]: ...
    @property
    def availability(self) -> Availability: ...


class OrganizationFacts(Protocol):
    @property
    def time_zone(self) -> str | None: ...


class WorkHistory(Protocol):
    """Work items with their roles and labels, plans and board limits as of a past moment (ADR 0036, R51), through
    the history tables, in the orders of the current reads."""

    async def items(self, org_id: uuid.UUID, query: ItemQuery, page: PageRequest, *, moment: AsOf) -> Page[WorkItem]:
        """``listItems``' filters and sort at the moment."""
        ...

    async def many(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID], *, moment: AsOf
    ) -> Mapping[uuid.UUID, WorkItem]: ...
    async def count_matching(self, org_id: uuid.UUID, query: ItemQuery, *, moment: AsOf) -> int:
        """Every item the query matched at ``moment``, across pages."""
        ...

    async def children(
        self, org_id: uuid.UUID, parent_id: uuid.UUID, page: PageRequest, *, moment: AsOf
    ) -> Page[WorkItem]:
        """The direct children at ``moment``, by ``(created_at, id)``."""
        ...

    async def dependencies(
        self, org_id: uuid.UUID, item_id: uuid.UUID, *, moment: AsOf
    ) -> tuple[Sequence[DependencyRow], Sequence[DependencyRow]]:
        """The item's blockers and the items it blocks at ``moment``, each oldest edge first."""
        ...

    async def board_rows(
        self, org_id: uuid.UUID, query: ItemQuery, *, limit: int, moment: AsOf
    ) -> Sequence[BoardRow]: ...
    async def plan(self, org_id: uuid.UUID, plan_id: uuid.UUID, *, moment: AsOf) -> Plan | None: ...
    async def plans(self, org_id: uuid.UUID, query: PlanQuery, page: PageRequest, *, moment: AsOf) -> Page[Plan]:
        """The plans the query matched at ``moment``, by ``updated_at`` descending then id."""
        ...

    async def plan_by_human_id(self, org_id: uuid.UUID, human_id: str, *, moment: AsOf) -> Plan | None: ...
    async def plan_human_ids(
        self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID], *, moment: AsOf
    ) -> Mapping[uuid.UUID, str]:
        """The P- ids of these plans that existed at the moment, in one statement."""
        ...

    async def board_limits(
        self, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID, *, moment: AsOf
    ) -> Sequence[WipLimit]: ...
    async def milestone_counts(
        self,
        org_id: uuid.UUID,
        milestone_ids: Collection[uuid.UUID],
        *,
        today: dt.date,
        visible_projects: Collection[uuid.UUID],
        moment: AsOf,
    ) -> Mapping[uuid.UUID, MilestoneCounts]: ...


class ItemProgress(Protocol):
    """What a work card shows of other contexts' records (``BoardCard.steps`` and ``marks``): the steps of the item's
    latest run (execution) and the marks of its results and of what they were derived from (the ledger), each in
    one read for a page."""

    async def item_steps(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, tuple[int, int]]:
        """``(done, counted)`` of each item with a run; items without one are absent."""
        ...

    async def item_marks(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID], visible_projects: frozenset[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[Mapping[str, Any]]]:
        """The ``ResultMark`` bodies of each item, over the projects the reader may see."""
        ...


class Organizations(Protocol):
    """Every organization of the deployment (``IdentityApi``), for the timers that pass over each of them."""

    async def organization_ids(self) -> list[uuid.UUID]: ...


class Directory(Protocol):
    """The identity context's read side (``IdentityApi``)."""

    async def members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, MemberSummary]: ...
    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]: ...
    async def team_members(
        self, org_id: uuid.UUID, team_id: uuid.UUID, *, working: bool = False
    ) -> Sequence[uuid.UUID]:
        """The team's members; with ``working``, only its leads and members, who do the team's work (a team viewer
        never takes it or is told of it, ADR 0048)."""
        ...

    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Mapping[uuid.UUID, Any]:
        """The member's teams (and its role in each)."""
        ...

    async def agents(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, AgentFacts]: ...
    async def work_facts(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, PersonFacts]:
        """Capacity, capabilities and availability of each active person, for routing work; never shown as is."""
        ...

    async def agents_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[uuid.UUID]:
        """The member's agents (a distribution's candidates beside their person)."""
        ...

    async def capacities_as_of(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, moment: AsOf
    ) -> Mapping[uuid.UUID, int]:
        """The capacity of each person among ``member_ids`` and of each of their agents, by member or agent id, as
        they stood at ``moment`` (a stale distribution's differences, R55.4); who did not exist then is absent."""
        ...

    async def work_limits(self, org_id: uuid.UUID) -> WorkLimits: ...
    async def organization(self, org_id: uuid.UUID) -> OrganizationFacts: ...


class MentionTarget(Protocol):
    @property
    def member_id(self) -> uuid.UUID | None: ...
    @property
    def team_id(self) -> uuid.UUID | None: ...


class Addressed(Protocol):
    @property
    def member_id(self) -> uuid.UUID | None: ...


class TakeRequest(Protocol):
    """The inbox's take request as work reads it: who asked (a person, or an agent), and its current decider."""

    @property
    def id(self) -> uuid.UUID: ...
    @property
    def from_member_id(self) -> uuid.UUID: ...
    @property
    def from_agent_id(self) -> uuid.UUID | None: ...
    @property
    def to(self) -> Addressed: ...
    @property
    def subject_ref(self) -> str | None:
        """The unit asked for: ``item:<id>`` or ``step:<stp_ id>``."""
        ...

    @property
    def project_id(self) -> uuid.UUID | None: ...


class Inbox(Protocol):
    """The inbox context's delivery (``inbox.application.api.InboxApi``): mentions (R37.4), notifications (R37.5)
    and take requests (D139)."""

    async def open_take(
        self,
        principal: Principal,
        *,
        unit: str,
        title: str,
        project_id: uuid.UUID | None,
        decider: Decider,
        take_for: TakeFor,
        note: str | None,
    ) -> TakeRequest: ...
    async def open_takes(self, org_id: uuid.UUID, unit: str, *, moment: AsOf | None = None) -> Sequence[TakeRequest]:
        """The unit's open take requests, oldest first: now, or as of ``moment``."""
        ...

    async def open_take_counts(
        self, org_id: uuid.UUID, units: Collection[str], *, moment: AsOf | None = None
    ) -> Mapping[str, int]:
        """How many open take requests each of these units has, now or as of ``moment``, in one statement; a unit
        with none is left out."""
        ...

    async def open_takes_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> Sequence[uuid.UUID]: ...
    async def withdraw_takes(self, org_id: uuid.UUID, unit: str, *, reason: str, words: str | None = None) -> int:
        """baton withdraws the unit's open take requests with ``reason``, each requester told why in ``words`` or the
        reason's own; answers how many."""
        ...

    async def withdraw_takes_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID, *, reason: str) -> int: ...
    async def open_takes_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[TakeRequest]:
        """Every open take request of a project, oldest first."""
        ...

    async def pass_take_on(self, org_id: uuid.UUID, request_id: uuid.UUID, decider: Decider) -> TakeRequest:
        """baton passes an open take request to the next decider (``request.passed``, R56.3)."""
        ...

    async def request_bodies(self, org_id: uuid.UUID, requests: Sequence[Any]) -> list[dict[str, Any]]:
        """The contract's ``Request`` bodies (a take's answer carries its request)."""
        ...

    async def mention(
        self,
        principal: Principal,
        *,
        source_type: str,
        source_id: uuid.UUID,
        text: str,
        project_id: uuid.UUID | None,
        ref: str,
        written: str | None = None,
    ) -> Sequence[MentionTarget]:
        """Resolve ``@handle`` and ``@team-name`` in ``text``, the source's whole text, record its mentions, and notify
        the people named in ``written``, the part just saved (the whole text when ``None``)."""
        ...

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
        reason: str | None = None,
        reason_author_member_id: uuid.UUID | None = None,
    ) -> object:
        """One inbox item per member; work does not read what was delivered. ``reason``: a person's text for the
        change, with its author, kept beside the summary, never inside it (D258)."""
        ...


class MergeEvidence(Protocol):
    """The ledger context's results for a reported merge (R24.7): one result per merge, linked to its items."""

    async def record_merge(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        branch: str,
        merge_commit: str,
        pull_request: str | None,
        item_ids: Sequence[uuid.UUID],
    ) -> Sequence[uuid.UUID]: ...


class SpentTime(Protocol):
    """The ledger's accounting: active minutes spent on items (R25.3, R36), as the reader may see them; None where
    the time covers fewer than 3 people and none of it is the reader's (D21, EC-42)."""

    async def spent_minutes(
        self, principal: Principal, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, int | None]: ...


class DoneRequirements(Protocol):
    """The execution context's single-step procedure: what an item's template still requires before it is done."""

    async def missing_for_done(
        self,
        org_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        project_id: uuid.UUID | None,
        template_ref: str,
        requester: uuid.UUID | None,
    ) -> Sequence[str]:
        """Each required check and approval the item still lacks, named; empty when it may be done (R41.4)."""
        ...


class Sessions(Protocol):
    """The execution context's sessions: the branch a session works on, for ``start`` without a branch (R24.1)."""

    async def session_branch(self, principal: Principal, session_id: uuid.UUID) -> str | None:
        """The caller's own session's current branch; ``NotFound`` for a session that is not the caller's."""
        ...


class RunStep(Protocol):
    """Execution's ``PlanStep``: a step of one of the plan's runs, with its roles."""

    @property
    def run_id(self) -> uuid.UUID: ...
    @property
    def item_id(self) -> uuid.UUID | None: ...
    @property
    def step_id(self) -> uuid.UUID: ...
    @property
    def number(self) -> int: ...
    @property
    def name(self) -> str: ...
    @property
    def state(self) -> str: ...
    @property
    def kind_of_work(self) -> str | None: ...
    @property
    def estimate_minutes(self) -> int | None: ...
    @property
    def version(self) -> int: ...
    @property
    def responsible(self) -> Holder | None: ...
    @property
    def accountable(self) -> uuid.UUID | None: ...
    @property
    def consulted(self) -> frozenset[Holder]: ...
    @property
    def informed(self) -> frozenset[Holder]: ...
    @property
    def project_id(self) -> uuid.UUID | None: ...


class RunWork(Protocol):
    @property
    def steps(self) -> Sequence[RunStep]: ...
    @property
    def run_ids(self) -> Sequence[uuid.UUID]: ...


class PlanRuns(Protocol):
    """The execution context's runs of a plan (``ExecutionApi``), bound when first used."""

    async def plan_steps(self, principal: Principal, plan_id: uuid.UUID, *, moment: AsOf | None = None) -> RunWork:
        """The plan's steps and runs, now or as of ``moment``."""
        ...

    async def move_runs_to_plan(
        self,
        principal: Principal,
        run_ids: Sequence[uuid.UUID],
        plan_id: uuid.UUID | None,
        *,
        reason: TextField,
        within: Collection[uuid.UUID] | None,
        leaving: uuid.UUID | None,
    ) -> Sequence[uuid.UUID]:
        """The runs into the plan ``plan_id``, or out of their plan (None), in the order given: 404 for a run the
        caller may not see, 403 to a viewer of its project, and 422 at ``/runs/{n}`` for a run of a project outside
        ``within`` (the plan's project, or its initiative's member projects) or, with ``leaving``, a run that is not
        in that plan; None checks neither."""
        ...

    async def assign_step_for_distribution(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        responsible: Holder | None,
        *,
        reason: TextField | None,
        distribution_id: uuid.UUID,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
        tell: bool = True,
    ) -> Assignment:
        """A distribution's change of one step's responsible through execution's rule, with the apply's reason and
        confirmation; ``tell`` False leaves the notice to the distribution's one entry per person (R55.5)."""
        ...


@dataclass(frozen=True, slots=True)
class RoleNotice:
    """A journaled change of an item or a run's step an agent is consulted or informed on (R54.3, ADR 0057 decision
    3): ``kind`` consulted for its start, informed for any change of its state or responsible; ``ref`` the item's
    human id or the step's ``stp_`` id; ``state`` the state it moved to (None for a change of responsible),
    ``responsible`` who holds it after a change of responsible (None: nobody, or a change of state),
    ``actor_member_id`` the person the entry names."""

    kind: str
    ref: str
    state: str | None
    responsible: Holder | None
    actor_member_id: uuid.UUID | None
    at: dt.datetime


class RoleNotices(Protocol):
    """The journal's changes of the items an agent holds a role on, for its briefing (ADR 0057 decision 3)."""

    async def agent_notices(
        self,
        org_id: uuid.UUID,
        agent_id: uuid.UUID,
        project_ids: Collection[uuid.UUID],
        since: dt.datetime,
        until: dt.datetime,
        limit: int,
    ) -> tuple[list[RoleNotice], int]:
        """Of the projects' items and runs' steps the agent is consulted or informed on, the changes whose journal
        entries were recorded after ``since`` and up to ``until``: a consulted agent the start, an informed one every
        change of state or responsible; the newest ``limit`` of both together, newest first, the entry id last, and
        how many there are."""
        ...
