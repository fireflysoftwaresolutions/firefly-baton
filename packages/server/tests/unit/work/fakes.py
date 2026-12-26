"""In-memory work ports with the database's rules, a coordination double holding item locks, an inbox recorder."""

import asyncio
import copy
import dataclasses
import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence

from baton_protocol.problems import ProblemType
from baton_server.inbox.domain.events import Decider
from baton_server.journal.application.api import AsOf, JournalExtent
from baton_server.shared.kernel.errors import Conflict, Forbidden, StaleVersion
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.ports import (
    AssignmentRole,
    BoardRow,
    BoardScopeKind,
    DependencyRow,
    DuplicateRecord,
    HeldBy,
    ItemCounts,
    ItemQuery,
    ListedStep,
    LoadCount,
    LockChanges,
    MilestoneCounts,
    OpenTake,
    PlanQuery,
    ScopedTitle,
    SearchHit,
    Seen,
    TitleRow,
    UnitCounts,
    UnitKind,
    UnitPlace,
    UnitQuery,
    UnitRow,
    WipLimit,
)
from baton_server.work.domain.comments import Comment
from baton_server.work.domain.items import ItemState, WorkItem
from baton_server.work.domain.labels import Label, label_key
from baton_server.work.domain.plans import Plan, Revision
from baton_server.work.domain.search import DocumentKind, SearchDocument

POSITIONS_START = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.UTC)


class MemoryPositions:
    """The journal's positions in a test: the head is ``head``; position n committed n minutes after
    ``POSITIONS_START``, so a read ``as_of`` a position answers that moment."""

    def __init__(self, head: int = 9) -> None:
        self.head_position = head

    async def commit_position(self) -> int:
        raise AssertionError("a read commits no position")

    async def head(self, org_id: uuid.UUID) -> int:
        return self.head_position

    async def extent(self, org_id: uuid.UUID) -> JournalExtent:
        return JournalExtent(self.head_position, 1, POSITIONS_START + dt.timedelta(minutes=1))

    async def resolve(self, org_id: uuid.UUID, as_of: int | dt.datetime) -> AsOf:
        position = as_of if isinstance(as_of, int) else int((as_of - POSITIONS_START).total_seconds() // 60)
        return AsOf(position, POSITIONS_START + dt.timedelta(minutes=position), self.head_position)


def _from_cursor[T](rows: list[T], page: PageRequest) -> list[T]:
    if page.after is None:
        return rows
    ids = [getattr(row, "id", None) for row in rows]
    return rows[ids.index(page.after.id) + 1 :] if page.after.id is not None and page.after.id in ids else rows


class MemoryItems:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, WorkItem] = {}

    def stored(self, human_id: str) -> WorkItem:
        """The stored row of an item, as the database holds it."""
        return next(item for item in self.rows.values() if item.human_id == human_id)

    async def get(self, org_id: uuid.UUID, item_id: uuid.UUID) -> WorkItem | None:
        return copy.deepcopy(self.rows.get(item_id))

    async def get_by_human_id(self, org_id: uuid.UUID, human_id: str) -> WorkItem | None:
        return next((copy.deepcopy(i) for i in self.rows.values() if i.human_id == human_id), None)

    async def many_by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, WorkItem]:
        wanted = set(human_ids)
        return {i.human_id: copy.deepcopy(i) for i in self.rows.values() if i.org_id == org_id and i.human_id in wanted}

    async def titles_by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, ScopedTitle]:
        found = await self.many_by_human_id(org_id, human_ids)
        return {ref: ScopedTitle(ref, i.title, i.project_id, i.initiative_id) for ref, i in found.items()}

    async def many(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, WorkItem]:
        return {i: copy.deepcopy(self.rows[i]) for i in item_ids if i in self.rows}

    async def add(self, item: WorkItem) -> None:
        stored = copy.deepcopy(item)
        if stored.board_rank is None:  # the column default ranks a new item after every other
            stored.board_rank = f"z{len(self.rows):06d}"
            item.board_rank = stored.board_rank
        self.rows[item.id] = stored

    async def set_rank(self, org_id: uuid.UUID, item_id: uuid.UUID, rank: str) -> None:
        self.rows[item_id].board_rank = rank

    async def board_rows(self, org_id: uuid.UUID, query: ItemQuery, *, limit: int) -> Sequence[BoardRow]:
        ranked = sorted(self._matching(query), key=lambda i: (i.board_rank or "", i.id))
        return [
            BoardRow(
                i.id,
                i.state,
                i.board_rank or "",
                i.project_id,
                i.plan_id,
                i.milestone_id,
                i.priority,
                i.assignee_member_id,
                i.assignee_agent_id,
                i.assignee_team_id,
                i.due_date,
            )
            for i in ranked[:limit]
        ]

    async def milestone_counts(
        self,
        org_id: uuid.UUID,
        milestone_ids: Collection[uuid.UUID],
        *,
        today: dt.date,
        visible_projects: Collection[uuid.UUID],
    ) -> Mapping[uuid.UUID, MilestoneCounts]:
        found: dict[uuid.UUID, MilestoneCounts] = {}
        for milestone in milestone_ids:
            items = [i for i in self.rows.values() if i.milestone_id == milestone and i.project_id in visible_projects]
            if not items:
                continue
            by_state: dict[str, int] = {}
            for i in items:
                if i.state.open:
                    by_state[i.state.value] = by_state.get(i.state.value, 0) + 1
            overdue = sum(1 for i in items if i.state.open and i.due_date is not None and i.due_date < today)
            done = sum(1 for i in items if i.state.value == "done")
            found[milestone] = MilestoneCounts(len(items), done, by_state, overdue)
        return found

    async def open_of(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID] | None
    ) -> Sequence[WorkItem]:
        return sorted(
            (
                copy.deepcopy(i)
                for i in self.rows.values()
                if i.state.open
                and i.assignee_member_id in member_ids
                and (project_ids is None or i.project_id in project_ids)
            ),
            key=lambda i: i.human_id,
        )

    async def save(self, item: WorkItem, *, based_on: int) -> None:
        if self.rows[item.id].version != based_on:
            raise StaleVersion(self.rows[item.id].version)
        self.rows[item.id] = copy.deepcopy(item)

    def _matching(self, query: ItemQuery) -> list[WorkItem]:
        def keep(i: WorkItem) -> bool:
            visible = i.project_id in query.visible_projects or (
                i.project_id is None and i.initiative_id in query.visible_initiatives
            )
            return (
                visible
                and (query.project_id is None or i.project_id == query.project_id)
                and (query.state is None or i.state is query.state)
                and (query.open is None or i.state.open == query.open)
                and (query.bucket is None or i.bucket is query.bucket)
                and (query.assignee_member_id is None or i.assignee_member_id == query.assignee_member_id)
                and (query.label_id is None or query.label_id in i.labels)
                and (query.type is None or i.type == query.type)
                and (query.template_ref is None or i.template_ref == query.template_ref)
                and (query.parent_id is None or i.parent_id == query.parent_id)
                and (query.linked_branch is None or i.linked_branch == query.linked_branch)
                and (query.text is None or query.text.lower() in (i.human_id + " " + i.title).lower())
                and (query.plan_id is None or i.plan_id == query.plan_id)
                and (query.milestone_id is None or i.milestone_id == query.milestone_id)
                and (query.assignee_team_id is None or i.assignee_team_id == query.assignee_team_id)
                and (query.assignee_agent_id is None or i.assignee_agent_id == query.assignee_agent_id)
                and (query.accountable_member_id is None or i.accountable_member_id == query.accountable_member_id)
                and (query.unassigned is None or (i.responsible is None) == query.unassigned)
                and (query.priority is None or i.priority is query.priority)
                and (query.states is None or i.state in query.states)
                and (
                    query.due_before is None
                    or (i.state.open and i.due_date is not None and i.due_date < query.due_before)
                )
                and (
                    query.done_since is None
                    or i.state.open
                    or (i.state.value == "done" and i.closed_at is not None and i.closed_at >= query.done_since)
                )
            )

        rows = [copy.deepcopy(i) for i in self.rows.values() if keep(i)]
        if query.sort.value == "rank":
            return sorted(rows, key=lambda i: (i.board_rank or "", i.id))
        return sorted(rows, key=lambda i: (i.created_at, i.id))

    async def list(self, org_id: uuid.UUID, query: ItemQuery, page: PageRequest) -> Page[WorkItem]:
        rows = _from_cursor(self._matching(query), page)
        return page_of(rows[: page.limit + 1], page, lambda i: Cursor((None,), i.id))

    async def count_matching(self, org_id: uuid.UUID, query: ItemQuery) -> int:
        return len(self._matching(query))

    async def children(self, org_id: uuid.UUID, parent_id: uuid.UUID, page: PageRequest) -> Page[WorkItem]:
        rows = sorted((copy.deepcopy(i) for i in self.rows.values() if i.parent_id == parent_id), key=lambda i: i.id)
        return page_of(_from_cursor(rows, page)[: page.limit + 1], page, lambda i: Cursor((None,), i.id))

    async def open_children(self, org_id: uuid.UUID, parent_id: uuid.UUID) -> Sequence[str]:
        return [i.human_id for i in self.rows.values() if i.parent_id == parent_id and i.state.open]

    async def child_counts(self, org_id: uuid.UUID, parent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, int]:
        return {p: len([i for i in self.rows.values() if i.parent_id == p and i.state.open]) for p in parent_ids}

    async def subtree_height(self, org_id: uuid.UUID, item_id: uuid.UUID) -> int:
        kids = [i for i in self.rows.values() if i.parent_id == item_id]
        return 0 if not kids else 1 + max([await self.subtree_height(org_id, k.id) for k in kids])

    async def is_ancestor(self, org_id: uuid.UUID, ancestor_id: uuid.UUID, item_id: uuid.UUID) -> bool:
        current = self.rows.get(item_id)
        while current is not None and current.parent_id is not None:
            if current.parent_id == ancestor_id:
                return True
            current = self.rows.get(current.parent_id)
        return False

    async def shift_depths(self, org_id: uuid.UUID, root_id: uuid.UUID, delta: int) -> None:
        for child in [i for i in self.rows.values() if i.parent_id == root_id]:
            child.depth += delta
            await self.shift_depths(org_id, child.id, delta)

    async def open_on_branch(self, org_id: uuid.UUID, project_id: uuid.UUID, branch: str) -> Sequence[WorkItem]:
        return [
            copy.deepcopy(i)
            for i in self.rows.values()
            if i.project_id == project_id and i.linked_branch == branch and i.state.open
        ]

    async def in_progress(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[WorkItem]:
        return [
            copy.deepcopy(i)
            for i in self.rows.values()
            if i.project_id == project_id and i.state.value == "in_progress"
        ]

    async def open_branches(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[str]:
        return sorted(
            {
                i.linked_branch
                for i in self.rows.values()
                if i.project_id == project_id and i.state.open and i.linked_branch
            }
        )

    async def open_titles(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[TitleRow]:
        return [
            TitleRow(i.id, i.human_id, i.title)
            for i in self.rows.values()
            if i.project_id == project_id and i.state.open
        ]

    async def counts(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None) -> ItemCounts:
        mine = [i for i in self.rows.values() if i.project_id == project_id]
        return ItemCounts(
            len([i for i in mine if i.state.open]),
            len([i for i in mine if i.state.open and i.bucket.value == "now"]),
            len([i for i in mine if i.state.value == "done"]),
        )

    async def initiative_counts(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> ItemCounts:
        mine = [i for i in self.rows.values() if i.initiative_id == initiative_id]
        return ItemCounts(len([i for i in mine if i.state.open]), 0, len([i for i in mine if i.state.value == "done"]))

    async def now_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID], limit: int
    ) -> Page[WorkItem]:
        mine = [
            copy.deepcopy(i)
            for i in self.rows.values()
            if i.assignee_member_id == member_id
            and i.project_id in project_ids
            and i.state.open
            and i.bucket.value == "now"
        ]
        return Page(mine[:limit], "more" if len(mine) > limit else None)


class MemoryGraph:
    def __init__(self, items: MemoryItems) -> None:
        self.edges: dict[tuple[uuid.UUID, uuid.UUID], dt.datetime] = {}
        self.locked = 0
        self._items = items

    async def lock(self, org_id: uuid.UUID) -> None:
        self.locked += 1

    async def reaches(self, org_id: uuid.UUID, start: uuid.UUID, goal: uuid.UUID) -> bool:
        frontier, seen = [start], set[uuid.UUID]()
        while frontier:
            node = frontier.pop()
            if node == goal:
                return True
            seen.add(node)
            frontier.extend(b for (a, b) in self.edges if a == node and b not in seen)
        return False

    async def add(self, org_id: uuid.UUID, blocker: uuid.UUID, blocked: uuid.UUID, member_id: uuid.UUID | None) -> bool:
        if self.locked == 0:
            raise AssertionError("dependency edges change only under the dependency lock")
        if (blocker, blocked) in self.edges:
            return False
        self.edges[(blocker, blocked)] = dt.datetime(2026, 12, 21, tzinfo=dt.UTC)
        return True

    async def remove(self, org_id: uuid.UUID, blocker: uuid.UUID, blocked: uuid.UUID) -> bool:
        return self.edges.pop((blocker, blocked), None) is not None

    def _row(self, blocker: uuid.UUID, blocked: uuid.UUID) -> DependencyRow:
        a, b = self._items.rows[blocker], self._items.rows[blocked]
        return DependencyRow(blocker, blocked, a.human_id, b.human_id, a.state, self.edges[(blocker, blocked)])

    async def blockers(self, org_id: uuid.UUID, item_id: uuid.UUID) -> Sequence[DependencyRow]:
        return [self._row(a, b) for (a, b) in self.edges if b == item_id]

    async def blocking(self, org_id: uuid.UUID, item_id: uuid.UUID) -> Sequence[DependencyRow]:
        return [self._row(a, b) for (a, b) in self.edges if a == item_id]

    async def open_blockers(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[str]]:
        return {
            item: [
                self._items.rows[a].human_id for (a, b) in self.edges if b == item and self._items.rows[a].state.open
            ]
            for item in item_ids
        }


class MemoryLabels:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Label] = {}

    async def list(self, org_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None) -> Page[Label]:
        rows = sorted(self.rows.values(), key=lambda label: (label_key(label.name), label.id))
        return page_of(_from_cursor(rows, page)[: page.limit + 1], page, lambda label: Cursor((None,), label.id))

    async def add(self, label: Label) -> None:
        if any(label_key(other.name) == label_key(label.name) for other in self.rows.values()):
            raise DuplicateRecord("/name")
        self.rows[label.id] = label

    async def by_keys(self, org_id: uuid.UUID, keys: Collection[str]) -> Mapping[str, Label]:
        return {label_key(label.name): label for label in self.rows.values() if label_key(label.name) in keys}

    async def many(self, org_id: uuid.UUID, label_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Label]:
        return {label_id: self.rows[label_id] for label_id in label_ids if label_id in self.rows}


class MemoryComments:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Comment] = {}

    async def get(self, org_id: uuid.UUID, comment_id: uuid.UUID) -> Comment | None:
        return copy.deepcopy(self.rows.get(comment_id))

    async def add(self, comment: Comment) -> None:
        self.rows[comment.id] = copy.deepcopy(comment)

    async def save(self, comment: Comment, *, based_on: int) -> None:
        if self.rows[comment.id].version != based_on:
            raise StaleVersion(self.rows[comment.id].version)
        self.rows[comment.id] = copy.deepcopy(comment)

    async def for_item(
        self, org_id: uuid.UUID, item_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[Comment]:
        rows = sorted((c for c in self.rows.values() if c.item_id == item_id), key=lambda c: (c.created_at, c.id))
        return page_of(_from_cursor(rows, page)[: page.limit + 1], page, lambda c: Cursor((None,), c.id))

    async def items_of(self, org_id: uuid.UUID, comment_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        return {c: self.rows[c].item_id for c in comment_ids if c in self.rows}


class MemoryWatches:
    def __init__(self) -> None:
        self.rows: set[tuple[uuid.UUID, uuid.UUID]] = set()

    async def add(self, org_id: uuid.UUID, item_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        if (item_id, member_id) in self.rows:
            return False
        self.rows.add((item_id, member_id))
        return True

    async def remove(self, org_id: uuid.UUID, item_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        if (item_id, member_id) not in self.rows:
            return False
        self.rows.discard((item_id, member_id))
        return True

    async def watchers(self, org_id: uuid.UUID, item_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return sorted(member for item, member in self.rows if item == item_id)

    async def watching(
        self, org_id: uuid.UUID, member_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        return {item for item, member in self.rows if member == member_id and item in item_ids}


class MemorySearch:
    """Word matching instead of full-text ranking; enough to check visibility and paging."""

    def __init__(self) -> None:
        self.documents: dict[tuple[DocumentKind, uuid.UUID], SearchDocument] = {}

    async def upsert(self, org_id: uuid.UUID, document: SearchDocument) -> None:
        self.documents[(document.kind, document.record_id)] = document

    async def remove(self, org_id: uuid.UUID, kind: DocumentKind, record_id: uuid.UUID) -> None:
        self.documents.pop((kind, record_id), None)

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
        words = query.lower().split()
        hits = [
            SearchHit(d.kind, d.record_id, d.title, d.body[:200], d.project_id, d.initiative_id, 1.0)
            for d in sorted(self.documents.values(), key=lambda d: d.record_id)
            if d.kind in kinds
            and (d.project_id in project_ids or d.project_id is None)
            and all(word in (d.title + " " + d.body).lower() for word in words)
        ]
        return hits[offset : offset + limit]


@dataclasses.dataclass(frozen=True)
class Lock:
    claim_id: uuid.UUID
    item_id: uuid.UUID
    holder_member_id: uuid.UUID
    linked_branch: str | None
    lease_end: dt.datetime
    seconds_remaining: int
    last_renewed_at: dt.datetime | None = None


class FakeCoordination:
    """Item locks as coordination grants them: one member at a time, ``item_locked`` for anyone else. ``keep(position)``
    keeps the locks as they stand, as the claims' history does; a read as of a moment answers the latest kept at or
    before it (none before the first)."""

    def __init__(self) -> None:
        self.locks: dict[uuid.UUID, Lock] = {}
        self.released: list[tuple[uuid.UUID, str]] = []
        self.renewed: list[tuple[uuid.UUID, str]] = []
        self._kept: dict[int, dict[uuid.UUID, Lock]] = {}

    def keep(self, position: int) -> None:
        self._kept[position] = dict(self.locks)

    async def lock_item(
        self, principal: Principal, *, item_id: uuid.UUID, project_id: uuid.UUID, branch: str | None
    ) -> Lock:
        held = self.locks.get(item_id)
        if held is not None and held.holder_member_id != principal.member_id:
            raise Conflict(ProblemType.ITEM_LOCKED, "locked", extensions={"holder": str(held.holder_member_id)})
        assert principal.member_id is not None
        lock = Lock(
            uuid.uuid4(), item_id, principal.member_id, branch, dt.datetime(2026, 12, 21, 18, tzinfo=dt.UTC), 28800
        )
        self.locks[item_id] = lock
        return lock

    async def release_item_lock(self, principal: Principal, *, item_id: uuid.UUID, reason: str) -> bool:
        self.released.append((item_id, reason))
        return self.locks.pop(item_id, None) is not None

    async def item_locks(
        self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Lock]:
        if moment is None:
            locks = self.locks
        else:
            kept = [position for position in self._kept if position <= moment.position]
            locks = self._kept[max(kept)] if kept else {}
        return {item_id: locks[item_id] for item_id in item_ids if item_id in locks}

    async def renew_lock_by_action(self, principal: Principal, *, item_id: uuid.UUID) -> bool:
        """The holder's own action renews the lock (P4); anyone else's renews nothing."""
        held = self.locks.get(item_id)
        if held is None or held.holder_member_id != principal.member_id:
            return False
        self.renewed.append((item_id, "action"))
        return True

    async def renew_item_lock(self, principal: Principal, *, item_id: uuid.UUID) -> Lock:
        held = self.locks.get(item_id)
        if held is None:
            raise Conflict(ProblemType.CLAIM_NO_LONGER_HELD, "This item has no live lock to renew.")
        if held.holder_member_id != principal.member_id:
            raise Forbidden("Only the lock's holder, or their agent, renews it.")
        self.renewed.append((item_id, "renew"))
        return held


class MemoryUnitLockChanges:
    """One open unit's lock changes, flushed when the test ends the unit with ``commit``."""

    def __init__(self) -> None:
        self._changes: LockChanges | None = None
        self._flush: Callable[[LockChanges], Awaitable[None]] | None = None

    def current(self) -> LockChanges | None:
        return self._changes

    def begin(self, flush: Callable[[LockChanges], Awaitable[None]]) -> LockChanges:
        if self._changes is None:
            self._changes, self._flush = LockChanges(), flush
        return self._changes

    async def commit(self) -> None:
        changes, flush = self._changes, self._flush
        self._changes, self._flush = None, None
        if changes is not None and flush is not None:
            await flush(changes)


@dataclasses.dataclass(frozen=True)
class Target:
    member_id: uuid.UUID | None
    team_id: uuid.UUID | None


class RecordingInbox:
    """Records what the work context hands the inbox; resolves ``@name`` to the people given at construction."""

    def __init__(self, handles: Mapping[str, uuid.UUID]) -> None:
        self.handles = dict(handles)
        self.notified: list[dict[str, object]] = []
        self.summaries: list[tuple[tuple[uuid.UUID, ...], str, str]] = []
        self.reasons: list[tuple[tuple[uuid.UUID, ...], str, uuid.UUID | None]] = []
        """Each entry's reason and its author, beside the summary (D258)."""
        """``(members, kind, summary)`` of each notice, in order."""
        self.mentions: list[dict[str, object]] = []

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
    ) -> Sequence[Target]:
        found = [Target(member, None) for handle, member in self.handles.items() if f"@{handle}" in text]
        self.mentions.append({"source_type": source_type, "source_id": source_id, "ref": ref, "found": found})
        return found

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
    ) -> None:
        if reason is not None:
            self.reasons.append((tuple(sorted(m for m in member_ids if m != exclude)), reason, reason_author_member_id))
        self.notified.append(
            {
                "members": sorted(m for m in member_ids if m != exclude),
                "kind": kind,
                "ref": ref_id,
                "group": group_key,
            }
        )
        self.summaries.append((tuple(sorted(m for m in member_ids if m != exclude)), kind, summary))


@dataclasses.dataclass
class TakeRecord:
    id: uuid.UUID
    unit: str
    title: str
    project_id: uuid.UUID | None
    from_member_id: uuid.UUID
    from_agent_id: uuid.UUID | None
    to: Target
    basis: str
    passed_over: tuple[object, ...]
    take_for: str
    note: str | None
    state: str = "open"
    reason: str | None = None
    words: str | None = None

    @property
    def subject_ref(self) -> str:
        return self.unit


class RecordingTakes(RecordingInbox):
    """The inbox's take requests as work uses them: opened, counted per requester, withdrawn by unit."""

    def __init__(self, handles: Mapping[str, uuid.UUID]) -> None:
        super().__init__(handles)
        self.takes: dict[uuid.UUID, TakeRecord] = {}
        self.kept: dict[int, dict[uuid.UUID, TakeRecord]] = {}
        self.requester_reads: list[tuple[str, ...]] = []
        """The units of each read of a page's take requesters (``TakeRequesters``)."""
        self.take_reads: list[str] = []
        """The unit of each read of one unit's open take requests (``open_takes``)."""
        self.take_count_reads: list[tuple[str, ...]] = []
        """The units of each count of a page's open take requests (``open_take_counts``)."""

    async def open_take(
        self,
        principal: Principal,
        *,
        unit: str,
        title: str,
        project_id: uuid.UUID | None,
        decider: object,
        take_for: object,
        note: str | None,
    ) -> TakeRecord:
        assert principal.member_id is not None
        record = TakeRecord(
            uuid.uuid4(),
            unit,
            title,
            project_id,
            principal.member_id,
            principal.agent_id,
            Target(decider.member_id, None),  # type: ignore[attr-defined]
            decider.basis.value,  # type: ignore[attr-defined]
            decider.passed_over,  # type: ignore[attr-defined]
            take_for.value,  # type: ignore[attr-defined]
            note,
        )
        self.takes[record.id] = record
        return record

    def keep(self, position: int) -> None:
        """The take requests as the history tables hold them at a journal position."""
        self.kept[position] = copy.deepcopy(self.takes)

    def _open_takes(self, unit: str, moment: AsOf | None) -> list[TakeRecord]:
        takes = self.takes
        if moment is not None:
            positions = [position for position in self.kept if position <= moment.position]
            takes = self.kept[max(positions)] if positions else {}
        return [t for t in takes.values() if t.unit == unit and t.state == "open"]

    async def open_takes(self, org_id: uuid.UUID, unit: str, *, moment: AsOf | None = None) -> Sequence[TakeRecord]:
        self.take_reads.append(unit)
        return self._open_takes(unit, moment)

    async def open_take_requests(
        self, org_id: uuid.UUID, units: Collection[str], *, moment: AsOf | None = None
    ) -> Mapping[str, Sequence[OpenTake]]:
        """As the board's one read: every open take request of the units, oldest (first opened) first."""
        self.requester_reads.append(tuple(sorted(units)))
        found = {
            unit: [OpenTake(t.from_member_id, t.project_id) for t in self._open_takes(unit, moment)] for unit in units
        }
        return {unit: takes for unit, takes in found.items() if takes}

    async def open_take_counts(
        self, org_id: uuid.UUID, units: Collection[str], *, moment: AsOf | None = None
    ) -> Mapping[str, int]:
        """As the inbox's one statement: how many open take requests each unit has; a unit with none is left out."""
        self.take_count_reads.append(tuple(sorted(units)))
        counted = {unit: len(self._open_takes(unit, moment)) for unit in units}
        return {unit: count for unit, count in counted.items() if count}

    async def open_takes_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> Sequence[uuid.UUID]:
        return [
            t.id
            for t in self.takes.values()
            if t.state == "open"
            and t.project_id == project_id
            and (t.from_member_id, t.from_agent_id) == (member_id, agent_id)
        ]

    async def withdraw_takes(self, org_id: uuid.UUID, unit: str, *, reason: str, words: str | None = None) -> int:
        open_ = [t for t in self.takes.values() if t.unit == unit and t.state == "open"]
        for take in open_:
            take.state, take.reason, take.words = "withdrawn", reason, words
        return len(open_)

    async def withdraw_takes_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID, *, reason: str) -> int:
        open_ = [t for t in self.takes.values() if t.project_id == project_id and t.state == "open"]
        for take in open_:
            take.state, take.reason = "withdrawn", reason
        return len(open_)

    async def open_takes_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[TakeRecord]:
        return [t for t in self.takes.values() if t.project_id == project_id and t.state == "open"]

    async def pass_take_on(self, org_id: uuid.UUID, request_id: uuid.UUID, decider: Decider) -> TakeRecord:
        record = self.takes[request_id]
        assert record.state == "open", "an open request passes on"
        assert decider.passed_over, "a request passes on past its decider"
        record.to, record.basis = Target(decider.member_id, None), decider.basis.value
        record.passed_over = (*record.passed_over, decider.passed_over[-1])
        return record

    async def request_bodies(self, org_id: uuid.UUID, requests: Sequence[TakeRecord]) -> list[dict[str, object]]:
        return [{"id": str(r.id), "kind": "take", "subject": r.unit} for r in requests]


OPEN_WORK = frozenset({ItemState.READY, ItemState.IN_PROGRESS, ItemState.BLOCKED, ItemState.IN_REVIEW})


def open_work(item: WorkItem) -> bool:
    """Open work as a load and My work count it (R59.6): not the backlog, not closed."""
    return item.state in OPEN_WORK


def item_seen(item: WorkItem, seen: Seen) -> bool:
    if item.project_id is not None:
        return item.project_id in seen.projects
    return item.initiative_id in seen.initiatives


def held_item(item: WorkItem, held: HeldBy) -> bool:
    if held.role is AssignmentRole.RESPONSIBLE:
        return (
            item.assignee_member_id in held.people
            or item.assignee_agent_id in held.agents
            or item.assignee_team_id in held.teams
        )
    if held.role is AssignmentRole.ACCOUNTABLE:
        return item.accountable_member_id in held.people
    holders = item.consulted if held.role is AssignmentRole.CONSULTED else item.informed
    return any(holder.id in held.ids for holder in holders)


class MemoryUnits:
    """My work's units as ``SqlHeldUnits`` reads them, over the fake's items (it holds no run steps): the role read
    on the item, by due date with undated items last, then by human id; the present only."""

    def __init__(self, items: "MemoryItems", type_names: Mapping[str, str]) -> None:
        self._items = items
        self._names = dict(type_names)

    def _matching(self, org_id: uuid.UUID, query: UnitQuery) -> list[WorkItem]:
        def key(item: WorkItem) -> tuple[dt.date, str]:
            return item.due_date or dt.date.max, item.human_id

        return sorted(
            (
                item
                for item in self._items.rows.values()
                if item.org_id == org_id
                and item_seen(item, query.seen)
                and held_item(item, query.held)
                and (open_work(item) or not query.open)
                and query.project_id in (None, item.project_id)
                and query.plan_id in (None, item.plan_id)
            ),
            key=key,
        )

    async def page(
        self, org_id: uuid.UUID, query: UnitQuery, *, after: UnitPlace | None, limit: int, moment: AsOf | None = None
    ) -> Sequence[UnitRow]:
        if moment is not None:
            raise ValueError("the in-memory items keep no history")
        rows = [
            UnitRow(UnitPlace(i.due_date, UnitKind.ITEM, None, None, i.human_id), i.id)
            for i in self._matching(org_id, query)
        ]
        if after is not None:
            if after.kind is not UnitKind.ITEM:
                raise ValueError("the in-memory units hold no steps")
            last = (after.due_date or dt.date.max, after.key)
            rows = [row for row in rows if (row.place.due_date or dt.date.max, row.place.key) > last]
        return rows[:limit]

    async def counts(self, org_id: uuid.UUID, query: UnitQuery, *, teams: Collection[uuid.UUID]) -> UnitCounts:
        team = dataclasses.replace(query, held=HeldBy(AssignmentRole.RESPONSIBLE, teams=frozenset(teams)), open=True)
        return UnitCounts(len(self._matching(org_id, query)), 0, len(self._matching(org_id, team)) if teams else 0, 0)

    async def items(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, WorkItem]:
        return {i: copy.deepcopy(self._items.rows[i]) for i in item_ids if i in self._items.rows}

    async def steps(
        self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, ListedStep]:
        return {}

    async def type_names(self, org_id: uuid.UUID, keys: Collection[str]) -> Mapping[str, str]:
        return {key: self._names[key] for key in keys if key in self._names}


class MemoryLoad:
    """Load counted from the items the fake holds (open items whose responsible is the person or their agent)."""

    def __init__(self, items: "MemoryItems") -> None:
        self._items = items
        self.renewals: list[tuple[uuid.UUID, str]] = []

    async def load(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, seen: Seen
    ) -> Mapping[uuid.UUID, LoadCount]:
        counts: dict[uuid.UUID, int] = {}
        for item in self._items.rows.values():
            person = item.assignee_member_id
            if person is not None and person in member_ids and open_work(item) and item_seen(item, seen):
                counts[person] = counts.get(person, 0) + 1
        return {person: LoadCount(items=count) for person, count in counts.items()}

    async def record_lock_renewal(self, org_id: uuid.UUID, item_id: uuid.UUID, cause: str) -> None:
        self.renewals.append((item_id, cause))
        self._items.rows[item_id].lock_renewed_by = cause


class FakeMerges:
    def __init__(self) -> None:
        self.recorded: list[tuple[str, list[uuid.UUID]]] = []

    async def record_merge(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        branch: str,
        merge_commit: str,
        pull_request: str | None,
        item_ids: Sequence[uuid.UUID],
    ) -> Sequence[uuid.UUID]:
        self.recorded.append((merge_commit, list(item_ids)))
        return [uuid.UUID(int=len(self.recorded))]


class MemoryPlans:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Plan] = {}
        self.revision_rows: dict[tuple[uuid.UUID, int], Revision] = {}

    async def get(self, org_id: uuid.UUID, plan_id: uuid.UUID) -> Plan | None:
        return copy.deepcopy(self.rows.get(plan_id))

    async def many(self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Plan]:
        wanted = set(plan_ids)
        return {p.id: copy.deepcopy(p) for p in self.rows.values() if p.org_id == org_id and p.id in wanted}

    async def get_by_human_id(self, org_id: uuid.UUID, human_id: str) -> Plan | None:
        return next((copy.deepcopy(p) for p in self.rows.values() if p.human_id == human_id), None)

    async def get_imported_by_path(self, org_id: uuid.UUID, path: str) -> Plan | None:
        return next((copy.deepcopy(p) for p in self.rows.values() if p.imported and p.path_hint == path), None)

    async def many_by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, Plan]:
        wanted = set(human_ids)
        return {p.human_id: copy.deepcopy(p) for p in self.rows.values() if p.org_id == org_id and p.human_id in wanted}

    async def human_ids(self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {p.id: p.human_id for p in self.rows.values() if p.org_id == org_id and p.id in set(plan_ids)}

    async def add(self, plan: Plan, revision: Revision) -> None:
        self.rows[plan.id] = copy.deepcopy(plan)
        self.revision_rows[(plan.id, revision.version)] = revision

    async def save(self, plan: Plan, *, based_on: int, revision: Revision | None) -> None:
        if self.rows[plan.id].version != based_on:
            raise StaleVersion(self.rows[plan.id].version)
        self.rows[plan.id] = copy.deepcopy(plan)
        if revision is not None:
            self.revision_rows[(plan.id, revision.version)] = revision

    async def save_settings(self, plan: Plan, *, based_on_settings: int) -> None:
        stored = self.rows[plan.id]
        if stored.settings_version != based_on_settings:
            raise StaleVersion(stored.settings_version)
        for name in (
            "owner_member_id",
            "open_to_take",
            "default_accountable_member_id",
            "milestone_id",
            "settings_version",
        ):
            setattr(stored, name, getattr(plan, name))

    async def list(self, org_id: uuid.UUID, query: PlanQuery, page: PageRequest) -> Page[Plan]:
        rows = [
            copy.deepcopy(p)
            for p in self.rows.values()
            if (p.project_id in query.visible_projects or p.initiative_id in query.visible_initiatives)
            and (query.project_id is None or p.project_id == query.project_id)
            and (query.kind is None or p.kind is query.kind)
            and (query.state is None or p.state is query.state)
        ]
        rows.sort(key=lambda p: (p.updated_at, p.id), reverse=True)
        return page_of(_from_cursor(rows, page)[: page.limit + 1], page, lambda p: Cursor((None,), p.id))

    async def revisions(
        self, org_id: uuid.UUID, plan_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[Revision]:
        rows = sorted((r for (pid, _), r in self.revision_rows.items() if pid == plan_id), key=lambda r: -r.version)
        return page_of(rows[: page.limit + 1], page, lambda r: Cursor((r.version,), r.plan_id))

    async def revision(self, org_id: uuid.UUID, plan_id: uuid.UUID, version: int) -> Revision | None:
        return self.revision_rows.get((plan_id, version))


class FakeSessions:
    def __init__(self, branches: Mapping[uuid.UUID, str]) -> None:
        self.branches = dict(branches)

    async def session_branch(self, principal: Principal, session_id: uuid.UUID) -> str | None:
        return self.branches.get(session_id)


class RecordingPlanApprovals:
    """The ledger's plan approvals: records each call and answers a fixed approval id."""

    APPROVAL = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a99a0a000001")

    def __init__(self) -> None:
        self.calls: list[tuple[uuid.UUID, str, int, uuid.UUID | None]] = []

    async def record_plan_approval(
        self, principal: Principal, *, plan_id: uuid.UUID, human_id: str, version: int, project_id: uuid.UUID | None
    ) -> uuid.UUID:
        self.calls.append((plan_id, human_id, version, project_id))
        return self.APPROVAL


class ReaderSpentTime:
    """The ledger's spent time: minutes per item and reader; None where the reader sees "fewer than 3 people"."""

    def __init__(self, minutes: dict[tuple[uuid.UUID, uuid.UUID | None], int | None]) -> None:
        self.minutes = minutes

    async def spent_minutes(
        self, principal: Principal, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, int | None]:
        return {i: self.minutes[(i, principal.member_id)] for i in item_ids if (i, principal.member_id) in self.minutes}


class MemoryBoardLimits:
    """``board_wip_limits``: a board's rows replaced at once; the version is the highest row version."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, uuid.UUID], list[WipLimit]] = {}
        self._locks: dict[tuple[str, uuid.UUID], asyncio.Lock] = {}

    async def lock(self, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID) -> None:
        """Held until the unit's write (``replace``) ends it, as the unit's end releases an advisory lock."""
        await self._locks.setdefault((scope_kind.value, scope_id), asyncio.Lock()).acquire()

    async def limits(self, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID) -> Sequence[WipLimit]:
        await asyncio.sleep(0)  # a database read: another unit may run meanwhile
        order = ["backlog", "ready", "in_progress", "blocked", "in_review", "done"]
        rows = self.rows.get((scope_kind.value, scope_id), [])
        return sorted(rows, key=lambda limit: order.index(limit.state.value))

    async def replace(
        self, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID, limits: Sequence[WipLimit]
    ) -> int:
        current = await self.limits(org_id, scope_kind, scope_id)
        version = max((limit.version for limit in current), default=0) + 1
        self.rows[(scope_kind.value, scope_id)] = [dataclasses.replace(limit, version=version) for limit in limits]
        held = self._locks.get((scope_kind.value, scope_id))
        if held is not None and held.locked():
            held.release()
        return version


class FakeItemProgress:
    """The steps of each item's run (execution) and the marks of its results (ledger), as the test sets them; the
    reads it saw, to show a board page asks once."""

    def __init__(self) -> None:
        self.steps: dict[uuid.UUID, tuple[int, int]] = {}
        self.marks: dict[uuid.UUID, list[dict[str, object]]] = {}
        self.reads: list[tuple[str, frozenset[uuid.UUID]]] = []

    async def item_steps(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, tuple[int, int]]:
        self.reads.append(("steps", frozenset(item_ids)))
        return {item: self.steps[item] for item in item_ids if item in self.steps}

    async def item_marks(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID], visible_projects: frozenset[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[Mapping[str, object]]]:
        self.reads.append(("marks", frozenset(item_ids)))
        return {item: self.marks.get(item, []) for item in item_ids}


class MemoryWorkHistory:
    """The history tables of items, plans and board limits: ``take(position)`` keeps the state at that journal
    position; a read as of a moment answers the latest state kept at or before it (nothing before the first)."""

    def __init__(self, items: MemoryItems, plans: "MemoryPlans", limits: MemoryBoardLimits) -> None:
        self._items, self._plans, self._limits = items, plans, limits
        self._kept: dict[int, tuple[MemoryItems, MemoryPlans, MemoryBoardLimits]] = {}

    def take(self, position: int) -> None:
        items, plans, limits = MemoryItems(), MemoryPlans(), MemoryBoardLimits()
        items.rows = copy.deepcopy(self._items.rows)
        plans.rows = copy.deepcopy(self._plans.rows)
        limits.rows = copy.deepcopy(self._limits.rows)
        self._kept[position] = (items, plans, limits)

    def _at(self, moment: AsOf) -> tuple[MemoryItems, "MemoryPlans", MemoryBoardLimits]:
        kept = [position for position in self._kept if position <= moment.position]
        return self._kept[max(kept)] if kept else (MemoryItems(), MemoryPlans(), MemoryBoardLimits())

    async def items(self, org_id: uuid.UUID, query: ItemQuery, page: PageRequest, *, moment: AsOf) -> Page[WorkItem]:
        return await self._at(moment)[0].list(org_id, query, page)

    async def many(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID], *, moment: AsOf
    ) -> Mapping[uuid.UUID, WorkItem]:
        return await self._at(moment)[0].many(org_id, item_ids)

    async def count_matching(self, org_id: uuid.UUID, query: ItemQuery, *, moment: AsOf) -> int:
        return await self._at(moment)[0].count_matching(org_id, query)

    async def children(
        self, org_id: uuid.UUID, parent_id: uuid.UUID, page: PageRequest, *, moment: AsOf
    ) -> Page[WorkItem]:
        return await self._at(moment)[0].children(org_id, parent_id, page)

    async def dependencies(
        self, org_id: uuid.UUID, item_id: uuid.UUID, *, moment: AsOf
    ) -> tuple[Sequence[DependencyRow], Sequence[DependencyRow]]:
        """The kept states hold no dependency graph: no edges at any moment."""
        return [], []

    async def board_rows(self, org_id: uuid.UUID, query: ItemQuery, *, limit: int, moment: AsOf) -> Sequence[BoardRow]:
        return await self._at(moment)[0].board_rows(org_id, query, limit=limit)

    async def plan(self, org_id: uuid.UUID, plan_id: uuid.UUID, *, moment: AsOf) -> Plan | None:
        return await self._at(moment)[1].get(org_id, plan_id)

    async def plans(self, org_id: uuid.UUID, query: PlanQuery, page: PageRequest, *, moment: AsOf) -> Page[Plan]:
        return await self._at(moment)[1].list(org_id, query, page)

    async def plan_by_human_id(self, org_id: uuid.UUID, human_id: str, *, moment: AsOf) -> Plan | None:
        return await self._at(moment)[1].get_by_human_id(org_id, human_id)

    async def plan_human_ids(
        self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID], *, moment: AsOf
    ) -> Mapping[uuid.UUID, str]:
        return await self._at(moment)[1].human_ids(org_id, plan_ids)

    async def board_limits(
        self, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID, *, moment: AsOf
    ) -> Sequence[WipLimit]:
        return await self._at(moment)[2].limits(org_id, scope_kind, scope_id)

    async def milestone_counts(
        self,
        org_id: uuid.UUID,
        milestone_ids: Collection[uuid.UUID],
        *,
        today: dt.date,
        visible_projects: Collection[uuid.UUID],
        moment: AsOf,
    ) -> Mapping[uuid.UUID, MilestoneCounts]:
        return await self._at(moment)[0].milestone_counts(
            org_id, milestone_ids, today=today, visible_projects=visible_projects
        )
