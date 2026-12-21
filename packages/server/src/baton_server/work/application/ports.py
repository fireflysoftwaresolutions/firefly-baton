"""Ports of the work context (layout.md, "Ports per aggregate").

The Database engineer implements the repositories, the dependency graph and the search index in
``work/adapters/persistence``; the coordination, identity, inbox and ledger contexts satisfy the gateways at the end.
The conventions of ``portfolio.application.ports`` hold here too: the caller's unit of work, the organization passed
explicitly, ``save(record, based_on=n)`` raising ``StaleVersion`` with the stored version, ``add`` raising
``DuplicateRecord`` for a taken unique name, texts as ``TextField`` values written by ``*_text_id`` and read back
with their body, ``Page`` results from ``page_of``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal
from baton_server.work.domain.comments import Comment
from baton_server.work.domain.items import Bucket, ItemState, ItemType, WorkItem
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


@dataclass(frozen=True, slots=True)
class TitleRow:
    id: uuid.UUID
    human_id: str
    title: str


@dataclass(frozen=True, slots=True)
class ItemCounts:
    open: int
    now: int
    done: int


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
    async def open_branches(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[str]:
        """Distinct linked branches of open items."""
        ...

    async def open_titles(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[TitleRow]: ...
    async def counts(self, org_id: uuid.UUID, project_id: uuid.UUID) -> ItemCounts: ...
    async def initiative_counts(self, org_id: uuid.UUID, initiative_id: uuid.UUID) -> ItemCounts:
        """Items linked to the initiative (R22.3)."""
        ...

    async def now_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID], limit: int
    ) -> Page[WorkItem]:
        """The member's open items in bucket Now of those projects, priority first (the briefing, R29.4)."""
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

    async def get_by_human_id(self, org_id: uuid.UUID, human_id: str) -> Plan | None: ...
    async def get_imported_by_path(self, org_id: uuid.UUID, path: str) -> Plan | None:
        """The imported plan or doc whose ``path_hint`` is ``path`` (an unversioned devkit file has no human id)."""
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

    async def revisions(self, org_id: uuid.UUID, plan_id: uuid.UUID, page: PageRequest) -> Page[Revision]:
        """Newest first."""
        ...

    async def revision(self, org_id: uuid.UUID, plan_id: uuid.UUID, version: int) -> Revision | None: ...


class LabelRepository(Protocol):
    async def list(self, org_id: uuid.UUID, page: PageRequest) -> Page[Label]:
        """Ordered by ``(lower(name), id)``."""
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
    async def for_item(self, org_id: uuid.UUID, item_id: uuid.UUID, page: PageRequest) -> Page[Comment]:
        """Oldest first, deleted comments included (their text is not returned)."""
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


class ItemLocks(Protocol):
    """The coordination context's work item locks (R24): member-bound exclusive claims on ``item:`` scopes."""

    async def lock_item(
        self, principal: Principal, *, item_id: uuid.UUID, project_id: uuid.UUID, branch: str | None
    ) -> ItemLock: ...
    async def release_item_lock(self, principal: Principal, *, item_id: uuid.UUID, reason: str) -> bool: ...
    async def item_locks(self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID]) -> Mapping[uuid.UUID, ItemLock]: ...


class MemberSummary(Protocol):
    @property
    def id(self) -> uuid.UUID: ...
    @property
    def display_name(self) -> str: ...
    @property
    def former(self) -> bool: ...


class Directory(Protocol):
    """The identity context's read side (``IdentityApi``)."""

    async def members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, MemberSummary]: ...
    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]: ...
    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]: ...


class MentionTarget(Protocol):
    @property
    def member_id(self) -> uuid.UUID | None: ...
    @property
    def team_id(self) -> uuid.UUID | None: ...


class Inbox(Protocol):
    """The inbox context's delivery (``inbox.application.api.InboxApi``): mentions (R37.4) and notifications (R37.5)."""

    async def mention(
        self,
        principal: Principal,
        *,
        source_type: str,
        source_id: uuid.UUID,
        text: str,
        project_id: uuid.UUID | None,
        ref: str,
    ) -> Sequence[MentionTarget]:
        """Resolve ``@handle`` and ``@team-name`` in ``text``, record the mentions, notify the people named."""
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
    ) -> object:
        """One inbox item per member; work does not read what was delivered."""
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


class Sessions(Protocol):
    """The execution context's sessions: the branch a session works on, for ``start`` without a branch (R24.1)."""

    async def session_branch(self, principal: Principal, session_id: uuid.UUID) -> str | None:
        """The caller's own session's current branch; ``NotFound`` for a session that is not the caller's."""
        ...
