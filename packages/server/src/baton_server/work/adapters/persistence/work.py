"""Work items with their labels and dependencies, plans with their revisions and anchors, labels, comments,
watchers and the search index on PostgreSQL (data-model.md, "Work" and "Search"), as pyfly ``@repository``
classes, one per port and each the one writer of its tables.

Lists page by keyset in their ``x-baton-sort`` order; the item list's priority and due orders sort on the
model's computed keys (``priority_rank``, ``due_key``). ``save(record, based_on=n)`` is a guarded update that
raises ``StaleVersion``. Texts are referenced by id and read back as ``TextField`` values. Open and closed
states are written as literals, so the planner matches the partial indexes (``state NOT IN ('done',
'canceled')``) whatever the parameters. Hierarchies and the dependency graph are walked with bounded recursive
queries. The search index is read only through ``baton_search_documents``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data import Order
from pyfly.data.relational.sqlalchemy import Repository, Specification, UtcDateTime
from pyfly.data.relational.upsert import insert_if_absent, upsert
from sqlalchemy import (
    ColumnElement,
    Select,
    Table,
    Text,
    Uuid,
    and_,
    case,
    cast,
    column,
    delete,
    exists,
    func,
    insert,
    literal,
    literal_column,
    null,
    or_,
    select,
    table,
    text,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from baton_protocol.ids import encode
from baton_server.shared.kernel.assignment import Holder, HolderKind
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest
from baton_server.shared.persistence.attribution import attribution_columns, attribution_of
from baton_server.shared.persistence.locks import lock_dependencies
from baton_server.shared.persistence.models import MentionModel, SearchDocumentModel
from baton_server.shared.persistence.pages import bound, page_of, position, properties_of, sort, sort_by
from baton_server.shared.persistence.positions import AsOfKey, AsOfReader, Moment, keyset_as_of
from baton_server.shared.persistence.records import required_text_id, text_fields, text_id, write_versioned
from baton_server.shared.persistence.retryable import sqlstate
from baton_server.work.adapters.persistence.board import (
    AGENT_COLUMNS,
    CURRENT,
    DEPENDENCY_COLUMNS,
    RUN_COLUMNS,
    STEP_COLUMNS,
    STEP_ROLE_COLUMNS,
    UNDATED,
    UnitTables,
    item_types,
    limits_as_of,
    named_table,
    units_counts_statement,
    units_page_statement,
)
from baton_server.work.adapters.persistence.models import (
    CommentModel,
    LabelModel,
    PlanAnchorModel,
    PlanModel,
    PlanRevisionModel,
    WatcherModel,
    WorkItemDependencyModel,
    WorkItemLabelModel,
    WorkItemModel,
    WorkItemRoleModel,
)
from baton_server.work.application.ports import (
    BoardRow,
    BoardScopeKind,
    CommentRepository,
    DependencyGraph,
    DependencyRow,
    DuplicateRecord,
    HeldUnits,
    ItemCounts,
    ItemQuery,
    ItemSort,
    ItemTitles,
    LabelRepository,
    ListedStep,
    MilestoneCounts,
    PlanQuery,
    PlanRepository,
    RoleNotice,
    RoleNotices,
    ScopedTitle,
    SearchHit,
    SearchIndex,
    TitleRow,
    UnitCounts,
    UnitKind,
    UnitPlace,
    UnitQuery,
    UnitRow,
    WatchRepository,
    WipLimit,
    WorkHistory,
    WorkItemRepository,
)
from baton_server.work.domain.comments import Comment
from baton_server.work.domain.items import (
    Bucket,
    Criterion,
    ItemLink,
    ItemState,
    ItemType,
    LinkKind,
    Priority,
    WorkItem,
)
from baton_server.work.domain.labels import Label, label_key
from baton_server.work.domain.plans import Anchor, Plan, PlanKind, PlanState, Revision
from baton_server.work.domain.search import DocumentKind, SearchDocument

CLOSED = tuple(state.value for state in ItemState if not state.open)
MAX_DEPTH = 4
"""The deepest level an item may sit at (``work_items.depth``); walks stop one level below it."""
REACH_LIMIT = 10_000
"""Rows a dependency walk reads at most (R25.1)."""
SEARCH_LIMIT = 100
"""The matches ``baton_search_documents`` returns at most; ``offset`` pages inside them."""


def _table(model: type[Any]) -> Table:
    table = model.__table__
    if not isinstance(table, Table):
        raise TypeError(f"{model.__name__} is not mapped to a table")
    return table


def _unique(error: IntegrityError, constraint: str) -> bool:
    """Whether ``error`` is a unique violation (23505) of ``constraint``."""
    cause = getattr(error.orig, "__cause__", None)
    return sqlstate(error) == "23505" and constraint in (
        getattr(cause, "constraint_name", None),
        getattr(error.orig, "constraint_name", None),
    )


def _changes(values: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {name: value for name, value in values.items() if name not in keys}


def _words(*values: str) -> list[ColumnElement[Any]]:
    return [literal_column(f"'{value}'") for value in values]  # enum values (lowercase words), never input


def is_open(state: Any) -> ColumnElement[bool]:
    """``state NOT IN ('done', 'canceled')`` with literals: the predicate of the partial work item indexes."""
    return state.not_in(_words(*CLOSED))


def is_state(state: Any, *states: ItemState) -> ColumnElement[bool]:
    return state.in_(_words(*(value.value for value in states)))


def _contains(value: str) -> str:
    """A ``LIKE`` pattern (escape ``\\``) matching ``value`` anywhere, case already folded by the caller."""
    escaped = value.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# -- work items ---------------------------------------------------------------------------------------------------
def _item_text_ids(row: WorkItemModel) -> list[uuid.UUID | None]:
    ids: list[uuid.UUID | None] = [uuid.UUID(value) for value in (row.description or {}).values()]
    ids += [uuid.UUID(criterion["text_id"]) for criterion in row.criteria or []]
    ids.append(row.blocked_reason_text_id)
    return ids


def _item(
    row: WorkItemModel,
    labels: frozenset[uuid.UUID],
    texts: Mapping[uuid.UUID, TextField],
    roles: Sequence[tuple[str, Holder]] = (),
) -> WorkItem:
    return WorkItem(
        id=row.id,
        org_id=row.org_id,
        human_id=row.human_id,
        type=ItemType(row.type),
        project_id=row.project_id,
        initiative_id=row.initiative_id,
        title=row.title,
        state=ItemState(row.state),
        created_at=row.created_at,
        updated_at=row.updated_at,
        bucket=Bucket(row.bucket),
        priority=Priority(row.priority),
        assignee_member_id=row.assignee_member_id,
        assignee_team_id=row.assignee_team_id,
        assignee_agent_id=row.assignee_agent_id,
        due_date=row.due_date,
        description={name: texts[uuid.UUID(value)] for name, value in (row.description or {}).items()},
        criteria=[
            Criterion(texts[uuid.UUID(criterion["text_id"])], bool(criterion.get("checked", False)))
            for criterion in row.criteria or []
        ],
        estimate_minutes=row.estimate_minutes,
        parent_id=row.parent_id,
        depth=row.depth,
        linked_branch=row.linked_branch,
        external_refs=list(row.external_refs or []),
        links=[ItemLink(LinkKind(link["kind"]), link["ref"]) for link in row.links or []],
        labels=labels,
        blocked_reason=texts[row.blocked_reason_text_id] if row.blocked_reason_text_id is not None else None,
        closed_at=row.closed_at,
        closed_by_member_id=row.closed_by_member_id,
        created_by_member_id=row.created_by_member_id,
        imported=row.imported,
        version=row.version,
        template_ref=row.template_ref,
        fields=dict(row.fields or {}),
        plan_id=row.plan_id,
        milestone_id=row.milestone_id,
        accountable_member_id=row.accountable_member_id,
        consulted=frozenset(holder for role, holder in roles if role == CONSULTED),
        informed=frozenset(holder for role, holder in roles if role == INFORMED),
        capability=row.capability,
        board_rank=row.board_rank,
        lock_renewed_by=row.lock_renewed_by,
    )


def _item_values(item: WorkItem) -> dict[str, Any]:
    """The columns an item's writes set; ``board_rank`` only when known (a new item takes the column's default,
    which ranks it last; ``set_rank`` moves it), and ``lock_renewed_by`` never (``record_lock_renewal`` writes it)."""
    return {
        "org_id": item.org_id,
        "id": item.id,
        "human_id": item.human_id,
        "type": item.type.value,
        "project_id": item.project_id,
        "initiative_id": item.initiative_id,
        "title": item.title,
        "state": item.state.value,
        "bucket": item.bucket.value,
        "priority": item.priority.value,
        "assignee_member_id": item.assignee_member_id,
        "assignee_team_id": item.assignee_team_id,
        "assignee_agent_id": item.assignee_agent_id,
        "due_date": item.due_date,
        "description": {
            name: str(required_text_id(value, f"work_items.description.{name}"))
            for name, value in item.description.items()
        },
        "criteria": [
            {"text_id": str(required_text_id(criterion.text, "work_items.criteria")), "checked": criterion.checked}
            for criterion in item.criteria
        ],
        "estimate_minutes": item.estimate_minutes,
        "parent_id": item.parent_id,
        "depth": item.depth,
        "linked_branch": item.linked_branch,
        "external_refs": list(item.external_refs),
        "links": [{"kind": link.kind.value, "ref": link.ref} for link in item.links],
        "blocked_reason_text_id": text_id(item.blocked_reason, "work_items.blocked_reason_text_id"),
        "closed_at": item.closed_at,
        "closed_by_member_id": item.closed_by_member_id,
        "created_at": item.created_at,
        "created_by_member_id": item.created_by_member_id,
        "updated_at": item.updated_at,
        "imported": item.imported,
        "template_ref": item.template_ref,
        "fields": dict(item.fields),
        "plan_id": item.plan_id,
        "milestone_id": item.milestone_id,
        "accountable_member_id": item.accountable_member_id,
        "capability": item.capability,
    }


def _labeled(root: Any, label_id: uuid.UUID) -> ColumnElement[bool]:
    return exists().where(
        WorkItemLabelModel.org_id == root.org_id,
        WorkItemLabelModel.item_id == root.id,
        WorkItemLabelModel.label_id == label_id,
    )


def _open_blocker(root: Any) -> ColumnElement[bool]:
    blocker = aliased(WorkItemModel, name="blocker")
    return exists().where(
        WorkItemDependencyModel.org_id == root.org_id,
        WorkItemDependencyModel.blocked_id == root.id,
        blocker.org_id == WorkItemDependencyModel.org_id,
        blocker.id == WorkItemDependencyModel.blocker_id,
        is_open(blocker.state),
    )


def _item_criteria(
    root: Any,
    org_id: uuid.UUID,
    query: ItemQuery,
    *,
    labeled: Callable[[Any, uuid.UUID], ColumnElement[bool]] = _labeled,
    open_blocker: Callable[[Any], ColumnElement[bool]] = _open_blocker,
) -> list[Any]:
    """The filters of ``listItems``: items of the visible projects, and items of the visible initiatives that have
    no project, narrowed by every filter the query names. ``root`` is the model or a table's columns; ``labeled``
    and ``open_blocker`` read the item's labels and blockers (as of a moment, for a past read)."""
    projects, initiatives = list(query.visible_projects), list(query.visible_initiatives)
    visible: list[Any] = []
    if projects:
        visible.append(root.project_id.in_(projects))
    if initiatives:
        visible.append(and_(root.project_id.is_(None), root.initiative_id.in_(initiatives)))
    criteria: list[Any] = [root.org_id == org_id, or_(*visible)]
    for name in (
        "project_id",
        "initiative_id",
        "assignee_member_id",
        "parent_id",
        "linked_branch",
        "plan_id",
        "milestone_id",
        "assignee_team_id",
        "assignee_agent_id",
        "accountable_member_id",
    ):
        value = getattr(query, name)
        if value is not None:
            criteria.append(getattr(root, name) == value)
    for name in ("state", "bucket", "type", "priority"):
        value = getattr(query, name)
        if value is not None:
            criteria.append(getattr(root, name) == value.value)
    if query.states is not None:
        criteria.append(root.state.in_(sorted(state.value for state in query.states)))
    if query.unassigned is not None:
        nobody = and_(
            root.assignee_member_id.is_(None), root.assignee_team_id.is_(None), root.assignee_agent_id.is_(None)
        )
        criteria.append(nobody if query.unassigned else ~nobody)
    if query.due_before is not None:
        criteria += [root.due_date < query.due_before, is_open(root.state)]
    if query.done_since is not None:  # a board's window: open items, and those done since; canceled never
        criteria.append(
            or_(is_open(root.state), and_(is_state(root.state, ItemState.DONE), root.closed_at >= query.done_since))
        )
    if query.open is not None:
        criteria.append(is_open(root.state) if query.open else ~is_open(root.state))
    if query.label_id is not None:
        criteria.append(labeled(root, query.label_id))
    if query.blocked is not None:
        blocked = open_blocker(root)
        criteria.append(blocked if query.blocked else ~blocked)
    if query.overdue_before is not None:
        criteria += [root.due_date < query.overdue_before, is_open(root.state)]
    if query.text:
        pattern = _contains(query.text)
        criteria.append(
            or_(
                func.lower(root.title).like(pattern, escape="\\"),
                func.lower(root.human_id).like(pattern, escape="\\"),
            )
        )
    if query.template_ref is not None:
        criteria.append(root.template_ref == query.template_ref)
    return criteria


ITEM_ORDERS = {
    ItemSort.PRIORITY: sort_by(Order.asc("priority_rank"), Order.desc("updated_at")),
    ItemSort.UPDATED: sort("updated_at"),
    ItemSort.DUE: sort("due_key", descending=False),
    ItemSort.CREATED: sort("created_at"),
    ItemSort.RANK: sort("board_rank", descending=False),
}
"""``listItems``'s orders: priority high first, then updated descending; updated descending; due ascending with
items without a due date last; created descending; the board's shared rank ascending. Each ends with the id
ascending."""

CONSULTED, INFORMED = "consulted", "informed"
_agents = table("agents", column("org_id"), column("id"), column("member_id"), schema="baton")
"""Read-only: the person of each agent that holds an item's role (identity writes agents)."""
_ACTING_MEMBER = literal_column("nullif(current_setting('baton.member_id', true), '')::uuid")
"""The member the unit acts for, recorded as who added a role."""


def _holder(row: Any, people: Mapping[uuid.UUID, uuid.UUID | None]) -> Holder:
    if row.agent_id is not None:
        return Holder.agent(row.agent_id, person=people.get(row.agent_id))
    if row.team_id is not None:
        return Holder.team(row.team_id)
    return Holder.person(row.member_id)


def _role_row(org_id: uuid.UUID, item_id: uuid.UUID, role: str, holder: Holder) -> dict[str, Any]:
    kind = holder.kind
    return {
        "org_id": org_id,
        "item_id": item_id,
        "role": role,
        "member_id": holder.member_id if kind is HolderKind.PERSON else None,
        "team_id": holder.team_id if kind is HolderKind.TEAM else None,
        "agent_id": holder.agent_id if kind is HolderKind.AGENT else None,
        "created_by_member_id": _ACTING_MEMBER,
    }


NOW = literal_column(f"'{Bucket.NOW.value}'")


def _board_row(row: Any) -> BoardRow:
    if row.board_rank is None:  # work_items_board_rank_ck refuses an unranked item
        raise ValueError(f"work item {row.id} has no board rank")
    return BoardRow(
        id=row.id,
        state=ItemState(row.state),
        rank=row.board_rank,
        project_id=row.project_id,
        plan_id=row.plan_id,
        milestone_id=row.milestone_id,
        priority=Priority(row.priority),
        assignee_member_id=row.assignee_member_id,
        assignee_agent_id=row.assignee_agent_id,
        assignee_team_id=row.assignee_team_id,
        due_date=row.due_date,
    )


def _milestone_counts(rows: Any) -> dict[uuid.UUID, MilestoneCounts]:
    """Rows of ``(milestone_id, state, count, overdue)`` as each milestone's counts: the total leaves canceled items
    out, and a milestone with canceled items only has none."""
    tallies: dict[uuid.UUID, dict[str, int]] = {}
    late: dict[uuid.UUID, int] = {}
    for milestone_id, state, count, overdue_count in rows:
        if milestone_id is None:  # the query names milestones, so every row has one
            continue
        tallies.setdefault(milestone_id, {})[state] = int(count)
        late[milestone_id] = late.get(milestone_id, 0) + int(overdue_count)
    canceled, done = ItemState.CANCELED.value, ItemState.DONE.value
    return {
        milestone_id: MilestoneCounts(
            total=sum(count for state, count in states.items() if state != canceled),
            done=states.get(done, 0),
            open_by_state={state: count for state, count in states.items() if state not in (done, canceled)},
            overdue=late.get(milestone_id, 0),
        )
        for milestone_id, states in tallies.items()
        if any(state != canceled for state in states)
    }


def _below(org_id: uuid.UUID, root_id: uuid.UUID) -> Any:
    """The item and its descendants with their level under it (0 for the item), at most five levels down."""
    items = _table(WorkItemModel)
    below = (
        select(items.c.id, literal(0).label("level"))
        .where(items.c.org_id == org_id, items.c.id == root_id)
        .cte("below", recursive=True)
    )
    child = items.alias("child")
    return below.union_all(
        select(child.c.id, below.c.level + 1).where(
            child.c.org_id == org_id, child.c.parent_id == below.c.id, below.c.level <= MAX_DEPTH
        )
    )


_AGENT_COLUMNS = (("org_id", Uuid()), ("id", Uuid()), ("member_id", Uuid()))


async def _item_roles(
    session: AsyncSession, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID], moment: Moment | None = None
) -> dict[uuid.UUID, list[tuple[str, Holder]]]:
    """The consulted and the informed of each item (``work_item_roles``), an agent with its person; as of
    ``moment``, the rows and agents valid then."""
    if moment is None:
        rows = list(
            await session.scalars(
                select(WorkItemRoleModel)
                .where(WorkItemRoleModel.org_id == org_id, WorkItemRoleModel.item_id.in_(item_ids))
                .order_by(WorkItemRoleModel.item_id, WorkItemRoleModel.role, WorkItemRoleModel.holder_id)
            )
        )
    else:
        rows = await AsOfReader(session).models(
            WorkItemRoleModel,
            moment,
            lambda t: and_(t.c.org_id == org_id, t.c.item_id.in_(item_ids)),
            order_by=lambda c: [c.item_id, c.role, c.holder_id],
        )
    agent_ids = sorted({row.agent_id for row in rows if row.agent_id is not None})
    people: dict[uuid.UUID, uuid.UUID | None] = {}
    if agent_ids:
        statement: Any = select(_agents.c.id, _agents.c.member_id).where(
            _agents.c.org_id == org_id, _agents.c.id.in_(agent_ids)
        )
        if moment is not None:
            statement = AsOfReader(session).union_of(
                "agents", _AGENT_COLUMNS, moment, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(agent_ids))
            )
        people = {row.id: row.member_id for row in await session.execute(statement)}
    found: dict[uuid.UUID, list[tuple[str, Holder]]] = {}
    for row in rows:
        found.setdefault(row.item_id, []).append((row.role, _holder(row, people)))
    return found


async def _item_projection(
    session: AsyncSession, org_id: uuid.UUID, rows: Sequence[WorkItemModel], moment: Moment | None = None
) -> list[WorkItem]:
    """Items of ``rows`` with their labels, texts and roles: the current ones, or as of ``moment`` the labels and
    roles valid then (texts are shared by id, so one read serves both)."""
    if not rows:
        return []
    labels: dict[uuid.UUID, set[uuid.UUID]] = {row.id: set() for row in rows}
    wanted = list(labels)
    if moment is None:
        pairs = list(
            await session.execute(
                select(WorkItemLabelModel.item_id, WorkItemLabelModel.label_id).where(
                    WorkItemLabelModel.org_id == org_id, WorkItemLabelModel.item_id.in_(wanted)
                )
            )
        )
    else:
        pairs = [
            (row.item_id, row.label_id)
            for row in await AsOfReader(session).models(
                WorkItemLabelModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.item_id.in_(wanted))
            )
        ]
    for item_id, label_id in pairs:
        labels[item_id].add(label_id)
    texts = await text_fields(session, org_id, [value for row in rows for value in _item_text_ids(row)])
    roles = await _item_roles(session, org_id, wanted, moment)
    return [_item(row, frozenset(labels[row.id]), texts, roles.get(row.id, ())) for row in rows]


@repository
class SqlWorkItems(Repository[WorkItemModel, tuple[uuid.UUID, uuid.UUID]], WorkItemRepository, ItemTitles):
    """Work items with their labels (``work_item_labels``): the item's writes are the only writes of both."""

    async def _items(self, org_id: uuid.UUID, rows: Sequence[WorkItemModel]) -> list[WorkItem]:
        return await _item_projection(self._require_session(), org_id, rows)

    async def _write_roles(self, item: WorkItem) -> None:
        """The item's consulted and informed as their difference from the stored rows (a removed row's version
        goes to history; a new one records the acting member), and ``watchers`` kept in step with the informed
        people until it is dropped."""
        session = self._require_session()
        stored = {
            (row.role, row.holder_id)
            for row in await session.scalars(
                select(WorkItemRoleModel).where(
                    WorkItemRoleModel.org_id == item.org_id, WorkItemRoleModel.item_id == item.id
                )
            )
        }
        wanted: dict[tuple[str, uuid.UUID], Holder] = {}
        for role, holders in ((CONSULTED, item.consulted), (INFORMED, item.informed)):
            for holder in holders:
                wanted[(role, holder.id)] = holder
        for role, holder_id in sorted(stored - set(wanted)):
            await session.execute(
                delete(WorkItemRoleModel).where(
                    WorkItemRoleModel.org_id == item.org_id,
                    WorkItemRoleModel.item_id == item.id,
                    WorkItemRoleModel.role == role,
                    WorkItemRoleModel.holder_id == holder_id,
                )
            )
            if role == INFORMED:
                await session.execute(
                    delete(WatcherModel).where(
                        WatcherModel.org_id == item.org_id,
                        WatcherModel.item_id == item.id,
                        WatcherModel.member_id == holder_id,
                    )
                )
        added = sorted(set(wanted) - stored)
        if added:
            await session.execute(
                insert(WorkItemRoleModel).values(
                    [_role_row(item.org_id, item.id, role, wanted[(role, holder_id)]) for role, holder_id in added]
                )
            )
        for role, holder_id in added:
            if role == INFORMED and wanted[(role, holder_id)].kind is HolderKind.PERSON:
                await insert_if_absent(
                    session,
                    _table(WatcherModel),
                    {"org_id": item.org_id, "item_id": item.id, "member_id": holder_id},
                    key=("org_id", "item_id", "member_id"),
                )

    async def _where(self, org_id: uuid.UUID, *criteria: Any, order: Sequence[Any] = ()) -> list[WorkItem]:
        rows = list(
            await self._require_session().scalars(
                select(WorkItemModel)
                .where(WorkItemModel.org_id == org_id, *criteria)
                .order_by(*order, WorkItemModel.id)
                .execution_options(populate_existing=True)
            )
        )
        return await self._items(org_id, rows)

    async def get(self, org_id: uuid.UUID, item_id: uuid.UUID) -> WorkItem | None:
        found = await self._where(org_id, WorkItemModel.id == item_id)
        return found[0] if found else None

    async def get_by_human_id(self, org_id: uuid.UUID, human_id: str) -> WorkItem | None:
        found = await self._where(org_id, WorkItemModel.human_id == human_id)
        return found[0] if found else None

    async def many(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, WorkItem]:
        if not item_ids:
            return {}
        return {item.id: item for item in await self._where(org_id, WorkItemModel.id.in_(list(item_ids)))}

    async def many_by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, WorkItem]:
        """The items of these human ids that exist, in one query (``work_items_human_uq``)."""
        if not human_ids:
            return {}
        found = await self._where(org_id, WorkItemModel.human_id.in_(list(human_ids)))
        return {item.human_id: item for item in found}

    async def _replace_labels(self, item: WorkItem) -> None:
        session = self._require_session()
        stale = [WorkItemLabelModel.org_id == item.org_id, WorkItemLabelModel.item_id == item.id]
        if item.labels:
            stale.append(WorkItemLabelModel.label_id.not_in(list(item.labels)))
        await session.execute(delete(WorkItemLabelModel).where(*stale))
        for label_id in sorted(item.labels):
            await insert_if_absent(
                session,
                _table(WorkItemLabelModel),
                {"org_id": item.org_id, "item_id": item.id, "label_id": label_id},
                key=("org_id", "item_id", "label_id"),
            )

    async def add(self, item: WorkItem) -> None:
        """Insert the item with its labels and roles; a new item without a rank takes the default, which ranks it
        after every other, and the item reads it back."""
        values = _item_values(item)
        if item.board_rank is not None:
            values["board_rank"] = item.board_rank
        rank = await self._require_session().scalar(
            insert(WorkItemModel).values(**values, version=item.version).returning(WorkItemModel.board_rank)
        )
        item.board_rank = rank
        await self._replace_labels(item)
        await self._write_roles(item)

    async def save(self, item: WorkItem, *, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """Update the row ``WHERE version = based_on``, then replace its labels."""
        await write_versioned(
            self._require_session(),
            WorkItemModel,
            {"org_id": item.org_id, "id": item.id},
            {**_changes(_item_values(item), "org_id", "id", "human_id", "created_at"), "version": item.version},
            based_on=based_on,
        )
        await self._replace_labels(item)
        await self._write_roles(item)

    async def set_rank(self, org_id: uuid.UUID, item_id: uuid.UUID, rank: str) -> None:
        """``board_rank`` alone, no version change (D150); the move's unit journals ``item.reranked``."""
        result = await self._require_session().execute(
            update(WorkItemModel)
            .where(WorkItemModel.org_id == org_id, WorkItemModel.id == item_id)
            .values(board_rank=rank)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise LookupError(f"work item {item_id} does not exist")

    async def board_rows(self, org_id: uuid.UUID, query: ItemQuery, *, limit: int) -> Sequence[BoardRow]:
        """The light rows a board groups, by ``(board_rank, id)``: the board indexes serve a scope with a state
        or a window; an unfiltered column reads one range (the board adapter's ``cell``)."""
        if not query.visible_projects and not query.visible_initiatives:
            return []
        rows = await self._require_session().execute(
            select(
                WorkItemModel.id,
                WorkItemModel.state,
                WorkItemModel.board_rank,
                WorkItemModel.project_id,
                WorkItemModel.plan_id,
                WorkItemModel.milestone_id,
                WorkItemModel.priority,
                WorkItemModel.assignee_member_id,
                WorkItemModel.assignee_agent_id,
                WorkItemModel.assignee_team_id,
                WorkItemModel.due_date,
            )
            .where(*_item_criteria(WorkItemModel, org_id, query))
            .order_by(WorkItemModel.board_rank, WorkItemModel.id)
            .limit(limit)
        )
        return [_board_row(row) for row in rows]

    async def milestone_counts(
        self,
        org_id: uuid.UUID,
        milestone_ids: Collection[uuid.UUID],
        *,
        today: dt.date,
        visible_projects: Collection[uuid.UUID],
    ) -> Mapping[uuid.UUID, MilestoneCounts]:
        """Each milestone's items in the visible projects by ``work_items_milestone_ix``: the total leaves canceled
        items out; overdue are open items due before ``today``."""
        if not milestone_ids or not visible_projects:
            return {}
        overdue = func.count().filter(and_(is_open(WorkItemModel.state), WorkItemModel.due_date < today))
        rows = await self._require_session().execute(
            select(WorkItemModel.milestone_id, WorkItemModel.state, func.count(), overdue)
            .where(
                WorkItemModel.org_id == org_id,
                WorkItemModel.milestone_id.in_(sorted(set(milestone_ids))),
                WorkItemModel.project_id.in_(sorted(visible_projects)),
            )
            .group_by(WorkItemModel.milestone_id, WorkItemModel.state)
        )
        return _milestone_counts(rows)

    async def open_of(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID] | None
    ) -> Sequence[WorkItem]:
        """Open items whose responsible is one of these people (an agent's item names its person), in those projects
        (None: in every project), by human id (``work_items_assignee_ix``)."""
        if not member_ids or (project_ids is not None and not project_ids):
            return []
        criteria: list[Any] = [
            WorkItemModel.assignee_member_id.in_(sorted(set(member_ids))),
            is_open(WorkItemModel.state),
        ]
        if project_ids is not None:
            criteria.append(WorkItemModel.project_id.in_(sorted(set(project_ids))))
        return await self._where(org_id, *criteria, order=[WorkItemModel.human_id])

    async def list(self, org_id: uuid.UUID, query: ItemQuery, page: PageRequest) -> Page[WorkItem]:
        """``listItems`` in the order ``query.sort`` names (the filters of :func:`_item_criteria`)."""
        order = ITEM_ORDERS[query.sort]
        keys = properties_of(order)
        after = position(page, WorkItemModel, org_id=org_id, sort_property=keys)
        if not query.visible_projects and not query.visible_initiatives:
            return Page([], None)

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(*_item_criteria(root, org_id, query))

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        items = {item.id: item for item in await self._items(org_id, window.items)}
        return page_of(window, lambda row: items[row.id], sort_property=keys)

    async def count_matching(self, org_id: uuid.UUID, query: ItemQuery) -> int:
        """Every item the query matches across pages (``listItems``' total with a template or type filter, read on
        ``work_items_template_ix`` or ``work_items_type_ix``)."""
        if not query.visible_projects and not query.visible_initiatives:
            return 0
        counted = await self._require_session().scalar(
            select(func.count()).select_from(WorkItemModel).where(*_item_criteria(WorkItemModel, org_id, query))
        )
        return int(counted or 0)

    async def children(self, org_id: uuid.UUID, parent_id: uuid.UUID, page: PageRequest) -> Page[WorkItem]:
        """Direct children by ``(created_at, id)`` (``listChildren``; ``work_items_parent_ix``)."""
        order = sort("created_at", descending=False)
        after = position(page, WorkItemModel, org_id=org_id, sort_property="created_at")
        spec: Specification[WorkItemModel] = Specification(
            lambda root, statement: statement.where(root.org_id == org_id, root.parent_id == parent_id)
        )
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        items = {item.id: item for item in await self._items(org_id, window.items)}
        return page_of(window, lambda row: items[row.id], sort_property="created_at")

    async def open_children(self, org_id: uuid.UUID, parent_id: uuid.UUID) -> Sequence[str]:
        """Human ids of the open direct children, oldest first."""
        rows = await self._require_session().scalars(
            select(WorkItemModel.human_id)
            .where(WorkItemModel.org_id == org_id, WorkItemModel.parent_id == parent_id, is_open(WorkItemModel.state))
            .order_by(WorkItemModel.created_at, WorkItemModel.id)
        )
        return list(rows)

    async def child_counts(self, org_id: uuid.UUID, parent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, int]:
        """Open children per parent; parents with none are left out."""
        if not parent_ids:
            return {}
        rows = await self._require_session().execute(
            select(WorkItemModel.parent_id, func.count())
            .where(
                WorkItemModel.org_id == org_id,
                WorkItemModel.parent_id.in_(list(parent_ids)),
                is_open(WorkItemModel.state),
            )
            .group_by(WorkItemModel.parent_id)
        )
        counts: dict[uuid.UUID, int] = {}
        for parent_id, count in rows:
            if parent_id is not None:
                counts[parent_id] = int(count)
        return counts

    async def subtree_height(self, org_id: uuid.UUID, item_id: uuid.UUID) -> int:
        """Levels below the item: 0 for a leaf (the walk stops five levels down)."""
        below = _below(org_id, item_id)
        height = await self._require_session().scalar(select(func.coalesce(func.max(below.c.level), 0)))
        return int(height or 0)

    async def is_ancestor(self, org_id: uuid.UUID, ancestor_id: uuid.UUID, item_id: uuid.UUID) -> bool:
        """True when ``ancestor_id`` is on the parent chain of ``item_id`` (the walk stops five levels up)."""
        items = _table(WorkItemModel)
        above = (
            select(items.c.id, items.c.parent_id, literal(0).label("level"))
            .where(items.c.org_id == org_id, items.c.id == item_id)
            .cte("above", recursive=True)
        )
        parent = items.alias("parent")
        above = above.union_all(
            select(parent.c.id, parent.c.parent_id, above.c.level + 1).where(
                parent.c.org_id == org_id, parent.c.id == above.c.parent_id, above.c.level <= MAX_DEPTH
            )
        )
        found = await self._require_session().scalar(
            select(exists().where(above.c.id == ancestor_id, above.c.level > 0))
        )
        return bool(found)

    async def shift_depths(self, org_id: uuid.UUID, root_id: uuid.UUID, delta: int) -> None:
        """Add ``delta`` to the depth of every descendant of ``root_id`` (not the root itself)."""
        below = _below(org_id, root_id)
        await self._require_session().execute(
            update(WorkItemModel)
            .where(WorkItemModel.org_id == org_id, WorkItemModel.id.in_(select(below.c.id).where(below.c.level > 0)))
            .values(depth=WorkItemModel.depth + delta)
            .execution_options(synchronize_session=False)
        )

    async def open_on_branch(self, org_id: uuid.UUID, project_id: uuid.UUID, branch: str) -> Sequence[WorkItem]:
        """Open items whose linked branch is ``branch``, oldest first (``work_items_branch_ix``)."""
        return await self._where(
            org_id,
            WorkItemModel.project_id == project_id,
            WorkItemModel.linked_branch == branch,
            is_open(WorkItemModel.state),
            order=[WorkItemModel.created_at],
        )

    async def in_progress(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[WorkItem]:
        """The project's items in progress, last updated first (``work_items_board_ix``)."""
        return await self._where(
            org_id,
            WorkItemModel.project_id == project_id,
            is_open(WorkItemModel.state),
            is_state(WorkItemModel.state, ItemState.IN_PROGRESS),
            order=[WorkItemModel.updated_at.desc()],
        )

    async def open_branches(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Sequence[str]:
        """Distinct linked branches of open items, in name order (``work_items_branch_ix``); as of ``moment``, of the
        items open then."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                WorkItemModel,
                moment,
                lambda t: and_(
                    t.c.org_id == org_id,
                    t.c.project_id == project_id,
                    t.c.linked_branch.is_not(None),
                    is_open(t.c.state),
                ),
            )
            return sorted({row.linked_branch for row in past if row.linked_branch is not None})
        rows = await self._require_session().scalars(
            select(WorkItemModel.linked_branch)
            .where(
                WorkItemModel.org_id == org_id,
                WorkItemModel.project_id == project_id,
                WorkItemModel.linked_branch.is_not(None),
                is_open(WorkItemModel.state),
            )
            .group_by(WorkItemModel.linked_branch)
            .order_by(WorkItemModel.linked_branch)
        )
        return [branch for branch in rows if branch is not None]

    async def titles_by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, ScopedTitle]:
        """Title, project and initiative of the items of these human ids, in one query (``work_items_human_uq``)."""
        if not human_ids:
            return {}
        rows = await self._require_session().execute(
            select(
                WorkItemModel.human_id, WorkItemModel.title, WorkItemModel.project_id, WorkItemModel.initiative_id
            ).where(WorkItemModel.org_id == org_id, WorkItemModel.human_id.in_(sorted(set(human_ids))))
        )
        return {row.human_id: ScopedTitle(row.human_id, row.title, row.project_id, row.initiative_id) for row in rows}

    async def open_titles(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[TitleRow]:
        """Id, human id and title of the project's open items, by human id (``work_items_board_ix``)."""
        rows = await self._require_session().execute(
            select(WorkItemModel.id, WorkItemModel.human_id, WorkItemModel.title)
            .where(WorkItemModel.org_id == org_id, WorkItemModel.project_id == project_id, is_open(WorkItemModel.state))
            .order_by(WorkItemModel.human_id)
        )
        return [TitleRow(row.id, row.human_id, row.title) for row in rows]

    async def _counts(self, *criteria: Any) -> ItemCounts:
        opened = is_open(WorkItemModel.state)
        row = (
            await self._require_session().execute(
                select(
                    func.count().filter(opened),
                    func.count().filter(opened, WorkItemModel.bucket == NOW),
                    func.count().filter(is_state(WorkItemModel.state, ItemState.DONE)),
                ).where(*criteria)
            )
        ).one()
        return ItemCounts(open=int(row[0]), now=int(row[1]), done=int(row[2]))

    async def _counts_then(self, moment: Moment, where: Callable[[Any], ColumnElement[bool]]) -> ItemCounts:
        """:meth:`_counts` of the items as they stood at ``moment``."""
        rows = AsOfReader(self._require_session()).union(WorkItemModel, moment, where).subquery("items_then")
        opened = is_open(rows.c.state)
        row = (
            await self._require_session().execute(
                select(
                    func.count().filter(opened),
                    func.count().filter(opened, rows.c.bucket == NOW),
                    func.count().filter(is_state(rows.c.state, ItemState.DONE)),
                ).select_from(rows)
            )
        ).one()
        return ItemCounts(open=int(row[0]), now=int(row[1]), done=int(row[2]))

    async def counts(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: Moment | None = None) -> ItemCounts:
        """Open, Now and done items of the project, from ``work_items_project_ix`` alone; as of ``moment``, then."""
        if moment is not None:
            return await self._counts_then(moment, lambda t: and_(t.c.org_id == org_id, t.c.project_id == project_id))
        return await self._counts(WorkItemModel.org_id == org_id, WorkItemModel.project_id == project_id)

    async def initiative_counts(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: Moment | None = None
    ) -> ItemCounts:
        """Items linked to the initiative (R22.3; ``work_items_initiative_ix``); as of ``moment``, then."""
        if moment is not None:
            return await self._counts_then(
                moment, lambda t: and_(t.c.org_id == org_id, t.c.initiative_id == initiative_id)
            )
        return await self._counts(WorkItemModel.org_id == org_id, WorkItemModel.initiative_id == initiative_id)

    async def now_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID], limit: int
    ) -> Page[WorkItem]:
        """The member's open items in bucket Now of those projects, in ``listItems``'s priority order
        (``work_items_assignee_ix``); ``next_cursor`` says more follow."""
        if not project_ids:
            return Page([], None)
        rows = list(
            await self._require_session().scalars(
                select(WorkItemModel)
                .where(
                    WorkItemModel.org_id == org_id,
                    WorkItemModel.assignee_member_id == member_id,
                    is_open(WorkItemModel.state),
                    WorkItemModel.project_id.in_(list(project_ids)),
                    WorkItemModel.bucket == NOW,
                )
                .order_by(WorkItemModel.priority_rank, WorkItemModel.updated_at.desc(), WorkItemModel.id)
                .limit(limit + 1)
            )
        )
        items = await self._items(org_id, rows[:limit])
        if len(rows) <= limit:
            return Page(items, None)
        last = rows[limit - 1]
        return Page(items, Cursor((last.priority_rank, last.updated_at.isoformat()), last.id).encode())


# -- dependencies -------------------------------------------------------------------------------------------------
@repository
class SqlDependencies(Repository[WorkItemDependencyModel, tuple[uuid.UUID, uuid.UUID, uuid.UUID]], DependencyGraph):
    """Blocker edges, acyclic per organization (R25.1); every change runs under the dependency lock."""

    async def lock(self, org_id: uuid.UUID) -> None:
        await lock_dependencies(self._require_session(), org_id)

    async def reaches(self, org_id: uuid.UUID, start: uuid.UUID, goal: uuid.UUID) -> bool:
        """True when following ``blocker → blocked`` edges from ``start`` reaches ``goal``; the walk reads at most
        10,000 rows (``UNION`` drops rows already reached, so a cycle ends it too)."""
        edges = _table(WorkItemDependencyModel)
        reach = select(literal(start, Uuid).label("id")).cte("reach", recursive=True)
        reach = reach.union(
            select(edges.c.blocked_id).where(edges.c.org_id == org_id, edges.c.blocker_id == reach.c.id)
        )
        reached = select(reach.c.id).limit(REACH_LIMIT).subquery("reached")
        found = await self._require_session().scalar(select(exists().where(reached.c.id == goal)))
        return bool(found)

    async def add(self, org_id: uuid.UUID, blocker: uuid.UUID, blocked: uuid.UUID, member_id: uuid.UUID | None) -> bool:
        """False when the edge exists."""
        return await insert_if_absent(
            self._require_session(),
            _table(WorkItemDependencyModel),
            {"org_id": org_id, "blocker_id": blocker, "blocked_id": blocked, "created_by_member_id": member_id},
            key=("org_id", "blocker_id", "blocked_id"),
        )

    async def remove(self, org_id: uuid.UUID, blocker: uuid.UUID, blocked: uuid.UUID) -> bool:
        result = await self._require_session().execute(
            delete(WorkItemDependencyModel).where(
                WorkItemDependencyModel.org_id == org_id,
                WorkItemDependencyModel.blocker_id == blocker,
                WorkItemDependencyModel.blocked_id == blocked,
            )
        )
        return result.rowcount == 1  # type: ignore[attr-defined]

    async def _rows(self, *criteria: Any) -> list[DependencyRow]:
        blocker = aliased(WorkItemModel, name="blocker")
        blocked = aliased(WorkItemModel, name="blocked")
        edge = WorkItemDependencyModel
        rows = await self._require_session().execute(
            select(
                edge.blocker_id,
                edge.blocked_id,
                blocker.human_id.label("blocker_human_id"),
                blocked.human_id.label("blocked_human_id"),
                blocker.state.label("blocker_state"),
                edge.created_at,
            )
            .join(blocker, and_(blocker.org_id == edge.org_id, blocker.id == edge.blocker_id))
            .join(blocked, and_(blocked.org_id == edge.org_id, blocked.id == edge.blocked_id))
            .where(*criteria)
            .order_by(edge.created_at, edge.blocker_id, edge.blocked_id)
        )
        return [
            DependencyRow(
                row.blocker_id,
                row.blocked_id,
                row.blocker_human_id,
                row.blocked_human_id,
                ItemState(row.blocker_state),
                row.created_at,
            )
            for row in rows
        ]

    async def blockers(self, org_id: uuid.UUID, item_id: uuid.UUID) -> Sequence[DependencyRow]:
        """Edges where the item is ``blocked`` (``work_item_dependencies_blocked_ix``), oldest first."""
        edge = WorkItemDependencyModel
        return await self._rows(edge.org_id == org_id, edge.blocked_id == item_id)

    async def blocking(self, org_id: uuid.UUID, item_id: uuid.UUID) -> Sequence[DependencyRow]:
        """Edges where the item is ``blocker`` (the primary key), oldest first."""
        edge = WorkItemDependencyModel
        return await self._rows(edge.org_id == org_id, edge.blocker_id == item_id)

    async def open_blockers(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[str]]:
        """Human ids of each item's open blockers, oldest edge first; items without one are left out."""
        if not item_ids:
            return {}
        edge = WorkItemDependencyModel
        found: dict[uuid.UUID, list[str]] = {}
        for row in await self._rows(edge.org_id == org_id, edge.blocked_id.in_(list(item_ids))):
            if row.blocker_state.open:
                found.setdefault(row.blocked_id, []).append(row.blocker_human_id)
        return found


# -- plans --------------------------------------------------------------------------------------------------------
def _revision_values(org_id: uuid.UUID, revision: Revision) -> dict[str, Any]:
    return {
        **attribution_columns(revision.attribution),
        "org_id": org_id,
        "plan_id": revision.plan_id,
        "version": revision.version,
        "body_text_id": required_text_id(revision.body, "plan_revisions.body_text_id"),
        "body_sha256": bytes.fromhex(revision.sha256),
        "body_changed": revision.body_changed,
        "reason_text_id": text_id(revision.reason, "plan_revisions.reason_text_id"),
        "approval_covered_version": revision.approval_covered_version,
        "created_at": revision.created_at,
        "member_id": revision.member_id,
    }


def _plan_values(plan: Plan) -> dict[str, Any]:
    return {
        "org_id": plan.org_id,
        "id": plan.id,
        "human_id": plan.human_id,
        "kind": plan.kind.value,
        "project_id": plan.project_id,
        "initiative_id": plan.initiative_id,
        "title": plan.title,
        "path_hint": plan.path_hint,
        "state": plan.state.value if plan.state is not None else None,
        "current_version": plan.version,
        "body_sha256": bytes.fromhex(plan.sha256),
        "approved_version": plan.approved_version,
        "approved_by_member_id": plan.approved_by_member_id,
        "approved_at": plan.approved_at,
        "superseded_by_plan_id": plan.superseded_by_plan_id,
        "imported": plan.imported,
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
    }


def _plan_settings(plan: Plan) -> dict[str, Any]:
    """The owner and the settings, versioned apart from the body (``settings_version``, R26.9)."""
    return {
        "owner_member_id": plan.owner_member_id,
        "open_to_take": plan.open_to_take,
        "default_accountable_member_id": plan.default_accountable_member_id,
        "milestone_id": plan.milestone_id,
        "settings_version": plan.settings_version,
    }


async def _plan_projection(
    session: AsyncSession, org_id: uuid.UUID, rows: Sequence[PlanModel], moment: Moment | None = None
) -> list[Plan]:
    """Plans of ``rows`` with their bodies, last body authors and anchors: the current ones, or as of ``moment``
    the revisions and anchors written by then (both insert-only)."""
    if not rows:
        return []
    plan_ids = [row.id for row in rows]
    wanted = {(row.id, row.current_version) for row in rows}
    revisions: Any = _table(PlanRevisionModel)
    if moment is not None:
        revisions = (
            AsOfReader(session)
            .union(PlanRevisionModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.plan_id.in_(plan_ids)))
            .subquery("revisions")
        )
    bodies: dict[uuid.UUID, uuid.UUID] = {}
    for plan_id, version, body_text_id in await session.execute(
        select(revisions.c.plan_id, revisions.c.version, revisions.c.body_text_id).where(
            revisions.c.org_id == org_id,
            revisions.c.plan_id.in_(plan_ids),
            revisions.c.version.in_(sorted({version for _, version in wanted})),
        )
    ):
        if (plan_id, version) in wanted:
            bodies[plan_id] = body_text_id
    authors: dict[uuid.UUID, uuid.UUID | None] = {}
    for plan_id, member_id in await session.execute(
        select(revisions.c.plan_id, revisions.c.member_id)
        .where(revisions.c.org_id == org_id, revisions.c.plan_id.in_(plan_ids), revisions.c.body_changed)
        .ext(distinct_on(revisions.c.plan_id))
        .order_by(revisions.c.plan_id, revisions.c.version.desc())
    ):
        authors[plan_id] = member_id
    anchors: dict[uuid.UUID, dict[str, Anchor]] = {row.id: {} for row in rows}
    if moment is None:
        anchor_rows = list(
            await session.scalars(
                select(PlanAnchorModel)
                .where(PlanAnchorModel.org_id == org_id, PlanAnchorModel.plan_id.in_(plan_ids))
                .order_by(PlanAnchorModel.plan_id, PlanAnchorModel.anchor)
                .execution_options(populate_existing=True)
            )
        )
    else:
        anchor_rows = await AsOfReader(session).models(
            PlanAnchorModel,
            moment,
            lambda t: and_(t.c.org_id == org_id, t.c.plan_id.in_(plan_ids)),
            order_by=lambda c: [c.plan_id, c.anchor],
        )
    for anchor in anchor_rows:
        anchors[anchor.plan_id][anchor.anchor] = Anchor(
            anchor.anchor, anchor.heading, anchor.first_version, anchor.last_version
        )
    texts = await text_fields(session, org_id, bodies.values())
    return [
        Plan(
            id=row.id,
            org_id=row.org_id,
            human_id=row.human_id,
            kind=PlanKind(row.kind),
            project_id=row.project_id,
            initiative_id=row.initiative_id,
            title=row.title,
            body=texts[bodies[row.id]],
            sha256=bytes(row.body_sha256).hex(),
            created_at=row.created_at,
            updated_at=row.updated_at,
            state=PlanState(row.state) if row.state is not None else None,
            version=row.current_version,
            path_hint=row.path_hint,
            approved_version=row.approved_version,
            approved_by_member_id=row.approved_by_member_id,
            approved_at=row.approved_at,
            superseded_by_plan_id=row.superseded_by_plan_id,
            last_revised_by_member_id=authors.get(row.id),
            imported=row.imported,
            anchors=anchors[row.id],
            owner_member_id=row.owner_member_id,
            open_to_take=row.open_to_take,
            default_accountable_member_id=row.default_accountable_member_id,
            milestone_id=row.milestone_id,
            settings_version=row.settings_version,
        )
        for row in rows
    ]


@repository
class SqlPlans(Repository[PlanModel, tuple[uuid.UUID, uuid.UUID]], PlanRepository):
    """Plans with their revisions (``plan_revisions``) and anchors (``plan_anchors``)."""

    async def _plans(self, org_id: uuid.UUID, rows: Sequence[PlanModel]) -> list[Plan]:
        return await _plan_projection(self._require_session(), org_id, rows)

    async def _where(self, org_id: uuid.UUID, *criteria: Any) -> list[Plan]:
        rows = list(
            await self._require_session().scalars(
                select(PlanModel)
                .where(PlanModel.org_id == org_id, *criteria)
                .order_by(PlanModel.id)
                .execution_options(populate_existing=True)
            )
        )
        return await self._plans(org_id, rows)

    async def get(self, org_id: uuid.UUID, plan_id: uuid.UUID) -> Plan | None:
        found = await self._where(org_id, PlanModel.id == plan_id)
        return found[0] if found else None

    async def many(self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Plan]:
        """The plans of ``plan_ids`` that exist, by id, in one query (``plans_pkey``)."""
        if not plan_ids:
            return {}
        return {plan.id: plan for plan in await self._where(org_id, PlanModel.id.in_(sorted(set(plan_ids))))}

    async def get_by_human_id(self, org_id: uuid.UUID, human_id: str) -> Plan | None:
        found = await self._where(org_id, PlanModel.human_id == human_id)
        return found[0] if found else None

    async def get_imported_by_path(self, org_id: uuid.UUID, path: str) -> Plan | None:
        """The imported plan or doc whose ``path_hint`` is ``path`` (``plans_imported_path_ix``); the oldest when
        more than one was imported from the same path."""
        found = await self._where(org_id, PlanModel.imported.is_(True), PlanModel.path_hint == path)
        return min(found, key=lambda plan: (plan.created_at, plan.id)) if found else None

    async def human_ids(self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        """The P- ids of these plans that exist, in one statement on the primary key."""
        if not plan_ids:
            return {}
        rows = await self._require_session().execute(
            select(PlanModel.id, PlanModel.human_id).where(
                PlanModel.org_id == org_id, PlanModel.id.in_(sorted(set(plan_ids)))
            )
        )
        return {row.id: row.human_id for row in rows}

    async def many_by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, Plan]:
        """The plans of these human ids that exist, with their current body (``plans_human_uq``)."""
        if not human_ids:
            return {}
        return {plan.human_id: plan for plan in await self._where(org_id, PlanModel.human_id.in_(list(human_ids)))}

    async def _write_anchors(self, plan: Plan) -> None:
        session = self._require_session()
        for anchor in sorted(plan.anchors.values(), key=lambda value: value.anchor):
            await upsert(
                session,
                _table(PlanAnchorModel),
                {
                    "org_id": plan.org_id,
                    "plan_id": plan.id,
                    "anchor": anchor.anchor,
                    "heading": anchor.heading,
                    "first_version": anchor.first_version,
                    "last_version": anchor.last_version,
                },
                key=("org_id", "plan_id", "anchor"),
            )

    async def add(self, plan: Plan, revision: Revision) -> None:
        """Insert the plan, its first revision and its anchors."""
        session = self._require_session()
        await session.execute(insert(PlanModel).values(**_plan_values(plan), **_plan_settings(plan)))
        await session.execute(insert(PlanRevisionModel).values(_revision_values(plan.org_id, revision)))
        await self._write_anchors(plan)

    async def save(self, plan: Plan, *, based_on: int, revision: Revision | None) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """Update the plan ``WHERE current_version = based_on``, then insert ``revision`` when given and write the
        anchors; a stale version raises before anything is written."""
        session = self._require_session()
        await write_versioned(
            session,
            PlanModel,
            {"org_id": plan.org_id, "id": plan.id},
            _changes(_plan_values(plan), "org_id", "id", "human_id", "created_at"),
            based_on=based_on,
            version_column="current_version",
        )
        if revision is not None:
            await session.execute(insert(PlanRevisionModel).values(_revision_values(plan.org_id, revision)))
        await self._write_anchors(plan)

    async def save_settings(self, plan: Plan, *, based_on_settings: int) -> None:
        """The owner and the settings ``WHERE settings_version = based_on_settings`` (``StaleVersion`` with the
        stored one): never the body's ``current_version`` nor its approval, which ``save`` writes and this leaves."""
        await write_versioned(
            self._require_session(),
            PlanModel,
            {"org_id": plan.org_id, "id": plan.id},
            _plan_settings(plan),
            based_on=based_on_settings,
            version_column="settings_version",
        )

    async def list(self, org_id: uuid.UUID, query: PlanQuery, page: PageRequest) -> Page[Plan]:
        """``listPlans``: ``updated_at`` descending, then id; plans of the visible projects and initiatives."""
        if not query.visible_projects and not query.visible_initiatives:
            return Page([], None)
        order = sort("updated_at")
        after = position(page, PlanModel, org_id=org_id, sort_property="updated_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(*_plan_criteria(root, org_id, query))

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        plans = {plan.id: plan for plan in await self._plans(org_id, window.items)}
        return page_of(window, lambda row: plans[row.id], sort_property="updated_at")

    async def _revisions(self, org_id: uuid.UUID, rows: Sequence[PlanRevisionModel]) -> list[Revision]:
        texts = await text_fields(
            self._require_session(),
            org_id,
            [*(row.body_text_id for row in rows), *(row.reason_text_id for row in rows)],
        )
        return [
            Revision(
                plan_id=row.plan_id,
                version=row.version,
                body=texts[row.body_text_id],
                sha256=bytes(row.body_sha256).hex(),
                body_changed=row.body_changed,
                reason=texts[row.reason_text_id] if row.reason_text_id is not None else None,
                created_at=row.created_at,
                member_id=row.member_id,
                approval_covered_version=row.approval_covered_version,
                attribution=attribution_of(org_id, row),
            )
            for row in rows
        ]

    async def revisions(
        self, org_id: uuid.UUID, plan_id: uuid.UUID, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[Revision]:
        """``listPlanRevisions``: newest first; the version is the whole key, so the cursor carries no id. As of
        ``moment``, the revisions recorded by then (revisions are never changed: their insert is their version)."""
        after = page.after.sort_key if page.after is not None else None
        if after is not None and (not isinstance(after, int) or isinstance(after, bool)):
            raise ValidationFailed("The cursor is not one this API returned.", errors=[("/cursor", "invalid cursor")])
        if moment is not None:
            rows = await AsOfReader(self._require_session()).models(
                PlanRevisionModel,
                moment,
                lambda t: and_(
                    t.c.org_id == org_id, t.c.plan_id == plan_id, *([t.c.version < after] if after is not None else [])
                ),
                order_by=lambda c: [c.version.desc()],
                limit=page.limit + 1,
            )
        else:
            criteria: list[Any] = [PlanRevisionModel.org_id == org_id, PlanRevisionModel.plan_id == plan_id]
            if after is not None:
                criteria.append(PlanRevisionModel.version < after)
            rows = list(
                await self._require_session().scalars(
                    select(PlanRevisionModel)
                    .where(*criteria)
                    .order_by(PlanRevisionModel.version.desc())
                    .limit(page.limit + 1)
                    .execution_options(populate_existing=True)
                )
            )
        revisions = await self._revisions(org_id, rows[: page.limit])
        more = len(rows) > page.limit
        return Page(revisions, Cursor((revisions[-1].version,), None).encode() if more else None)

    async def revision(self, org_id: uuid.UUID, plan_id: uuid.UUID, version: int) -> Revision | None:
        row = await self._require_session().get(PlanRevisionModel, (org_id, plan_id, version), populate_existing=True)
        found = await self._revisions(org_id, [row] if row is not None else [])
        return found[0] if found else None


def _plan_criteria(root: Any, org_id: uuid.UUID, query: PlanQuery) -> list[Any]:
    """A plan list's filter over a model's columns or a table's (``t.c``), now and as of a moment alike."""
    visible: list[Any] = []
    if query.visible_projects:
        visible.append(root.project_id.in_(list(query.visible_projects)))
    if query.visible_initiatives:
        visible.append(root.initiative_id.in_(list(query.visible_initiatives)))
    criteria: list[Any] = [root.org_id == org_id, or_(*visible)]
    if query.project_id is not None:
        criteria.append(root.project_id == query.project_id)
    if query.initiative_id is not None:
        criteria.append(root.initiative_id == query.initiative_id)
    if query.kind is not None:
        criteria.append(root.kind == query.kind.value)
    if query.state is not None:
        criteria.append(root.state == query.state.value)
    if query.text:
        pattern = _contains(query.text)
        criteria.append(
            or_(
                func.lower(root.title).like(pattern, escape="\\"),
                func.lower(root.human_id).like(pattern, escape="\\"),
            )
        )
    return criteria


# -- labels, comments, watchers -----------------------------------------------------------------------------------
def _label(row: LabelModel) -> Label:
    return Label(id=row.id, org_id=row.org_id, name=row.name, color=row.color, created_at=row.created_at)


@repository
class SqlLabels(Repository[LabelModel, tuple[uuid.UUID, uuid.UUID]], LabelRepository):
    async def list(self, org_id: uuid.UUID, page: PageRequest, *, moment: Moment | None = None) -> Page[Label]:
        """``listLabels``: by ``(lower(name), id)`` (``labels_name_uq``); as of ``moment``, the labels then."""
        if moment is not None:
            rows, cursor = await keyset_as_of(
                self._require_session(),
                LabelModel,
                moment,
                lambda t: t.c.org_id == org_id,
                page,
                org_id=org_id,
                keys=[AsOfKey("name_key", compute=lambda c: func.lower(c.name))],
            )
            return Page([_label(row) for row in rows], cursor)
        order = sort("name_key", descending=False)
        after = position(page, LabelModel, org_id=org_id, sort_property="name_key")
        spec: Specification[LabelModel] = Specification(lambda root, statement: statement.where(root.org_id == org_id))
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        return page_of(window, _label, sort_property="name_key")

    async def add(self, label: Label) -> None:
        """``DuplicateRecord("/name")`` when ``lower(name)`` is taken (``labels_name_uq``)."""
        try:
            await self._require_session().execute(
                insert(LabelModel).values(
                    org_id=label.org_id, id=label.id, name=label.name, color=label.color, created_at=label.created_at
                )
            )
        except IntegrityError as error:
            if _unique(error, "labels_name_uq"):
                raise DuplicateRecord("/name") from error
            raise

    async def by_keys(self, org_id: uuid.UUID, keys: Collection[str]) -> Mapping[str, Label]:
        """Labels by ``label_key(name)``: found through ``lower(name)`` (the unique index) and kept when their own
        key is one asked for."""
        if not keys:
            return {}
        wanted = set(keys)
        rows = await self._require_session().scalars(
            select(LabelModel).where(LabelModel.org_id == org_id, LabelModel.name_key.in_(sorted(wanted)))
        )
        return {label_key(row.name): _label(row) for row in rows if label_key(row.name) in wanted}

    async def many(self, org_id: uuid.UUID, label_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Label]:
        if not label_ids:
            return {}
        rows = await self._require_session().scalars(
            select(LabelModel).where(LabelModel.org_id == org_id, LabelModel.id.in_(list(label_ids)))
        )
        return {row.id: _label(row) for row in rows}


AUTHOR = {"member_id": "author_member_id"}
"""``comments`` names the member of its attribution ``author_member_id``."""


def _author(org_id: uuid.UUID, row: CommentModel) -> Attribution:
    author = attribution_of(org_id, row, names=AUTHOR)
    if author is None:
        raise ValueError(f"comment {row.id} has no trust: every comment is written with its whole attribution")
    return author


@repository
class SqlComments(Repository[CommentModel, tuple[uuid.UUID, uuid.UUID]], CommentRepository):
    """Comments; their mentions are written by the inbox's mention delivery and read here."""

    async def _comments(self, org_id: uuid.UUID, rows: Sequence[CommentModel]) -> list[Comment]:
        if not rows:
            return []
        session = self._require_session()
        mentions: dict[uuid.UUID, list[uuid.UUID]] = {row.id: [] for row in rows}
        for source_id, member_id, team_id in await session.execute(
            select(MentionModel.source_id, MentionModel.member_id, MentionModel.team_id)
            .where(
                MentionModel.org_id == org_id,
                MentionModel.source_type == literal_column("'comment'"),
                MentionModel.source_id.in_(list(mentions)),
            )
            .order_by(MentionModel.source_id, MentionModel.created_at, MentionModel.id)
        ):
            target = member_id if member_id is not None else team_id
            if target is not None:
                mentions[source_id].append(target)
        texts = await text_fields(session, org_id, [row.text_id for row in rows if row.deleted_at is None])
        return [
            Comment(
                id=row.id,
                org_id=row.org_id,
                item_id=row.item_id,
                attribution=_author(org_id, row),
                text=texts[row.text_id]
                if row.deleted_at is None
                else TextField("comment", "", row.author_member_id, text_id=row.text_id),
                created_at=row.created_at,
                edited_at=row.edited_at,
                deleted_at=row.deleted_at,
                mentions=tuple(mentions[row.id]),
                version=row.version,
            )
            for row in rows
        ]

    async def get(self, org_id: uuid.UUID, comment_id: uuid.UUID) -> Comment | None:
        row = await self._require_session().get(CommentModel, (org_id, comment_id), populate_existing=True)
        found = await self._comments(org_id, [row] if row is not None else [])
        return found[0] if found else None

    async def items_of(self, org_id: uuid.UUID, comment_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]:
        if not comment_ids:
            return {}
        rows = await self._require_session().execute(
            select(CommentModel.id, CommentModel.item_id).where(
                CommentModel.org_id == org_id, CommentModel.id.in_(list(comment_ids))
            )
        )
        return dict(rows.all())

    @staticmethod
    def _values(comment: Comment) -> dict[str, Any]:
        return {
            **attribution_columns(comment.attribution, names=AUTHOR),
            "org_id": comment.org_id,
            "id": comment.id,
            "item_id": comment.item_id,
            "text_id": required_text_id(comment.text, "comments.text_id"),
            "created_at": comment.created_at,
            "edited_at": comment.edited_at,
            "deleted_at": comment.deleted_at,
        }

    async def add(self, comment: Comment) -> None:
        await self._require_session().execute(
            insert(CommentModel).values(**self._values(comment), version=comment.version)
        )

    async def save(self, comment: Comment, *, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        await write_versioned(
            self._require_session(),
            CommentModel,
            {"org_id": comment.org_id, "id": comment.id},
            {**_changes(self._values(comment), "org_id", "id", "item_id", "created_at"), "version": comment.version},
            based_on=based_on,
        )

    async def for_item(
        self, org_id: uuid.UUID, item_id: uuid.UUID, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[Comment]:
        """``listComments``: oldest first (``comments_item_ix``), deleted comments included without their text. As of
        ``moment``, the comments then, each as it stood then (texts keep no versions: an edited comment shows its
        current text)."""
        if moment is not None:
            rows, cursor = await keyset_as_of(
                self._require_session(),
                CommentModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.item_id == item_id),
                page,
                org_id=org_id,
                keys=[AsOfKey("created_at")],
            )
            return Page(await self._comments(org_id, rows), cursor)
        order = sort("created_at", descending=False)
        after = position(page, CommentModel, org_id=org_id, sort_property="created_at")
        spec: Specification[CommentModel] = Specification(
            lambda root, statement: statement.where(root.org_id == org_id, root.item_id == item_id)
        )
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        comments = {comment.id: comment for comment in await self._comments(org_id, window.items)}
        return page_of(window, lambda row: comments[row.id], sort_property="created_at")


INFORMED = "informed"


@repository
class SqlWatchers(Repository[WatcherModel, tuple[uuid.UUID, uuid.UUID, uuid.UUID]], WatchRepository):
    """Watchers, who are the informed people of an item (ADR 0044): each write goes to ``watchers`` and to
    ``work_item_roles`` (role ``informed``) until the release that drops ``watchers``, so the two never disagree."""

    async def add(self, org_id: uuid.UUID, item_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        """False when the member already watches the item."""
        session = self._require_session()
        added = await insert_if_absent(
            session,
            _table(WatcherModel),
            {"org_id": org_id, "item_id": item_id, "member_id": member_id},
            key=("org_id", "item_id", "member_id"),
        )
        await session.execute(
            pg_insert(WorkItemRoleModel)
            .values(org_id=org_id, item_id=item_id, role=INFORMED, member_id=member_id, created_by_member_id=member_id)
            .on_conflict_do_nothing(index_elements=["org_id", "item_id", "role", "holder_id"])
        )
        return added

    async def remove(self, org_id: uuid.UUID, item_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        session = self._require_session()
        result = await session.execute(
            delete(WatcherModel).where(
                WatcherModel.org_id == org_id, WatcherModel.item_id == item_id, WatcherModel.member_id == member_id
            )
        )
        await session.execute(
            delete(WorkItemRoleModel).where(
                WorkItemRoleModel.org_id == org_id,
                WorkItemRoleModel.item_id == item_id,
                WorkItemRoleModel.role == INFORMED,
                WorkItemRoleModel.holder_id == member_id,
            )
        )
        return result.rowcount == 1  # type: ignore[attr-defined]

    async def watchers(self, org_id: uuid.UUID, item_id: uuid.UUID) -> Sequence[uuid.UUID]:
        """The item's watchers, earliest first (the primary key)."""
        rows = await self._require_session().scalars(
            select(WatcherModel.member_id)
            .where(WatcherModel.org_id == org_id, WatcherModel.item_id == item_id)
            .order_by(WatcherModel.created_at, WatcherModel.member_id)
        )
        return list(rows)

    async def watching(
        self, org_id: uuid.UUID, member_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        """Which of these items the member watches (``watchers_member_ix``)."""
        if not item_ids:
            return set()
        rows = await self._require_session().scalars(
            select(WatcherModel.item_id).where(
                WatcherModel.org_id == org_id,
                WatcherModel.member_id == member_id,
                WatcherModel.item_id.in_(list(item_ids)),
            )
        )
        return set(rows)


# -- search ------------------------------------------------------------------------------------------------------
SEARCH = text(
    "SELECT kind, record_id, project_id, initiative_id, title, snippet, rank "
    "FROM baton.baton_search_documents(:query, CAST(:projects AS uuid[]), CAST(:kinds AS text[]), :limit)"
)
"""The definer function ranks, limits and orders by the contract's sort (rank descending, kind, record id)."""


@repository
class SqlSearchIndex(Repository[SearchDocumentModel, tuple[uuid.UUID, str, uuid.UUID]], SearchIndex):
    """``search_documents``: one row per searchable record, written here, read through ``baton_search_documents``
    (the GIN index is usable only without the tenant policy, which ``LIKE`` and ``@@`` do not pass)."""

    async def upsert(self, org_id: uuid.UUID, document: SearchDocument) -> None:
        """Insert or replace the record's document; ``updated_at`` is the database's clock."""
        await upsert(
            self._require_session(),
            _table(SearchDocumentModel),
            {
                "org_id": org_id,
                "kind": document.kind.value,
                "record_id": document.record_id,
                "project_id": document.project_id,
                "initiative_id": document.initiative_id,
                "title": document.title,
                "body": document.body,
                "author_member_id": document.author_member_id,
                "updated_at": func.now(),
            },
            key=("org_id", "kind", "record_id"),
        )

    async def remove(self, org_id: uuid.UUID, kind: DocumentKind, record_id: uuid.UUID) -> None:
        await self._require_session().execute(
            delete(SearchDocumentModel).where(
                SearchDocumentModel.org_id == org_id,
                SearchDocumentModel.kind == kind.value,
                SearchDocumentModel.record_id == record_id,
            )
        )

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
        """Ranked matches of the visible projects and of no project, paged through the first 100. The function
        reads the organization from the unit's ``baton.org_id``, which is ``org_id``."""
        end = min(offset + limit, SEARCH_LIMIT)
        if end <= offset or not kinds:
            return []
        rows = await self._require_session().execute(
            SEARCH,
            {
                "query": query,
                "projects": sorted(project_ids),
                "kinds": sorted(kind.value for kind in kinds),
                "limit": end,
            },
        )
        return [
            SearchHit(
                kind=DocumentKind(row.kind),
                record_id=row.record_id,
                title=row.title,
                snippet=row.snippet or "",
                project_id=row.project_id,
                initiative_id=row.initiative_id,
                rank=float(row.rank),
            )
            for row in list(rows)[offset:end]
        ]


# -- the past: items, plans and board limits as of a moment -----------------------------------------------------------
_NO_DUE = dt.date(9999, 12, 31)
"""``due_key``'s value for an item without a due date (the model's computed key), which sorts it last."""


def _as_of_keys(order: Any) -> list[AsOfKey]:
    """``listItems``' order as keys of an as_of page: ``due_key`` is computed from the past row's ``due_date``."""
    return [
        AsOfKey(
            item.property,
            descending=item.direction == "desc",
            compute=(lambda columns: func.coalesce(columns.due_date, literal(_NO_DUE)))
            if item.property == "due_key"
            else None,
        )
        for item in order.orders
        if item.property != "id"
    ]


_CLOSED_STEPS = frozenset({"done", "skipped", "unverified"})
"""The states a step a pending step waits for no longer holds it back in (execution's ``StepState.closed``)."""


def _unit_tables(session: AsyncSession, org_id: uuid.UUID, moment: Moment | None) -> UnitTables:
    """My work's tables now, or their rows valid at ``moment`` (each filtered on the organization; the read's own
    filters reach both halves of each union)."""
    if moment is None:
        return CURRENT
    reader = AsOfReader(session)

    def org(t: Any) -> ColumnElement[bool]:
        return t.c.org_id == org_id

    return UnitTables(
        items=reader.union(WorkItemModel, moment, org).subquery("items_then"),
        item_roles=reader.union(WorkItemRoleModel, moment, org).subquery("item_roles_then"),
        steps=reader.union_of("run_steps", STEP_COLUMNS, moment, org).subquery("steps_then"),
        runs=reader.union_of("progress_runs", RUN_COLUMNS, moment, org).subquery("runs_then"),
        step_roles=reader.union_of("run_step_roles", STEP_ROLE_COLUMNS, moment, org).subquery("step_roles_then"),
        run_items=reader.union(WorkItemModel, moment, org).subquery("run_items_then"),
    )


def _place(row: Any) -> UnitPlace:
    due: dt.date = row.due
    if row.kind == 0:
        return UnitPlace(None if due == UNDATED else due, UnitKind.ITEM, None, None, str(row.key))
    return UnitPlace(None if due == UNDATED else due, UnitKind.STEP, row.run_id, int(row.number), str(row.key))


def _responsible(row: Any) -> Holder | None:
    """A step's responsible from its columns, as execution's ``Step.responsible`` reads them."""
    if row.assignee_lane_id is not None:
        return Holder.lane(row.assignee_lane_id, agent=row.assignee_agent_id, person=row.assignee_member_id)
    if row.assignee_agent_id is not None:
        return Holder.agent(row.assignee_agent_id, person=row.assignee_member_id)
    if row.assignee_team_id is not None:
        return Holder.team(row.assignee_team_id)
    if row.assignee_member_id is not None:
        return Holder.person(row.assignee_member_id)
    return None


def _role_holder(row: Any, people: Mapping[uuid.UUID, uuid.UUID | None]) -> Holder:
    if row.agent_id is not None:
        return Holder.agent(row.agent_id, person=people.get(row.agent_id))
    if row.team_id is not None:
        return Holder.team(row.team_id)
    return Holder.person(row.member_id)


@repository
class SqlHeldUnits(Repository[WorkItemModel, tuple[uuid.UUID, uuid.UUID]], HeldUnits):
    """My work (``listAssignments``): one statement pages over items and steps in My work's order (board.py's
    ``units_page_statement``), then the page's items and steps load by id, a statement per table whatever the page's
    size; execution's tables are read by name. As of a moment, every table is read through its history, and the
    reader's rights are those of the time of the read."""

    async def page(
        self, org_id: uuid.UUID, query: UnitQuery, *, after: UnitPlace | None, limit: int, moment: Moment | None = None
    ) -> list[UnitRow]:
        if query.held.holds_nothing or query.seen.nothing:
            return []
        session = self._require_session()
        tables = _unit_tables(session, org_id, moment)
        rows = await session.execute(units_page_statement(org_id, query, after=after, limit=limit, tables=tables))
        return [UnitRow(_place(row), row.id, row.item_id if row.kind == 1 else None) for row in rows]

    async def counts(self, org_id: uuid.UUID, query: UnitQuery, *, teams: Collection[uuid.UUID]) -> UnitCounts:
        if query.held.holds_nothing or query.seen.nothing:
            return UnitCounts(0, 0)
        row = (await self._require_session().execute(units_counts_statement(org_id, query, teams=teams))).one()
        return UnitCounts(int(row.items), int(row.steps), int(row.team_items), int(row.team_steps))

    async def items(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, WorkItem]:
        wanted = sorted(set(item_ids))
        if not wanted:
            return {}
        session = self._require_session()
        if moment is None:
            rows: Sequence[WorkItemModel] = list(
                await session.scalars(
                    select(WorkItemModel)
                    .where(WorkItemModel.org_id == org_id, WorkItemModel.id.in_(wanted))
                    .execution_options(populate_existing=True)
                )
            )
        else:
            rows = await AsOfReader(session).models(
                WorkItemModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(wanted))
            )
        return {item.id: item for item in await _item_projection(session, org_id, rows, moment)}

    async def steps(
        self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, ListedStep]:
        """The steps with their runs, roles and goals, and every step of their runs for what a pending step waits
        for: the runs' steps, the runs, the dependencies, the roles, the roles' agents and the goals, one statement
        each."""
        wanted = sorted(set(step_ids))
        if not wanted:
            return {}
        session = self._require_session()
        reader = AsOfReader(session)

        def rows_of(name: str, columns: tuple[tuple[str, Any], ...], where: Callable[[Any], Any]) -> Any:
            named = named_table(name, columns)
            if moment is None:
                return select(*named.c).where(where(named))
            return reader.union_of(name, columns, moment, where)

        page = rows_of("run_steps", STEP_COLUMNS, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(wanted))).subquery()
        run_ids = select(page.c.run_id)
        steps = list(
            await session.execute(
                rows_of("run_steps", STEP_COLUMNS, lambda t: and_(t.c.org_id == org_id, t.c.run_id.in_(run_ids)))
            )
        )
        found_runs = sorted({row.run_id for row in steps})
        runs = {
            row.id: row
            for row in await session.execute(
                rows_of("progress_runs", RUN_COLUMNS, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(found_runs)))
            )
        }
        waiting: dict[uuid.UUID, list[uuid.UUID]] = {}
        for edge in await session.execute(
            rows_of(
                "step_dependencies", DEPENDENCY_COLUMNS, lambda t: and_(t.c.org_id == org_id, t.c.step_id.in_(wanted))
            )
        ):
            waiting.setdefault(edge.step_id, []).append(edge.depends_on)
        roles = list(
            await session.execute(
                rows_of(
                    "run_step_roles", STEP_ROLE_COLUMNS, lambda t: and_(t.c.org_id == org_id, t.c.step_id.in_(wanted))
                )
            )
        )
        agent_ids = sorted({row.agent_id for row in roles if row.agent_id is not None})
        people: dict[uuid.UUID, uuid.UUID | None] = {}
        if agent_ids:
            people = {
                row.id: row.member_id
                for row in await session.execute(
                    rows_of("agents", AGENT_COLUMNS, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(agent_ids)))
                )
            }
        held: dict[tuple[uuid.UUID, str], set[Holder]] = {}
        for row in roles:
            held.setdefault((row.step_id, row.role), set()).add(_role_holder(row, people))
        goals = await text_fields(session, org_id, [run.goal_text_id for run in runs.values()])
        by_id = {row.id: row for row in steps}
        listed: dict[uuid.UUID, ListedStep] = {}
        for step_id in wanted:
            row = by_id.get(step_id)
            run = runs.get(row.run_id) if row is not None else None
            if row is None or run is None:
                continue
            listed[step_id] = ListedStep(
                run_id=run.id,
                item_id=run.item_id,
                step_id=row.id,
                number=row.number,
                name=row.name,
                state=row.state,
                kind_of_work=row.kind_of_work,
                estimate_minutes=row.estimate_minutes,
                version=row.version,
                responsible=_responsible(row),
                accountable=row.accountable_member_id or run.owner_member_id,
                consulted=frozenset(held.get((row.id, "consulted"), set())),
                informed=frozenset(held.get((row.id, "informed"), set())),
                project_id=run.project_id,
                plan_id=run.plan_id,
                goal=goals.get(run.goal_text_id) if run.goal_text_id is not None else None,
                waits_for=_waits_for(row, waiting.get(row.id, ()), by_id),
            )
        return listed

    async def type_names(self, org_id: uuid.UUID, keys: Collection[str]) -> dict[str, str]:
        """The organization's names of the item types ``keys`` names, as they are now (a name is a label)."""
        wanted = sorted(set(keys))
        if not wanted:
            return {}
        rows = await self._require_session().execute(
            select(item_types.c.key, item_types.c.name).where(
                item_types.c.org_id == org_id, item_types.c.key.in_(wanted)
            )
        )
        return {str(key): str(name) for key, name in rows}


def _waits_for(step: Any, depends_on: Sequence[uuid.UUID], steps: Mapping[uuid.UUID, Any]) -> tuple[int, str] | None:
    """The first step not yet closed, by number, that a pending step depends on (D516); None for any other state
    and for a pending step no open step holds back."""
    if step.state != "pending":
        return None
    holding = [steps[d] for d in depends_on if d in steps and steps[d].state not in _CLOSED_STEPS]
    if not holding:
        return None
    first = min(holding, key=lambda other: other.number)
    return int(first.number), str(first.name)


@repository
class SqlWorkHistory(Repository[WorkItemModel, tuple[uuid.UUID, uuid.UUID]], WorkHistory):
    """``WorkHistory`` (ADR 0036, R51): work items with their labels and roles, plans and board limits as of a past
    moment, through ``AsOfReader`` over the state and history tables, mapped with the current reads' projections
    and in their orders. Every filter reads the moment too: an item's labels and its blockers as they were then."""

    def _past_criteria(
        self, org_id: uuid.UUID, query: ItemQuery, moment: Moment
    ) -> Callable[[Any], ColumnElement[bool]]:
        reader = AsOfReader(self._require_session())

        def labeled(root: Any, label_id: uuid.UUID) -> ColumnElement[bool]:
            return reader.exists(
                WorkItemLabelModel,
                moment,
                lambda t: and_(t.c.org_id == root.org_id, t.c.item_id == root.id, t.c.label_id == label_id),
                alias="item_label",
            )

        def open_blocker(root: Any) -> ColumnElement[bool]:
            def blocker_open(dependency: Any) -> ColumnElement[bool]:
                return reader.exists(
                    WorkItemModel,
                    moment,
                    lambda b: and_(
                        b.c.org_id == dependency.c.org_id, b.c.id == dependency.c.blocker_id, is_open(b.c.state)
                    ),
                    alias="blocker",
                )

            return reader.exists(
                WorkItemDependencyModel,
                moment,
                lambda d: and_(d.c.org_id == root.org_id, d.c.blocked_id == root.id, blocker_open(d)),
                alias="dependency",
            )

        return lambda t: and_(*_item_criteria(t.c, org_id, query, labeled=labeled, open_blocker=open_blocker))

    async def items(self, org_id: uuid.UUID, query: ItemQuery, page: PageRequest, *, moment: Moment) -> Page[WorkItem]:
        """``listItems`` as of ``moment``: its filters, its order and its cursor form."""
        if not query.visible_projects and not query.visible_initiatives:
            position(page, WorkItemModel, org_id=org_id, sort_property=properties_of(ITEM_ORDERS[query.sort]))
            return Page([], None)
        session = self._require_session()
        rows, cursor = await keyset_as_of(
            session,
            WorkItemModel,
            moment,
            self._past_criteria(org_id, query, moment),
            page,
            org_id=org_id,
            keys=_as_of_keys(ITEM_ORDERS[query.sort]),
        )
        return Page(await _item_projection(session, org_id, rows, moment), cursor)

    async def many(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID], *, moment: Moment
    ) -> Mapping[uuid.UUID, WorkItem]:
        """The items of ``item_ids`` that existed at ``moment``, as they were; the others are absent."""
        if not item_ids:
            return {}
        session = self._require_session()
        wanted = sorted(set(item_ids))
        rows = await AsOfReader(session).models(
            WorkItemModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(wanted))
        )
        return {item.id: item for item in await _item_projection(session, org_id, rows, moment)}

    async def count_matching(self, org_id: uuid.UUID, query: ItemQuery, *, moment: Moment) -> int:
        """``count_matching`` as of ``moment``: every item the query matched then, across pages."""
        if not query.visible_projects and not query.visible_initiatives:
            return 0
        rows = AsOfReader(self._require_session()).union(
            WorkItemModel, moment, self._past_criteria(org_id, query, moment)
        )
        counted = await self._require_session().scalar(select(func.count()).select_from(rows.subquery("matched")))
        return int(counted or 0)

    async def children(
        self, org_id: uuid.UUID, parent_id: uuid.UUID, page: PageRequest, *, moment: Moment
    ) -> Page[WorkItem]:
        """``children`` as of ``moment``: the direct children then, by ``(created_at, id)``, with the same cursors."""
        session = self._require_session()
        rows, cursor = await keyset_as_of(
            session,
            WorkItemModel,
            moment,
            lambda t: and_(t.c.org_id == org_id, t.c.parent_id == parent_id),
            page,
            org_id=org_id,
            keys=[AsOfKey("created_at")],
        )
        return Page(await _item_projection(session, org_id, rows, moment), cursor)

    async def dependencies(
        self, org_id: uuid.UUID, item_id: uuid.UUID, *, moment: Moment
    ) -> tuple[Sequence[DependencyRow], Sequence[DependencyRow]]:
        """The item's blockers and the items it blocks as of ``moment`` (the edges and both items' human ids and the
        blocker's state then), each oldest edge first, as ``blockers`` and ``blocking`` order them."""
        reader = AsOfReader(self._require_session())
        edges = reader.union(
            WorkItemDependencyModel,
            moment,
            lambda t: and_(t.c.org_id == org_id, or_(t.c.blocked_id == item_id, t.c.blocker_id == item_id)),
        ).subquery("edges_then")
        items = reader.union(WorkItemModel, moment, lambda t: t.c.org_id == org_id)
        blocker, blocked = items.subquery("blocker_then"), items.subquery("blocked_then")
        rows = await self._require_session().execute(
            select(
                edges.c.blocker_id,
                edges.c.blocked_id,
                blocker.c.human_id.label("blocker_human_id"),
                blocked.c.human_id.label("blocked_human_id"),
                blocker.c.state.label("blocker_state"),
                edges.c.created_at,
            )
            .join(blocker, and_(blocker.c.org_id == edges.c.org_id, blocker.c.id == edges.c.blocker_id))
            .join(blocked, and_(blocked.c.org_id == edges.c.org_id, blocked.c.id == edges.c.blocked_id))
            .order_by(edges.c.created_at, edges.c.blocker_id, edges.c.blocked_id)
        )
        found = [
            DependencyRow(
                row.blocker_id,
                row.blocked_id,
                row.blocker_human_id,
                row.blocked_human_id,
                ItemState(row.blocker_state),
                row.created_at,
            )
            for row in rows
        ]
        return [row for row in found if row.blocked_id == item_id], [row for row in found if row.blocker_id == item_id]

    async def board_rows(
        self, org_id: uuid.UUID, query: ItemQuery, *, limit: int, moment: Moment
    ) -> Sequence[BoardRow]:
        """``board_rows`` as of ``moment``: the rows a board groups, by ``(board_rank, id)``."""
        if not query.visible_projects and not query.visible_initiatives:
            return []
        rows = await AsOfReader(self._require_session()).models(
            WorkItemModel,
            moment,
            self._past_criteria(org_id, query, moment),
            order_by=lambda c: [c.board_rank, c.id],
            limit=limit,
        )
        return [_board_row(row) for row in rows]

    async def plan(self, org_id: uuid.UUID, plan_id: uuid.UUID, *, moment: Moment) -> Plan | None:
        return await self._plan(org_id, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == plan_id))

    async def plans(self, org_id: uuid.UUID, query: PlanQuery, page: PageRequest, *, moment: Moment) -> Page[Plan]:
        """``listPlans`` as of ``moment``: the plans that matched then, each with its revision and anchors of then, by
        ``updated_at`` descending then id, with the same cursors."""
        if not query.visible_projects and not query.visible_initiatives:
            return Page([], None)
        session = self._require_session()
        rows, cursor = await keyset_as_of(
            session,
            PlanModel,
            moment,
            lambda t: and_(*_plan_criteria(t.c, org_id, query)),
            page,
            org_id=org_id,
            keys=[AsOfKey("updated_at", descending=True)],
        )
        return Page(await _plan_projection(session, org_id, rows, moment), cursor)

    async def plan_by_human_id(self, org_id: uuid.UUID, human_id: str, *, moment: Moment) -> Plan | None:
        return await self._plan(org_id, moment, lambda t: and_(t.c.org_id == org_id, t.c.human_id == human_id))

    async def plan_human_ids(
        self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID], *, moment: Moment
    ) -> Mapping[uuid.UUID, str]:
        """The P- ids of these plans that existed at ``moment``, in one statement over ``plans`` and its history."""
        if not plan_ids:
            return {}
        wanted = sorted(set(plan_ids))
        found = (
            AsOfReader(self._require_session())
            .union(PlanModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(wanted)))
            .subquery("plans_then")
        )
        rows = await self._require_session().execute(select(found.c.id, found.c.human_id))
        return {row.id: row.human_id for row in rows}

    async def _plan(
        self, org_id: uuid.UUID, moment: Moment, where: Callable[[Any], ColumnElement[bool]]
    ) -> Plan | None:
        """The plan ``where`` names as it stood at ``moment`` with the revision and anchors of then; None when it did
        not exist then."""
        session = self._require_session()
        row = await AsOfReader(session).one(PlanModel, moment, where)
        found = await _plan_projection(session, org_id, [row] if row is not None else [], moment)
        return found[0] if found else None

    async def board_limits(
        self, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID, *, moment: Moment
    ) -> Sequence[WipLimit]:
        return await limits_as_of(self._require_session(), org_id, scope_kind, scope_id, moment)

    async def milestone_counts(
        self,
        org_id: uuid.UUID,
        milestone_ids: Collection[uuid.UUID],
        *,
        today: dt.date,
        visible_projects: Collection[uuid.UUID],
        moment: Moment,
    ) -> Mapping[uuid.UUID, MilestoneCounts]:
        """``milestone_counts`` over the items as they were at ``moment`` (``today`` decides what is overdue)."""
        if not milestone_ids or not visible_projects:
            return {}
        wanted, visible = sorted(set(milestone_ids)), sorted(set(visible_projects))
        rows = (
            AsOfReader(self._require_session())
            .union(
                WorkItemModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.milestone_id.in_(wanted), t.c.project_id.in_(visible)),
            )
            .subquery("as_of")
        )
        overdue = func.count().filter(and_(is_open(rows.c.state), rows.c.due_date < today))
        counted = await self._require_session().execute(
            select(rows.c.milestone_id, rows.c.state, func.count(), overdue).group_by(rows.c.milestone_id, rows.c.state)
        )
        return _milestone_counts(counted)


# -- the changes of an agent's work for its briefing ---------------------------------------------------------------
_journal = table(
    "journal_entries",
    column("org_id", Uuid()),
    column("id", Uuid()),
    column("type", Text()),
    column("subject_type", Text()),
    column("subject_id", Text()),
    column("recorded_at", UtcDateTime()),
    column("member_id", Uuid()),
    column("payload", JSONB()),
    schema="baton",
)
"""Read-only: the journal's entries of items and steps, by name (layout.md): never through the journal's models."""
_ITEM_CHANGES = ("item.transitioned", "item.assigned", "item.delegated")
_STEP_CHANGES = ("step.transitioned", "step.assigned")
_TRANSITIONS = ("item.transitioned", "step.transitioned")
_noticed_steps = named_table("run_steps", STEP_COLUMNS)
_noticed_runs = named_table("progress_runs", RUN_COLUMNS)
_noticed_step_roles = named_table("run_step_roles", STEP_ROLE_COLUMNS)


def _responsible_after(payload: Mapping[str, Any]) -> Holder | None:
    """Who holds the item or step after an ``item.assigned``, ``item.delegated`` or ``step.assigned`` entry: an agent
    with its person (a lane's too), a team, a person, or nobody."""
    member = uuid.UUID(payload["to_member"]) if payload.get("to_member") else None
    if payload.get("to_agent"):
        return Holder.agent(uuid.UUID(payload["to_agent"]), person=member)
    if payload.get("to_team"):
        return Holder.team(uuid.UUID(payload["to_team"]))
    return Holder.person(member) if member is not None else None


def _in_window(org_id: uuid.UUID, subject_type: str, subject_id: Any, since: dt.datetime, until: dt.datetime) -> Any:
    """The journal entries of one item or step recorded after ``since`` and up to ``until``."""
    return and_(
        _journal.c.org_id == org_id,
        _journal.c.subject_type == subject_type,
        _journal.c.subject_id == cast(subject_id, Text),
        _journal.c.recorded_at > since,
        _journal.c.recorded_at <= until,
    )


def _item_changes(
    org_id: uuid.UUID, agent_id: uuid.UUID, projects: list[uuid.UUID], since: dt.datetime, until: dt.datetime
) -> Any:
    """The changes of the projects' items the agent holds a role on: a consulted agent's the item's start, an informed
    one's every change of state or responsible."""
    held = (
        select(
            WorkItemRoleModel.item_id,
            func.bool_or(WorkItemRoleModel.role == CONSULTED).label("consulted"),
            func.bool_or(WorkItemRoleModel.role == INFORMED).label("informed"),
        )
        .where(WorkItemRoleModel.org_id == org_id, WorkItemRoleModel.holder_id == agent_id)
        .group_by(WorkItemRoleModel.item_id)
        .cte("held_items")
    )
    started = and_(_journal.c.type == "item.transitioned", _journal.c.payload["event"].astext == "start")
    consulted = and_(held.c.consulted, started)
    return (
        select(
            case((consulted, literal(CONSULTED)), else_=literal(INFORMED)).label("kind"),
            WorkItemModel.human_id.label("human_id"),
            cast(null(), Uuid()).label("step_id"),
            _journal.c.type,
            _journal.c.payload,
            _journal.c.member_id,
            _journal.c.recorded_at,
            _journal.c.id,
        )
        .select_from(held)
        .join(WorkItemModel, and_(WorkItemModel.org_id == org_id, WorkItemModel.id == held.c.item_id))
        .join(_journal, _in_window(org_id, "item", held.c.item_id, since, until))
        .where(
            WorkItemModel.project_id.in_(projects),
            or_(consulted, and_(held.c.informed, _journal.c.type.in_(_ITEM_CHANGES))),
        )
    )


def _step_changes(
    org_id: uuid.UUID, agent_id: uuid.UUID, projects: list[uuid.UUID], since: dt.datetime, until: dt.datetime
) -> Any:
    """The changes of the steps of the projects' runs the agent holds a role on (``run_step_roles_holder_ix``): a
    consulted agent's the step's start, its one move from pending to running, an informed one's every change of state
    or responsible."""
    roles = _noticed_step_roles.c
    held = (
        select(
            roles.step_id,
            func.bool_or(roles.role == CONSULTED).label("consulted"),
            func.bool_or(roles.role == INFORMED).label("informed"),
        )
        .where(roles.org_id == org_id, roles.holder_id == agent_id)
        .group_by(roles.step_id)
        .cte("held_steps")
    )
    started = and_(
        _journal.c.type == "step.transitioned",
        _journal.c.payload["from"].astext == "pending",
        _journal.c.payload["to"].astext == "running",
    )
    consulted = and_(held.c.consulted, started)
    steps, runs = _noticed_steps.c, _noticed_runs.c
    return (
        select(
            case((consulted, literal(CONSULTED)), else_=literal(INFORMED)).label("kind"),
            cast(null(), Text()).label("human_id"),
            held.c.step_id,
            _journal.c.type,
            _journal.c.payload,
            _journal.c.member_id,
            _journal.c.recorded_at,
            _journal.c.id,
        )
        .select_from(held)
        .join(_noticed_steps, and_(steps.org_id == org_id, steps.id == held.c.step_id))
        .join(_noticed_runs, and_(runs.org_id == org_id, runs.id == steps.run_id))
        .join(_journal, _in_window(org_id, "step", held.c.step_id, since, until))
        .where(
            runs.project_id.in_(projects),
            or_(consulted, and_(held.c.informed, _journal.c.type.in_(_STEP_CHANGES))),
        )
    )


@repository
class SqlRoleNotices(Repository[WorkItemRoleModel, tuple[uuid.UUID, uuid.UUID, str, uuid.UUID]], RoleNotices):
    """``RoleNotices``: one read of the agent's item roles (``work_item_roles_holder_ix``) and step roles
    (``run_step_roles_holder_ix``) joined to their items and steps and to those's journal entries in the window
    (``journal_entries_subject_ix``, one probe per item or step and partition), in one order and one count."""

    async def agent_notices(
        self,
        org_id: uuid.UUID,
        agent_id: uuid.UUID,
        project_ids: Collection[uuid.UUID],
        since: dt.datetime,
        until: dt.datetime,
        limit: int,
    ) -> tuple[list[RoleNotice], int]:
        if not project_ids:
            return [], 0
        projects = sorted(set(project_ids))
        changes = union_all(
            _item_changes(org_id, agent_id, projects, since, until),
            _step_changes(org_id, agent_id, projects, since, until),
        ).subquery("changes")
        rows = await self._require_session().execute(
            select(changes, func.count().over().label("total"))
            .order_by(changes.c.recorded_at.desc(), changes.c.id.desc())
            .limit(limit)
        )
        found = list(rows)
        notices = [
            RoleNotice(
                kind=row.kind,
                ref=row.human_id if row.step_id is None else encode("stp", row.step_id),
                state=row.payload.get("to") if row.type in _TRANSITIONS else None,
                responsible=None if row.type in _TRANSITIONS else _responsible_after(row.payload),
                actor_member_id=row.member_id,
                at=row.recorded_at,
            )
            for row in found
        ]
        return notices, int(found[0].total) if found else 0
