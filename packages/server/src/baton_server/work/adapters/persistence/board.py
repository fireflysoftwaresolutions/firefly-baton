"""The work board's reads on PostgreSQL (ADR 0045; data-model.md, "Plans, assignment, the board, projects and
teams"): a board's counts per column, one cell's cards in the shared rank, a plan's work, people's load, and the
lock renewal cause of an item; and My work's page over items and steps together, its counts and the records of a page.

A board has one scope: a project, a plan, a team (its responsible) or a person ("mine", their responsible work).
Every read keeps only items of the projects the reader may see (``visible_projects``), so a count or a card never
reveals a hidden item (EC-110). Columns are the item states; ``done`` holds the items closed since ``done_since``
(ADR 0045: the last ``done_days``). Cards are ordered by ``board_rank`` (``COLLATE "C"``) then id, and a cell is
paged by that key, so each cell is one range of its scope's board index (``work_items_board_*_ix``). Load is counted
when read, never stored (D152): open items and open steps for which each person, or one of their agents, is
responsible, over the visible projects only.

``SqlBoard`` is the ``WorkLoad`` port (load and the lock's renewal cause) and the board's reads; ``SqlBoardLimits`` is
``BoardLimitRepository``, one row per board and column.

My work (``listAssignments``) and every load read one rule of what the reader may see (``Seen``, D525): items of the
visible projects and items with no project of the visible initiatives; steps of runs of the visible projects and of
runs in no project that the reader owns or holds an open step of now. A load and My work's counts are counted with
the very conditions the list selects with, so the context line equals the list and the reader's own row of a plan's
people (R57.16, R59.6), and a unit the reader may not see is in none of them.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import (
    ColumnElement,
    Date,
    DateTime,
    Integer,
    Select,
    Text,
    Uuid,
    and_,
    cast,
    column,
    delete,
    false,
    func,
    literal,
    literal_column,
    null,
    or_,
    select,
    table,
    tuple_,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from baton_server.shared.persistence.locks import lock_board
from baton_server.shared.persistence.positions import AsOfReader, Moment
from baton_server.work.adapters.persistence.models import BoardWipLimitModel, WorkItemModel, WorkItemRoleModel
from baton_server.work.application.ports import (
    AssignmentRole,
    BoardLimitRepository,
    BoardLocks,
    BoardScopeKind,
    HeldBy,
    LoadCount,
    OpenTake,
    Seen,
    TakeRequesters,
    UnitKind,
    UnitPlace,
    UnitQuery,
    WipLimit,
    WorkLoad,
)
from baton_server.work.domain.items import ItemState

OPEN_STATES = ("backlog", "ready", "in_progress", "blocked", "in_review")
DONE, CANCELED = "done", "canceled"
_LOCK_CAUSES = frozenset({"activity", "step", "claim", "branch", "action", "watch"})

# Read-only: execution's steps, runs, their roles and dependencies, identity's agents and the registry's item types
# (layout.md: a context reads another's tables by name only), now and, through their history, as of a moment.
STEP_COLUMNS = (
    ("org_id", Uuid()),
    ("id", Uuid()),
    ("run_id", Uuid()),
    ("number", Integer()),
    ("name", Text()),
    ("state", Text()),
    ("kind_of_work", Text()),
    ("estimate_minutes", Integer()),
    ("version", Integer()),
    ("assignee_member_id", Uuid()),
    ("assignee_agent_id", Uuid()),
    ("assignee_lane_id", Uuid()),
    ("assignee_team_id", Uuid()),
    ("accountable_member_id", Uuid()),
)
RUN_COLUMNS = (
    ("org_id", Uuid()),
    ("id", Uuid()),
    ("project_id", Uuid()),
    ("plan_id", Uuid()),
    ("item_id", Uuid()),
    ("owner_member_id", Uuid()),
    ("goal_text_id", Uuid()),
)
STEP_ROLE_COLUMNS = (
    ("org_id", Uuid()),
    ("step_id", Uuid()),
    ("role", Text()),
    ("member_id", Uuid()),
    ("team_id", Uuid()),
    ("agent_id", Uuid()),
    ("holder_id", Uuid()),
)
DEPENDENCY_COLUMNS = (("org_id", Uuid()), ("step_id", Uuid()), ("depends_on", Uuid()))
AGENT_COLUMNS = (("org_id", Uuid()), ("id", Uuid()), ("member_id", Uuid()))
TYPE_COLUMNS = (("org_id", Uuid()), ("key", Text()), ("name", Text()))


def named_table(name: str, columns: tuple[tuple[str, Any], ...]) -> Any:
    """A table of another context, read by its name and the ``(column, type)`` pairs read."""
    return table(name, *(column(key, kind) for key, kind in columns), schema="baton")


_steps = named_table("run_steps", STEP_COLUMNS)
_runs = named_table("progress_runs", RUN_COLUMNS)
_step_roles = named_table("run_step_roles", STEP_ROLE_COLUMNS)
_agents = named_table("agents", AGENT_COLUMNS)
item_types = named_table("item_types", TYPE_COLUMNS)
_OPEN_STEP_STATES = ("pending", "running", "blocked", "unverified")
OPEN_ITEM_STATES = ("ready", "in_progress", "blocked", "in_review")
"""Open work (R57.14, R59.6): an item ready, in progress, blocked or in review; the backlog is not work yet."""
UNDATED = dt.date(9999, 12, 31)
"""Where a unit without a due date sorts in My work: after every dated one."""

# Read-only: the inbox's requests, for who asks to take a card (D403), now and as of a moment.
_REQUEST_COLUMNS = (
    ("org_id", Uuid()),
    ("id", Uuid()),
    ("kind", Text()),
    ("state", Text()),
    ("subject_ref", Text()),
    ("from_member_id", Uuid()),
    ("project_id", Uuid()),
    ("created_at", DateTime(timezone=True)),
)
_requests = table("requests", *(column(name, kind) for name, kind in _REQUEST_COLUMNS), schema="baton")
_TAKE, _OPEN = literal_column("'take'"), literal_column("'open'")


class BoardScope(StrEnum):
    PROJECT = "project"
    PLAN = "plan"
    TEAM = "team"
    MINE = "mine"


@dataclass(frozen=True, slots=True)
class Board:
    """One board: its scope and the scope's id (a project, a plan, a team, or the person whose work is "mine")."""

    scope: BoardScope
    id: uuid.UUID

    def column(self) -> Any:
        return {
            BoardScope.PROJECT: WorkItemModel.project_id,
            BoardScope.PLAN: WorkItemModel.plan_id,
            BoardScope.TEAM: WorkItemModel.assignee_team_id,
            BoardScope.MINE: WorkItemModel.assignee_member_id,
        }[self.scope]


@dataclass(frozen=True, slots=True)
class Card:
    """A cell's card as the board index holds it: the item, its state and its rank (the service loads the item)."""

    item_id: uuid.UUID
    state: str
    rank: str


Load = LoadCount
"""A person's open work they or their agents are responsible for, over the projects the reader may see."""


def _card(item_id: uuid.UUID, state: str, rank: str | None) -> Card:
    if rank is None:  # work_items_board_rank_ck refuses an unranked item
        raise ValueError(f"work item {item_id} has no board rank")
    return Card(item_id, state, rank)


def _visible(visible_projects: Collection[uuid.UUID]) -> ColumnElement[bool]:
    return WorkItemModel.project_id.in_(sorted(visible_projects)) if visible_projects else literal_column("false")


def _shown(done_since: dt.datetime) -> ColumnElement[bool]:
    """The states a board shows: open ones, and done since the window's start (canceled never)."""
    return or_(
        WorkItemModel.state.in_(OPEN_STATES),
        and_(WorkItemModel.state == DONE, WorkItemModel.closed_at >= done_since),
    )


def counts_statement(
    org_id: uuid.UUID, board: Board, *, visible_projects: Collection[uuid.UUID], done_since: dt.datetime
) -> Select[str, int]:
    """Each column's count of the board, from the scope's board index (``getBoard``'s counts)."""
    return (
        select(WorkItemModel.state, func.count())
        .where(
            WorkItemModel.org_id == org_id,
            board.column() == board.id,
            _visible(visible_projects),
            _shown(done_since),
        )
        .group_by(WorkItemModel.state)
    )


def cell_statement(
    org_id: uuid.UUID,
    board: Board,
    state: str,
    *,
    visible_projects: Collection[uuid.UUID],
    done_since: dt.datetime,
    after: tuple[str, uuid.UUID] | None,
    limit: int,
    responsible: uuid.UUID | None = None,
) -> Select[uuid.UUID, str, str | None]:
    """One cell's cards after ``after`` in rank order: one range of the scope's board index."""
    criteria: list[ColumnElement[bool]] = [
        WorkItemModel.org_id == org_id,
        board.column() == board.id,
        WorkItemModel.state == state,
        _visible(visible_projects),
    ]
    if state == DONE:
        criteria.append(WorkItemModel.closed_at >= done_since)
    if responsible is not None:
        criteria.append(WorkItemModel.assignee_member_id == responsible)
    if after is not None:
        criteria.append(WorkItemModel.board_rank >= after[0])  # starts the index range at the cursor
        criteria.append(tuple_(WorkItemModel.board_rank, WorkItemModel.id) > tuple_(*after))
    return (
        select(WorkItemModel.id, WorkItemModel.state, WorkItemModel.board_rank)
        .where(*criteria)
        .order_by(WorkItemModel.board_rank, WorkItemModel.id)
        .limit(limit)
    )


def plan_units_statement(
    org_id: uuid.UUID, plan_id: uuid.UUID, *, visible_projects: Collection[uuid.UUID], limit: int
) -> Select[uuid.UUID, str, str | None]:
    """A plan's items in rank order (``work_items_board_plan_ix``)."""
    return (
        select(WorkItemModel.id, WorkItemModel.state, WorkItemModel.board_rank)
        .where(WorkItemModel.org_id == org_id, WorkItemModel.plan_id == plan_id, _visible(visible_projects))
        .order_by(WorkItemModel.board_rank, WorkItemModel.id)
        .limit(limit)
    )


def _words(values: Sequence[str]) -> list[ColumnElement[Any]]:
    return [literal_column(f"'{value}'") for value in values]  # state words, never input


def open_item(state: Any) -> ColumnElement[bool]:
    """An open item (``OPEN_ITEM_STATES``), with literals, as the partial indexes spell their predicates."""
    return state.in_(_words(OPEN_ITEM_STATES))


def open_step(state: Any) -> ColumnElement[bool]:
    """An open step: pending, running, blocked or unverified, with the literals of the step indexes' predicates."""
    return state.in_(_words(_OPEN_STEP_STATES))


def item_seen(item: Any, seen: Seen) -> ColumnElement[bool]:
    """An item the reader may see: of a visible project, or with no project, of a visible initiative."""
    sides: list[ColumnElement[bool]] = []
    if seen.projects:
        sides.append(item.project_id.in_(sorted(seen.projects)))
    if seen.initiatives:
        sides.append(and_(item.project_id.is_(None), item.initiative_id.in_(sorted(seen.initiatives))))
    return or_(*sides) if sides else false()


def run_seen(run: Any, seen: Seen) -> ColumnElement[bool]:
    """A run the reader may see: of a visible project; in no project, every one for ``every_run``, else the reader's
    own and those with an open step that names the reader as its responsible person, themselves or beside one of
    their agents or lanes (an agent keeps its person beside it, R54.1), the rule ``sees_run`` reads for one run. That
    step is read from the current steps whatever moment the read is of, so a past read follows the reader's rights
    now."""
    sides: list[ColumnElement[bool]] = []
    if seen.projects:
        sides.append(run.project_id.in_(sorted(seen.projects)))
    if seen.every_run:
        sides.append(run.project_id.is_(None))
    elif seen.member_id is not None:
        now = _steps.alias("open_now")
        responsible = (
            select(literal(1))
            .select_from(now)
            .where(
                now.c.org_id == run.org_id,
                now.c.run_id == run.id,
                open_step(now.c.state),
                now.c.assignee_member_id == seen.member_id,
            )
            .exists()
        )
        sides.append(and_(run.project_id.is_(None), or_(run.owner_member_id == seen.member_id, responsible)))
    return or_(*sides) if sides else false()


def held_item(item: Any, held: HeldBy, roles: Any) -> ColumnElement[bool]:
    """Whether the holder holds ``held.role`` on the item: its responsible (a person also through their agents,
    which keep the person beside them), its accountable, or a row of ``roles`` (``work_item_roles``)."""
    if held.role is AssignmentRole.RESPONSIBLE:
        sides: list[ColumnElement[bool]] = []
        if held.people:
            sides.append(item.assignee_member_id.in_(sorted(held.people)))
        if held.agents:
            sides.append(item.assignee_agent_id.in_(sorted(held.agents)))
        if held.teams:
            sides.append(item.assignee_team_id.in_(sorted(held.teams)))
        return or_(*sides) if sides else false()
    if held.role is AssignmentRole.ACCOUNTABLE:
        return item.accountable_member_id.in_(sorted(held.people)) if held.people else false()
    return item.id.in_(
        select(roles.c.item_id).where(
            roles.c.org_id == item.org_id, roles.c.role == held.role.value, roles.c.holder_id.in_(sorted(held.ids))
        )
    )


def held_step(step: Any, run: Any, roles: Any, held: HeldBy) -> ColumnElement[bool]:
    """Whether the holder holds ``held.role`` on the step: its responsible (a person also through their agents and
    lanes, which keep the person beside them), its accountable or else its run owner's, or a row of ``roles``."""
    if held.role is AssignmentRole.RESPONSIBLE:
        sides: list[ColumnElement[bool]] = []
        if held.people:
            sides.append(step.assignee_member_id.in_(sorted(held.people)))
        if held.agents:
            sides.append(step.assignee_agent_id.in_(sorted(held.agents)))
        if held.teams:
            sides.append(step.assignee_team_id.in_(sorted(held.teams)))
        return or_(*sides) if sides else false()
    if held.role is AssignmentRole.ACCOUNTABLE:
        owner = func.coalesce(step.accountable_member_id, run.owner_member_id)
        return owner.in_(sorted(held.people)) if held.people else false()
    return step.id.in_(
        select(roles.c.step_id).where(
            roles.c.org_id == step.org_id, roles.c.role == held.role.value, roles.c.holder_id.in_(sorted(held.ids))
        )
    )


@dataclass(frozen=True, slots=True)
class UnitTables:
    """The tables a My work read selects from: the current ones, or the rows valid at a moment (``AsOfReader``);
    ``run_items`` are the items a step's run serves, read for its due date."""

    items: Any
    item_roles: Any
    steps: Any
    runs: Any
    step_roles: Any
    run_items: Any


CURRENT = UnitTables(
    WorkItemModel.__table__,
    WorkItemRoleModel.__table__,
    _steps,
    _runs,
    _step_roles,
    WorkItemModel.__table__.alias("run_item"),
)


def _due(due_date: Any) -> ColumnElement[Any]:
    return func.coalesce(due_date, literal(UNDATED, Date()))


def _item_units(
    org_id: uuid.UUID, query: UnitQuery, tables: UnitTables, after: UnitPlace | None = None
) -> Select[*tuple[Any, ...]]:
    """My work's items in the order's columns (kind, due date, run, number, key, id, the item's id)."""
    item = tables.items.c
    due, key = _due(item.due_date), item.human_id.collate("C")
    criteria = [
        item.org_id == org_id,
        held_item(item, query.held, tables.item_roles),
        item_seen(item, query.seen),
    ]
    if query.open:
        criteria.append(open_item(item.state))
    if query.project_id is not None:
        criteria.append(item.project_id == query.project_id)
    if query.plan_id is not None:
        criteria.append(item.plan_id == query.plan_id)
    if after is not None:
        then = literal(after.due_date or UNDATED, Date())
        if after.kind is UnitKind.ITEM:  # after an item: a later date, or the same date and a later human id
            criteria.append(or_(due > then, and_(due == then, key > literal(after.key))))
        else:  # after a step: items of its date came before it
            criteria.append(due > then)
    return select(
        literal(0, Integer()).label("kind"),
        due.label("due"),
        cast(null(), Uuid()).label("run_id"),
        cast(null(), Integer()).label("number"),
        key.label("key"),
        item.id.label("id"),
        item.id.label("item_id"),
    ).where(*criteria)


def _step_units(
    org_id: uuid.UUID, query: UnitQuery, tables: UnitTables, after: UnitPlace | None = None
) -> Select[*tuple[Any, ...]]:
    """My work's steps in the order's columns: a step's due date is its run's item's, when the reader may see the
    item (the join leaves out an item they may not see, so nothing of it reaches the unit)."""
    step, run, item = tables.steps.c, tables.runs.c, tables.run_items.c
    due = _due(item.due_date)
    joined = tables.steps.join(tables.runs, and_(run.org_id == step.org_id, run.id == step.run_id)).outerjoin(
        tables.run_items, and_(item.org_id == run.org_id, item.id == run.item_id, item_seen(item, query.seen))
    )
    criteria = [
        step.org_id == org_id,
        held_step(step, run, tables.step_roles, query.held),
        run_seen(run, query.seen),
    ]
    if query.open:
        criteria.append(open_step(step.state))
    if query.project_id is not None:
        criteria.append(run.project_id == query.project_id)
    if query.plan_id is not None:
        criteria.append(run.plan_id == query.plan_id)
    if after is not None:
        then = literal(after.due_date or UNDATED, Date())
        if after.kind is UnitKind.ITEM:  # after an item: the steps of its date and of every later one
            criteria.append(due >= then)
        else:
            criteria.append(
                tuple_(due, step.run_id, step.number, step.id)
                > tuple_(
                    then,
                    literal(after.run_id, Uuid()),
                    literal(after.number, Integer()),
                    literal(uuid.UUID(after.key), Uuid()),
                )
            )
    return (
        select(
            literal(1, Integer()).label("kind"),
            due.label("due"),
            step.run_id.label("run_id"),
            step.number.label("number"),
            cast(step.id, Text()).collate("C").label("key"),
            step.id.label("id"),
            item.id.label("item_id"),
        )
        .select_from(joined)
        .where(*criteria)
    )


def _ordered(units: Select[*tuple[Any, ...]], limit: int) -> Any:
    found = units.subquery()
    order = [found.c.due, found.c.kind, found.c.run_id, found.c.number, found.c.key]
    return select(found).order_by(*order).limit(limit).subquery()


def units_page_statement(
    org_id: uuid.UUID, query: UnitQuery, *, after: UnitPlace | None, limit: int, tables: UnitTables = CURRENT
) -> Select[*tuple[Any, ...]]:
    """A page of My work: the first ``limit`` items and the first ``limit`` steps after ``after``, each read on its
    own indexes, merged in My work's order (``x-baton-sort``: due date, undated last; items before steps; a step's
    run, then its number; the unit), at most ``limit`` units."""
    items = _ordered(_item_units(org_id, query, tables, after), limit)
    steps = _ordered(_step_units(org_id, query, tables, after), limit)
    units = union_all(select(items), select(steps)).subquery("units")
    return select(units).order_by(units.c.due, units.c.kind, units.c.run_id, units.c.number, units.c.key).limit(limit)


def units_counts_statement(
    org_id: uuid.UUID, query: UnitQuery, *, teams: Collection[uuid.UUID]
) -> Select[*tuple[Any, ...]]:
    """My work's counts in one statement: the items and the steps the read lists on every page, then the open items
    and steps given to ``teams`` that the reader may see and nobody took (they stay the team's until taken)."""

    def count(units: Select[*tuple[Any, ...]]) -> Any:
        return select(func.count()).select_from(units.subquery()).scalar_subquery()

    team = UnitQuery(
        HeldBy(AssignmentRole.RESPONSIBLE, teams=frozenset(teams)),
        query.seen,
        project_id=query.project_id,
        plan_id=query.plan_id,
        open=True,
    )
    team_items = count(_item_units(org_id, team, CURRENT)) if teams else literal(0, Integer())
    team_steps = count(_step_units(org_id, team, CURRENT)) if teams else literal(0, Integer())
    return select(
        count(_item_units(org_id, query, CURRENT)).label("items"),
        count(_step_units(org_id, query, CURRENT)).label("steps"),
        team_items.label("team_items"),
        team_steps.label("team_steps"),
    )


def load_items_statement(
    org_id: uuid.UUID, people: Sequence[uuid.UUID], *, seen: Seen
) -> Select[uuid.UUID | None, int]:
    """Open items per responsible person (``work_items_assignee_ix``) that the reader may see, by My work's rule;
    an agent's items name its person."""
    return (
        select(WorkItemModel.assignee_member_id, func.count())
        .where(
            WorkItemModel.org_id == org_id,
            WorkItemModel.assignee_member_id.in_(people),
            open_item(WorkItemModel.state),
            item_seen(WorkItemModel, seen),
        )
        .group_by(WorkItemModel.assignee_member_id)
    )


def load_steps_statement(org_id: uuid.UUID, people: Sequence[uuid.UUID], *, seen: Seen) -> Select[Any, int]:
    """Open steps per person in the runs the reader may see, by My work's rule: their own (``run_steps_assignee_ix``)
    and, as a second branch, their agents' (``run_steps_agent_ix``); one ``OR`` over both columns would defeat both
    partial indexes."""
    own = select(_steps.c.assignee_member_id.label("person"), _steps.c.run_id).where(
        _steps.c.org_id == org_id, _steps.c.assignee_member_id.in_(people), open_step(_steps.c.state)
    )
    of_agents = (
        select(_agents.c.member_id.label("person"), _steps.c.run_id)
        .select_from(
            _steps.join(_agents, and_(_agents.c.org_id == _steps.c.org_id, _agents.c.id == _steps.c.assignee_agent_id))
        )
        .where(
            _steps.c.org_id == org_id,
            _steps.c.assignee_agent_id.in_(
                select(_agents.c.id).where(_agents.c.org_id == org_id, _agents.c.member_id.in_(people))
            ),
            _steps.c.assignee_member_id.is_(None),
            open_step(_steps.c.state),
        )
    )
    held = union_all(own, of_agents).subquery("held")
    return (
        select(held.c.person, func.count())
        .select_from(held.join(_runs, and_(_runs.c.org_id == org_id, _runs.c.id == held.c.run_id)))
        .where(run_seen(_runs.c, seen))
        .group_by(held.c.person)
    )


@repository
class SqlBoard(Repository[WorkItemModel, tuple[uuid.UUID, uuid.UUID]], WorkLoad, TakeRequesters):
    async def column_counts(
        self, org_id: uuid.UUID, board: Board, *, visible_projects: Collection[uuid.UUID], done_since: dt.datetime
    ) -> Mapping[str, int]:
        """Each column's count of the board; columns without an item are absent."""
        rows = await self._require_session().execute(
            counts_statement(org_id, board, visible_projects=visible_projects, done_since=done_since)
        )
        return {state: int(count) for state, count in rows}

    async def cell(
        self,
        org_id: uuid.UUID,
        board: Board,
        state: str,
        *,
        visible_projects: Collection[uuid.UUID],
        done_since: dt.datetime,
        after: tuple[str, uuid.UUID] | None,
        limit: int,
        responsible: uuid.UUID | None = None,
    ) -> Sequence[Card]:
        """The first ``limit`` cards of one column after the card ``after`` (its rank and id), in rank order; with
        ``responsible``, the lane of that person (the cards they, or their agents, are responsible for)."""
        rows = await self._require_session().execute(
            cell_statement(
                org_id,
                board,
                state,
                visible_projects=visible_projects,
                done_since=done_since,
                after=after,
                limit=limit,
                responsible=responsible,
            )
        )
        return [_card(item_id, item_state, rank) for item_id, item_state, rank in rows]

    async def plan_units(
        self, org_id: uuid.UUID, plan_id: uuid.UUID, *, visible_projects: Collection[uuid.UUID], limit: int
    ) -> Sequence[Card]:
        """A plan's items in the plan's rank order (Who does what, a distribution's units), at most ``limit``."""
        rows = await self._require_session().execute(
            plan_units_statement(org_id, plan_id, visible_projects=visible_projects, limit=limit)
        )
        return [_card(item_id, state, rank) for item_id, state, rank in rows]

    async def load(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, seen: Seen
    ) -> Mapping[uuid.UUID, LoadCount]:
        """Each person's open items and open steps (their own and their agents') that the reader may see, by My
        work's rule; people with nothing open are absent."""
        people = sorted(set(member_ids))
        if not people or seen.nothing:
            return {}
        session = self._require_session()
        items = {
            member: int(count)
            for member, count in await session.execute(load_items_statement(org_id, people, seen=seen))
        }
        steps = {
            member: int(count)
            for member, count in await session.execute(load_steps_statement(org_id, people, seen=seen))
            if member is not None
        }
        return {
            member: LoadCount(items.get(member, 0), steps.get(member, 0))
            for member in people
            if member in items or member in steps
        }

    async def record_lock_renewal(self, org_id: uuid.UUID, item_id: uuid.UUID, cause: str) -> None:
        """The cause of the item lock's latest renewal (``claim.renewed``'s ``lock_cause``, claims.md P4): written
        in the renewal's unit, which journals it; no version change."""
        if cause not in _LOCK_CAUSES:
            raise ValueError(f"{cause!r} is not a lock renewal cause")
        await self._require_session().execute(
            update(WorkItemModel)
            .where(WorkItemModel.org_id == org_id, WorkItemModel.id == item_id)
            .values(lock_renewed_by=cause)
            .execution_options(synchronize_session=False)
        )

    async def open_take_requests(
        self, org_id: uuid.UUID, units: Collection[str], *, moment: Moment | None = None
    ) -> Mapping[str, Sequence[OpenTake]]:
        """Each unit's open take requests, oldest first, with the person who asked and the request's project: one
        statement for the page, on ``requests_open_subject_ix`` (its partial predicate's literals spelled as it
        has them), as of ``moment`` with the history rows valid then."""
        wanted = sorted(set(units))
        if not wanted:
            return {}

        def about(t: Any) -> ColumnElement[bool]:
            return and_(t.c.org_id == org_id, t.c.subject_ref.in_(wanted), t.c.state == _OPEN)

        found: Any = (
            _requests
            if moment is None
            else AsOfReader(self._require_session())
            .union_of("requests", _REQUEST_COLUMNS, moment, about)
            .subquery("requests_then")
        )
        rows = await self._require_session().execute(
            select(found.c.subject_ref, found.c.from_member_id, found.c.project_id)
            .where(about(found), found.c.kind == _TAKE)
            .order_by(found.c.subject_ref, found.c.created_at, found.c.id)
        )
        takes: dict[str, list[OpenTake]] = {}
        for unit, member_id, project_id in rows:
            takes.setdefault(str(unit), []).append(OpenTake(member_id, project_id))
        return takes


_STATE_ORDER = {state.value: number for number, state in enumerate(ItemState)}
_limits_history = table(
    "board_wip_limits_history", column("org_id"), column("scope_id"), column("version"), schema="baton"
)
"""The ended versions of the boards' limit rows (written by the history trigger, read for the next version)."""
_SCOPE_COLUMN = {
    BoardScopeKind.PROJECT: BoardWipLimitModel.project_id,
    BoardScopeKind.PLAN: BoardWipLimitModel.plan_id,
    BoardScopeKind.TEAM: BoardWipLimitModel.team_id,
}


def _wip_limits(rows: Sequence[BoardWipLimitModel]) -> list[WipLimit]:
    found = [WipLimit(ItemState(row.state), row.column_limit, row.lane_limit, row.version) for row in rows]
    return sorted(found, key=lambda limit: _STATE_ORDER[limit.state.value])


async def limits_as_of(
    session: AsyncSession, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID, moment: Moment
) -> list[WipLimit]:
    """A board's limits as of ``moment`` (``board_wip_limits`` and its history), in state order, each with the
    board's version it was written at."""
    scope = _SCOPE_COLUMN[scope_kind].key
    rows = await AsOfReader(session).models(
        BoardWipLimitModel, moment, lambda t: and_(t.c.org_id == org_id, t.c[scope] == scope_id)
    )
    return _wip_limits(rows)


@repository
class SqlBoardLimits(
    Repository[BoardWipLimitModel, tuple[uuid.UUID, uuid.UUID, str]], BoardLimitRepository, BoardLocks
):
    """``board_wip_limits`` (R57.6, D140): a board's limits per column, replaced as a whole by ``putBoardLimits``;
    a board's version is its rows' highest. Also ``BoardLocks``: the board's limits lock, which ``replace`` takes
    too."""

    async def lock(self, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID) -> None:
        """The board's limits lock for the rest of the unit (``lock_board``, keyed by the organization and the
        scope's id, which no two kinds of board share): a write that takes it before it reads the limits checks and
        replaces the same version, and a second write waits for the first to commit."""
        await lock_board(self._require_session(), org_id, scope_id)

    async def limits(self, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID) -> Sequence[WipLimit]:
        rows = await self._require_session().scalars(
            select(BoardWipLimitModel).where(BoardWipLimitModel.org_id == org_id, _SCOPE_COLUMN[scope_kind] == scope_id)
        )
        return _wip_limits(list(rows))

    async def replace(
        self, org_id: uuid.UUID, scope_kind: BoardScopeKind, scope_id: uuid.UUID, limits: Sequence[WipLimit]
    ) -> int:
        """Rows not named are deleted and the named ones written at the board's next version, under the board's
        limits lock, so two replacements of one board take turns, the first ones of a board without limits too;
        answers that version. The next version follows every version the board's rows ever had (their history
        keeps the deleted ones), so clearing a board's limits never hands out a version again."""
        session = self._require_session()
        scope = _SCOPE_COLUMN[scope_kind]
        await lock_board(session, org_id, scope_id)
        stored = list(
            await session.scalars(
                select(BoardWipLimitModel).where(BoardWipLimitModel.org_id == org_id, scope == scope_id)
            )
        )
        ended = await session.scalar(
            select(func.max(_limits_history.c.version)).where(
                _limits_history.c.org_id == org_id, _limits_history.c.scope_id == scope_id
            )
        )
        version = max([row.version for row in stored] + [int(ended or 0)], default=0) + 1
        named = {limit.state.value for limit in limits}
        gone = sorted(row.state for row in stored if row.state not in named)
        if gone:
            await session.execute(
                delete(BoardWipLimitModel).where(
                    BoardWipLimitModel.org_id == org_id, scope == scope_id, BoardWipLimitModel.state.in_(gone)
                )
            )
        for limit in sorted(limits, key=lambda item: _STATE_ORDER[item.state.value]):
            values = {
                "org_id": org_id,
                scope.key: scope_id,
                "state": limit.state.value,
                "column_limit": limit.limit,
                "lane_limit": limit.lane_limit,
                "version": version,
            }
            await session.execute(
                pg_insert(BoardWipLimitModel)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=["org_id", "scope_id", "state"],
                    set_={"column_limit": limit.limit, "lane_limit": limit.lane_limit, "version": version},
                )
            )
        return version
