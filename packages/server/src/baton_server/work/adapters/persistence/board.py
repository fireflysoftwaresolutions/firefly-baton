"""The work board's reads on PostgreSQL (ADR 0045; data-model.md, "Plans, assignment, the board, projects and
teams"): a board's counts per column, one cell's cards in the shared rank, a plan's work, people's load, and the
lock renewal cause of an item.

A board has one scope: a project, a plan, a team (its responsible) or a person ("mine", their responsible work).
Every read keeps only items of the projects the reader may see (``visible_projects``), so a count or a card never
reveals a hidden item (EC-110). Columns are the item states; ``done`` holds the items closed since ``done_since``
(ADR 0045: the last ``done_days``). Cards are ordered by ``board_rank`` (``COLLATE "C"``) then id, and a cell is
paged by that key, so each cell is one range of its scope's board index (``work_items_board_*_ix``). Load is counted
when read, never stored (D152): open items and open steps for which each person, or one of their agents, is
responsible, over the visible projects only.

``SqlBoard`` is the ``WorkLoad`` port (load and the lock's renewal cause) and the board's reads; ``SqlBoardLimits`` is
``BoardLimitRepository``, one row per board and column.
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
    Select,
    and_,
    column,
    delete,
    func,
    literal_column,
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
from baton_server.work.adapters.persistence.models import BoardWipLimitModel, WorkItemModel
from baton_server.work.application.ports import (
    BoardLimitRepository,
    BoardLocks,
    BoardScopeKind,
    LoadCount,
    WipLimit,
    WorkLoad,
)
from baton_server.work.domain.items import ItemState

OPEN_STATES = ("backlog", "ready", "in_progress", "blocked", "in_review")
DONE, CANCELED = "done", "canceled"
_LOCK_CAUSES = frozenset({"activity", "step", "claim", "branch", "action", "watch"})

# Read-only: execution's steps and runs, identity's agents (layout.md: a context reads another's tables by name only).
_steps = table(
    "run_steps",
    column("org_id"),
    column("run_id"),
    column("state"),
    column("assignee_member_id"),
    column("assignee_agent_id"),
    schema="baton",
)
_runs = table("progress_runs", column("org_id"), column("id"), column("project_id"), schema="baton")
_agents = table("agents", column("org_id"), column("id"), column("member_id"), schema="baton")
_OPEN_STEP_STATES = ("pending", "running", "blocked", "unverified")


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


def load_items_statement(
    org_id: uuid.UUID, people: Sequence[uuid.UUID], *, visible_projects: Collection[uuid.UUID]
) -> Select[uuid.UUID | None, int]:
    """Open items per responsible person (``work_items_assignee_ix``); an agent's items name its person."""
    return (
        select(WorkItemModel.assignee_member_id, func.count())
        .where(
            WorkItemModel.org_id == org_id,
            WorkItemModel.assignee_member_id.in_(people),
            WorkItemModel.state.not_in((DONE, CANCELED)),
            _visible(visible_projects),
        )
        .group_by(WorkItemModel.assignee_member_id)
    )


def load_steps_statement(
    org_id: uuid.UUID, people: Sequence[uuid.UUID], *, visible_projects: Collection[uuid.UUID]
) -> Select[Any, int]:
    """Open steps per person in runs of the visible projects: their own (``run_steps_assignee_ix``) and, as a second
    branch, their agents' (``run_steps_agent_ix``); one ``OR`` over both columns would defeat both partial indexes."""
    open_step = _steps.c.state.in_(_OPEN_STEP_STATES)
    own = select(_steps.c.assignee_member_id.label("person"), _steps.c.run_id).where(
        _steps.c.org_id == org_id, _steps.c.assignee_member_id.in_(people), open_step
    )
    agents = (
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
            open_step,
        )
    )
    held = union_all(own, agents).subquery("held")
    visible = sorted(visible_projects)
    return (
        select(held.c.person, func.count())
        .select_from(held.join(_runs, and_(_runs.c.org_id == org_id, _runs.c.id == held.c.run_id)))
        .where(_runs.c.project_id.in_(visible) if visible else literal_column("false"))
        .group_by(held.c.person)
    )


@repository
class SqlBoard(Repository[WorkItemModel, tuple[uuid.UUID, uuid.UUID]], WorkLoad):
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
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, visible_projects: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, LoadCount]:
        """Each person's open items and open steps (their own and their agents') in the visible projects; people
        with nothing open are absent."""
        people = sorted(set(member_ids))
        if not people:
            return {}
        session = self._require_session()
        items = {
            member: int(count)
            for member, count in await session.execute(
                load_items_statement(org_id, people, visible_projects=visible_projects)
            )
        }
        steps = {
            member: int(count)
            for member, count in await session.execute(
                load_steps_statement(org_id, people, visible_projects=visible_projects)
            )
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
