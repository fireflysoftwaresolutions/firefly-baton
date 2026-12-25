"""The work board (ADR 0045 decisions 1 to 3; R57): one read per board, one operation per move, WIP limits that warn.

A board has exactly one scope (a project, an initiative, a plan, a team, or "mine"), a grouping into lanes and the
R57.4 filters. Its columns are the item states; its cards are the items the reader may see, in the shared rank. A
move is the item's transition, its new responsible and its position, applied all together or not at all: the event
runs as ``transitionItem`` would, the responsible as ``assignItem`` would (a move into the mover's own lane that
the rule does not allow opens a take request instead), and a position-only move changes the rank alone
(``item.reranked``, no version change).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from pyfly.container import component, service

from baton_protocol.ids import InvalidTypeIdError, decode, encode
from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import AsOf
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.assignment import UNCHANGED, Channel, Unchanged, Via, channel_of, may_work_on
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    NotFound,
    PersonRequired,
    StaleVersion,
    ValidationFailed,
)
from baton_server.shared.kernel.events import DomainEvent
from baton_server.shared.kernel.pagination import Cursor, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope
from baton_server.work.application.assignments import AssigneeSpec, ItemAssignments, RoleChange
from baton_server.work.application.load import run_items, seen_by, seen_of
from baton_server.work.application.plans import PlanService
from baton_server.work.application.ports import (
    AssignmentRole,
    BoardLimitRepository,
    BoardLocks,
    BoardRow,
    BoardScopeKind,
    Directory,
    HeldBy,
    HeldUnits,
    Inbox,
    ItemQuery,
    ItemSort,
    ListedStep,
    PlanRepository,
    TakeRequesters,
    UnitKind,
    UnitPlace,
    UnitQuery,
    UnitRow,
    WipLimit,
    WorkItemRepository,
    WorkLoad,
)
from baton_server.work.application.services import TakeOutcome, TransitionInput, WorkService, item_unit, seen_plans
from baton_server.work.application.views import AssignedStep, AssignmentPage, ItemView
from baton_server.work.domain.board import (
    COLUMNS,
    UNKNOWN_PLAN,
    Lane,
    LaneBy,
    Placed,
    WipCheck,
    group,
    neighbors,
    rank_between,
    wip_after_move,
    wip_warning,
)
from baton_server.work.domain.items import Actor, Bucket, ItemEvent, ItemState, ItemType, Priority, WorkItem
from baton_server.work.domain.plans import Plan
from baton_server.work.domain.values import parse_enum

BOARD_ROWS: Final = 5_000
DONE_DAYS: Final = 14
PER_CELL: Final = 50
PER_CELL_LIMIT: Final = 100


class BoardKind:
    PROJECT = "project"
    INITIATIVE = "initiative"
    PLAN = "plan"
    TEAM = "team"
    MINE = "mine"


@dataclass(frozen=True, slots=True)
class BoardFilters:
    """``getBoard``'s scope (exactly one), grouping and filters, as the address names them (R57.4)."""

    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None
    plan_board: str | None = None
    team_id: uuid.UUID | None = None
    mine: bool = False
    by: str = LaneBy.NONE.value
    plan: str | None = None
    milestone_id: uuid.UUID | None = None
    type: str | None = None
    labels: tuple[str, ...] = ()
    priority: str | None = None
    bucket: str | None = None
    responsible: str | None = None
    """``me``, ``unassigned``, or a ``mbr_``, ``agt_`` or ``team_`` id already decoded as ``(kind, uuid)``."""
    responsible_id: tuple[str, uuid.UUID] | None = None
    accountable: uuid.UUID | None = None
    accountable_me: bool = False
    overdue: bool | None = None
    due_within_days: int | None = None
    blocked: bool | None = None
    q: str | None = None
    hidden: tuple[str, ...] = ()
    show_canceled: bool = False
    done_days: int = DONE_DAYS
    per_cell: int = PER_CELL


@dataclass(frozen=True, slots=True)
class BoardScope:
    kind: str
    id: uuid.UUID
    label: str
    read_only_reason: str | None = None
    limits_scope: tuple[BoardScopeKind, uuid.UUID] | None = None
    wire_id: str | None = None
    """A plan board's ``P-`` id."""


@dataclass(frozen=True, slots=True)
class CellView:
    state: ItemState
    count: int
    cards: list[ItemView]
    next_cursor: str | None
    lane_limit: int | None = None


@dataclass(frozen=True, slots=True)
class LaneView:
    key: str
    kind: str
    label: str
    holder: tuple[str, uuid.UUID] | None
    cells: list[CellView]
    load: tuple[int, int] | None = None
    wire_key: str = ""
    """The lane's key as the address names it: ``all``, ``unassigned``, a ``mbr_``, ``agt_``, ``team_``, ``P-`` or
    ``mst_`` id, or a priority."""


@dataclass(frozen=True, slots=True)
class ColumnView:
    state: ItemState
    count: int
    limit: int | None
    lane_limit: int | None = None


@dataclass(frozen=True, slots=True)
class BoardView:
    scope: BoardScope
    by: LaneBy
    columns: list[ColumnView]
    lanes: list[LaneView]
    generated_at: dt.datetime
    moves: dict[uuid.UUID, list[ItemEvent]] = field(default_factory=dict[uuid.UUID, list[ItemEvent]])
    limits_version: int | None = None
    """The board's ``BoardLimits.version``; None without limits, or for an initiative's board and "mine"."""
    visible_projects: frozenset[uuid.UUID] = frozenset()
    """The projects the reader may see: a card's marks count only results there."""

    @property
    def read_only(self) -> bool:
        return self.scope.read_only_reason is not None


@dataclass(frozen=True, slots=True)
class BoardMove:
    """``moveItem``: an event (with its reason), a new responsible, a position, the board it is made on."""

    event: str | None = None
    reason: str | None = None
    responsible: AssigneeSpec | Unchanged | None = UNCHANGED
    assignment_reason: str | None = None
    after: str | None = None
    before: str | None = None
    board_kind: str | None = None
    board_id: str | None = None
    session_id: uuid.UUID | None = None
    base_version: int | None = None


@dataclass(frozen=True, slots=True)
class MoveOutcome:
    view: ItemView
    take: TakeOutcome | None = None
    warnings: tuple[tuple[str, str], ...] = ()


@component
@dataclass(slots=True)
class BoardDeps:
    items: WorkItemRepository
    work: WorkService
    plans: PlanService
    assignments: ItemAssignments
    portfolio: PortfolioApi
    directory: Directory
    clock: DatabaseClock
    locks: BoardLocks
    """The board row's lock a limits write takes before it checks the version it replaces (two writes at once
    never both pass the check)."""
    limits: BoardLimitRepository | None = None
    load: WorkLoad | None = None
    requesters: TakeRequesters | None = None
    """Who asks to take the shown cards (``BoardCard.take_requested_by``), read once per page."""


@service
class BoardService:
    def __init__(self, deps: BoardDeps) -> None:
        self._d = deps

    # -- the board's scope and query -----------------------------------------------------------------------------

    async def _scope(self, principal: Principal, filters: BoardFilters) -> BoardScope:
        given = [
            filters.project_id is not None,
            filters.initiative_id is not None,
            filters.plan_board is not None,
            filters.team_id is not None,
            filters.mine,
        ]
        if sum(given) != 1:
            raise ValidationFailed(
                "A board has exactly one scope: project, initiative, plan_board, team or mine.",
                errors=[("/query/project", "exactly one scope")],
            )
        org_id = principal.org_id
        if filters.project_id is not None:
            info = await self._d.portfolio.require_project(principal, filters.project_id, ProjectRole.VIEWER)
            reason = "archived_project" if info.archived else ("viewer" if info.role is ProjectRole.VIEWER else None)
            limits = (BoardScopeKind.PROJECT, filters.project_id)
            return BoardScope(BoardKind.PROJECT, filters.project_id, info.name, reason, limits)
        if filters.initiative_id is not None:
            access = await self._d.portfolio.require_initiative(principal, filters.initiative_id, write=False)
            slugs = await self._d.portfolio.initiative_slugs(org_id, [filters.initiative_id])
            reason = None if access.member else "viewer"
            return BoardScope(BoardKind.INITIATIVE, filters.initiative_id, slugs.get(filters.initiative_id, ""), reason)
        if filters.plan_board is not None:
            plan = await self._d.plans.resolve_plan(org_id, filters.plan_board)
            role = await self._d.plans.role_on(principal, plan, needed=ProjectRole.VIEWER, scope=Scope.READ)
            reason = "viewer" if role is ProjectRole.VIEWER else None
            return BoardScope(
                BoardKind.PLAN, plan.id, plan.title, reason, (BoardScopeKind.PLAN, plan.id), plan.human_id
            )
        if filters.team_id is not None:
            names = await self._d.directory.team_names(org_id, [filters.team_id])
            if filters.team_id not in names:
                raise ValidationFailed("No such team.", errors=[("/query/team", "unknown team")])
            return BoardScope(
                BoardKind.TEAM, filters.team_id, names[filters.team_id], None, (BoardScopeKind.TEAM, filters.team_id)
            )
        if principal.member_id is None:
            raise ValidationFailed("My work is a member's.", errors=[("/query/mine", "no member")])
        return BoardScope(BoardKind.MINE, principal.member_id, "My work")

    async def _queries(
        self, principal: Principal, filters: BoardFilters, scope: BoardScope, moment: AsOf | None = None
    ) -> list[ItemQuery]:
        """The queries whose rows make the board: one, or a team's three (its projects, its own work, its members');
        a board as of a moment counts its windows (overdue, due within, done since) from that moment."""
        roles = await self._d.portfolio.roles(principal)
        initiatives = await self._d.portfolio.initiatives(principal)
        org_id = principal.org_id
        now = moment.committed_at if moment is not None else await self._d.clock.now()
        plan_id = None
        if filters.plan is not None:
            plan = await self._d.plans.resolve_plan(org_id, filters.plan)
            await self._d.plans.role_on(principal, plan, needed=ProjectRole.VIEWER, scope=Scope.READ)
            plan_id = plan.id
        responsible_member = responsible_agent = responsible_team = None
        unassigned: bool | None = None
        if filters.responsible == "me":
            responsible_member = principal.member_id
        elif filters.responsible == "unassigned":
            unassigned = True
        elif filters.responsible_id is not None:
            kind, holder = filters.responsible_id
            responsible_member = holder if kind == "mbr" else None
            responsible_agent = holder if kind == "agt" else None
            responsible_team = holder if kind == "team" else None
        accountable = principal.member_id if filters.accountable_me else filters.accountable
        label_ids: list[uuid.UUID | None] = [None]
        if filters.labels:
            found = await self._d.work.label_ids(org_id, filters.labels)
            label_ids = list(found) or [uuid.UUID(int=0)]
        shown = [
            s
            for s in COLUMNS
            if s.value not in filters.hidden and (s is not ItemState.CANCELED or filters.show_canceled)
        ]
        base = ItemQuery(
            visible_projects=frozenset(roles),
            visible_initiatives=frozenset(initiatives),
            plan_id=plan_id if scope.kind != BoardKind.PLAN else scope.id,
            milestone_id=filters.milestone_id,
            type=ItemType.of(filters.type, "/query/type") if filters.type else None,
            priority=parse_enum(Priority, filters.priority, "/query/priority") if filters.priority else None,
            bucket=parse_enum(Bucket, filters.bucket, "/query/bucket") if filters.bucket else None,
            assignee_member_id=responsible_member,
            assignee_agent_id=responsible_agent,
            assignee_team_id=responsible_team,
            unassigned=unassigned,
            accountable_member_id=accountable,
            overdue_before=now.date() if filters.overdue else None,
            due_before=now.date() + dt.timedelta(days=filters.due_within_days + 1)
            if filters.due_within_days is not None
            else None,
            blocked=filters.blocked,
            text=filters.q,
            states=frozenset(shown),
            done_since=now - dt.timedelta(days=filters.done_days),
            sort=ItemSort.RANK,
        )
        scoped: list[ItemQuery] = []
        if scope.kind == BoardKind.PROJECT:
            scoped = [_replace(base, project_id=scope.id)]
        elif scope.kind == BoardKind.INITIATIVE:
            scoped = [_replace(base, initiative_id=scope.id)]
        elif scope.kind == BoardKind.PLAN:
            scoped = [base]
        elif scope.kind == BoardKind.MINE:
            scoped = [_replace(base, assignee_member_id=scope.id)]
        else:
            owned = [p.id for p in await self._d.portfolio.team_projects(org_id, scope.id)]
            scoped = [_replace(base, project_id=project) for project in owned if project in roles]
            scoped.append(_replace(base, assignee_team_id=scope.id))
            for member in await self._d.directory.team_members(org_id, scope.id):
                scoped.append(_replace(base, assignee_member_id=member))
        return [_replace(query, label_id=label) for query in scoped for label in label_ids]

    async def _rows(
        self, principal: Principal, queries: Sequence[ItemQuery], moment: AsOf | None = None
    ) -> list[BoardRow]:
        found: dict[uuid.UUID, BoardRow] = {}
        for query in queries:
            rows = (
                await self._d.items.board_rows(principal.org_id, query, limit=BOARD_ROWS)
                if moment is None
                else await self._d.work.history().board_rows(principal.org_id, query, limit=BOARD_ROWS, moment=moment)
            )
            for row in rows:
                found.setdefault(row.id, row)
        return sorted(found.values(), key=lambda row: (row.rank, row.id))

    async def _limits(
        self, principal: Principal, scope: BoardScope, moment: AsOf | None = None
    ) -> dict[ItemState, WipLimit]:
        if scope.limits_scope is None or self._d.limits is None:
            return {}
        kind, scope_id = scope.limits_scope
        found = (
            await self._d.limits.limits(principal.org_id, kind, scope_id)
            if moment is None
            else await self._d.work.history().board_limits(principal.org_id, kind, scope_id, moment=moment)
        )
        return {limit.state: limit for limit in found}

    async def _past(self, principal: Principal, filters: BoardFilters, moment: AsOf | None) -> BoardScope:
        """The board's scope, read-only (``as_of``) for a past moment: who may read it is decided at the present."""
        scope = await self._scope(principal, filters)
        return dataclasses.replace(scope, read_only_reason="as_of") if moment is not None else scope

    # -- getBoard and listBoardCards -----------------------------------------------------------------------------

    async def board(self, principal: Principal, filters: BoardFilters, *, moment: AsOf | None = None) -> BoardView:
        """``getBoard``, now or as of ``moment``: a past board shows the cards, their columns, ranks and roles and the
        limits as they were then, read-only, with the lanes' load as it is now."""
        if not 1 <= filters.per_cell <= PER_CELL_LIMIT or not 1 <= filters.done_days <= 90:
            raise ValidationFailed("per_cell is 1 to 100 and done_days 1 to 90.", errors=[("/query/per_cell", "range")])
        by = parse_enum(LaneBy, filters.by, "/query/by")
        scope = await self._past(principal, filters, moment)
        rows = await self._rows(principal, await self._queries(principal, filters, scope, moment), moment)
        limits = await self._limits(principal, scope, moment)
        columns = [
            s
            for s in COLUMNS
            if s.value not in filters.hidden and (s is not ItemState.CANCELED or filters.show_canceled)
        ]
        placed = [_placed(row) for row in rows]
        plans = await self._seen_plans(principal, placed, by)
        lanes = group(placed, by, columns, seen_plans=plans.keys())
        shown_ids = {
            card.id for lane in lanes for cell in lane.cells.values() for card in cell.cards[: filters.per_cell]
        }
        visible = await self._d.portfolio.visible_projects(principal)
        views = await self._views(principal, shown_ids, visible, moment)
        lane_views = await self._lane_views(principal, lanes, by, views, filters.per_cell, limits, plans)
        counts = {state: sum(1 for card in placed if card.state is state) for state in columns}
        column_views = [
            ColumnView(
                state,
                counts[state],
                limits[state].limit if state in limits else None,
                limits[state].lane_limit if state in limits else None,
            )
            for state in columns
        ]
        moves = {} if scope.read_only_reason is not None else await self._moves(principal, views)
        version = max((limit.version for limit in limits.values()), default=None)
        at = moment.committed_at if moment is not None else await self._d.clock.now()
        return BoardView(scope, by, column_views, lane_views, at, moves, version, visible)

    async def cards(
        self,
        principal: Principal,
        filters: BoardFilters,
        *,
        lane: str,
        state: str,
        limit: int | None,
        cursor: str | None,
        moment: AsOf | None = None,
    ) -> tuple[BoardView, list[ItemView], str | None]:
        """``listBoardCards``: one cell's next cards in rank order, with the same filters (cursor: the last card),
        now or as of ``moment``."""
        by = parse_enum(LaneBy, filters.by, "/query/by")
        column = parse_enum(ItemState, state, "/query/state")
        scope = await self._past(principal, filters, moment)
        rows = await self._rows(principal, await self._queries(principal, filters, scope, moment), moment)
        placed = [card for card in (_placed(row) for row in rows) if card.state is column]
        key = lane_of(lane)
        if by is LaneBy.PLAN and key.startswith("P-"):
            plan = await self._d.plans.resolve_plan(principal.org_id, key)
            await self._d.plans.role_on(principal, plan, needed=ProjectRole.VIEWER, scope=Scope.READ)
            key = str(plan.id)
        plans = await self._seen_plans(principal, placed, by)
        lanes = group(placed, by, [column], seen_plans=plans.keys())
        [cell_lane] = [found for found in lanes if found.key == key] or [None]
        cell = cell_lane.cells[column].cards if cell_lane is not None else []
        start = 0
        if cursor:
            ids = [str(card.id) for card in cell]
            start = ids.index(cursor) + 1 if cursor in ids else len(cell)
        size = min(limit or PER_CELL, PER_CELL_LIMIT)
        page = cell[start : start + size]
        visible = await self._d.portfolio.visible_projects(principal)
        views = await self._views(principal, {card.id for card in page}, visible, moment)
        ordered = [views[card.id] for card in page if card.id in views]
        next_cursor = str(page[-1].id) if start + size < len(cell) and page else None
        moves = {} if scope.read_only_reason is not None else await self._moves(principal, views)
        at = moment.committed_at if moment is not None else await self._d.clock.now()
        board = BoardView(scope, by, [], [], at, moves, visible_projects=visible)
        return board, ordered, next_cursor

    async def _seen_plans(self, principal: Principal, placed: Sequence[Placed], by: LaneBy) -> dict[uuid.UUID, Plan]:
        """The plans of a board by plan's cards that the reader may see, by id: only these get a lane of their own.
        A plan the reader may not see, or one that no longer exists, shares the unknown lane, which names none of
        them (R1.5, D666), since an initiative's plan holds the items linked to the initiative, of any project."""
        if by is not LaneBy.PLAN:
            return {}
        org_id = principal.org_id
        ids = {card.plan_id for card in placed if card.plan_id is not None}
        found = list((await self._d.plans.plans_by_id(org_id, ids)).values()) if ids else []
        seen = await seen_plans(self._d.portfolio, principal, found)
        return {plan.id: plan for plan in found if plan.id in seen}

    async def _views(
        self, principal: Principal, ids: set[uuid.UUID], visible: frozenset[uuid.UUID], moment: AsOf | None = None
    ) -> dict[uuid.UUID, ItemView]:
        if not ids:
            return {}
        found = (
            await self._d.items.many(principal.org_id, ids)
            if moment is None
            else await self._d.work.history().many(principal.org_id, ids, moment=moment)
        )
        roles = dict(await self._d.portfolio.roles(principal))
        views = await self._d.work.views(principal, list(found.values()), roles, moment=moment)
        return await self._requesters({view.item.id: view for view in views}, principal, visible, moment)

    async def _requesters(
        self,
        views: dict[uuid.UUID, ItemView],
        principal: Principal,
        visible: frozenset[uuid.UUID],
        moment: AsOf | None = None,
    ) -> dict[uuid.UUID, ItemView]:
        """Each open card with the person of its oldest open take request the reader may see (D403), and whether
        the reader has one open on it (D429), in one read for the page: a request filed under a project outside
        ``visible`` names nobody, the card's own visibility notwithstanding, unless the item has no project, where
        the request follows the item's visibility."""
        units = {item_unit(view.item): item_id for item_id, view in views.items() if view.item.state.open}
        if self._d.requesters is None or not units:
            return views
        found = await self._d.requesters.open_take_requests(principal.org_id, units, moment=moment)
        named = dict(views)
        for unit, item_id in units.items():
            takes = found.get(unit, ())
            item = views[item_id].item
            # A request is shown as far as the project it was filed under is visible; on an item with no project
            # (an initiative's own work) it follows the item, which the reader sees on this card.
            shown = next((take for take in takes if item.project_id is None or take.project_id in visible), None)
            own = principal.member_id is not None and any(t.requester_member_id == principal.member_id for t in takes)
            if shown is not None or own:
                named[item_id] = dataclasses.replace(
                    views[item_id],
                    take_requested_by=shown.requester_member_id if shown is not None else None,
                    take_requested=own,
                )
        return named

    async def _lane_views(
        self,
        principal: Principal,
        lanes: Sequence[Lane],
        by: LaneBy,
        views: dict[uuid.UUID, ItemView],
        per_cell: int,
        limits: dict[ItemState, WipLimit],
        plans: Mapping[uuid.UUID, Plan],
    ) -> list[LaneView]:
        org_id = principal.org_id
        keys = [lane.key for lane in lanes]
        ids = [uuid.UUID(k) for k in keys if k not in ("all", "unassigned", UNKNOWN_PLAN) and by is not LaneBy.PRIORITY]
        labels: dict[str, str] = {}
        if by is LaneBy.PERSON:
            labels = {str(m): s.display_name for m, s in (await self._d.directory.members(org_id, ids)).items()}
        elif by is LaneBy.TEAM:
            labels = {str(t): n for t, n in (await self._d.directory.team_names(org_id, ids)).items()}
        elif by is LaneBy.AGENT:
            agents = await self._d.directory.agents(org_id, ids)
            people = await self._d.directory.members(org_id, {a.member_id for a in agents.values() if a.member_id})
            labels = {
                str(a.id): f"{people[a.member_id].display_name}'s agent"
                if a.member_id is not None and a.member_id in people
                else "Agent"
                for a in agents.values()
            }
        plan_ids: dict[str, str] = {}
        if by is LaneBy.PLAN:
            for plan in plans.values():
                labels[str(plan.id)] = f"{plan.human_id} {plan.title}"
                plan_ids[str(plan.id)] = plan.human_id
        elif by is LaneBy.MILESTONE:
            refs = await self._d.portfolio.milestone_refs(org_id, ids)
            labels = {str(m): str(ref["name"]) for m, ref in refs.items()}
        loads = await self._lane_loads(principal, by, ids)
        result: list[LaneView] = []
        for lane in lanes:
            key = lane.key
            cells = []
            for state, cell in lane.cells.items():
                shown = [views[card.id] for card in cell.cards[:per_cell] if card.id in views]
                more = str(cell.cards[per_cell - 1].id) if cell.count > per_cell else None
                lane_limit = limits[state].lane_limit if state in limits else None
                cells.append(CellView(state, cell.count, shown, more, lane_limit))
            kind = _lane_kind(key, by)
            label = _lane_label(key, by, labels)
            holder = (_holder_prefix(by), uuid.UUID(key)) if kind in ("person", "agent", "team") else None
            wire = _wire_key(key, by, plan_ids)
            result.append(LaneView(key, kind, label, holder, cells, loads.get(key), wire))
        return sorted(result, key=lambda lane: _lane_order(lane, by))

    async def _lane_loads(
        self, principal: Principal, by: LaneBy, ids: Sequence[uuid.UUID]
    ) -> dict[str, tuple[int, int]]:
        """A person's lane shows their load as "3 of 5"; an agent's the lower of its and its person's (H4)."""
        if by not in (LaneBy.PERSON, LaneBy.AGENT) or not ids or self._d.load is None:
            return {}
        org_id = principal.org_id
        seen = await seen_by(self._d.portfolio, principal)
        if by is LaneBy.PERSON:
            counts = await self._d.load.load(org_id, ids, seen=seen)
            facts = await self._d.directory.work_facts(org_id, ids)
            return {str(m): (counts[m].open if m in counts else 0, facts[m].capacity) for m in ids if m in facts}
        agents = await self._d.directory.agents(org_id, ids)
        people = {a.member_id for a in agents.values() if a.member_id is not None}
        counts = await self._d.load.load(org_id, people, seen=seen)
        facts = await self._d.directory.work_facts(org_id, people)
        found: dict[str, tuple[int, int]] = {}
        for agent in agents.values():
            if agent.member_id in facts and agent.member_id is not None:
                person = agent.member_id
                found[str(agent.id)] = (
                    counts[person].open if person in counts else 0,
                    min(agent.capacity, facts[person].capacity),
                )
        return found

    async def _moves(self, principal: Principal, views: dict[uuid.UUID, ItemView]) -> dict[uuid.UUID, list[ItemEvent]]:
        """The column moves the reader may make now, per card (R57.9): the item's events its rights allow, and for
        an agent only on the cards of its own set of work (R46.7)."""
        if not views:
            return {}
        agent = channel_of(principal) is Channel.AGENT
        actor = await self._d.assignments.actor(principal, None) if agent else None
        moves: dict[uuid.UUID, list[ItemEvent]] = {}
        for item_id, view in views.items():
            item = view.item
            if actor is not None and not may_work_on(actor, item.responsible):
                moves[item_id] = []
                continue
            lock = view.lock.holder_member_id if view.lock is not None else None
            mover = Actor(principal.member_id, view.role)
            moves[item_id] = [event for event in ItemEvent if item.may(event, mover, lock)]
        return moves

    # -- moveItem ------------------------------------------------------------------------------------------------

    async def move(self, principal: Principal, ref: str, move: BoardMove) -> MoveOutcome:
        """One move: the event, the responsible and the position apply together or not at all (EC-100)."""
        item = await self._d.work.resolve_item(principal.org_id, ref)
        if item.project_id is not None:
            await self._d.portfolio.require_project(
                principal, item.project_id, ProjectRole.CONTRIBUTOR, scope=Scope.WORK, writable=True
            )
        if move.base_version is not None and move.base_version != item.version:
            raise StaleVersion(item.version)
        actor = await self._d.assignments.actor(principal, item.project_id)
        if actor.is_agent and not may_work_on(actor, item.responsible):
            raise PersonRequired(
                "An agent moves only the cards of its own work or its person's; your person moves this one.",
                console_path=f"/items/{item.human_id}",
                command=f"baton board move {item.human_id}",
            )
        warnings: list[tuple[str, str]] = []
        take: TakeOutcome | None = None
        if move.event is not None:
            event = parse_enum(ItemEvent, move.event, "/event")
            wip = await self._wip(principal, move, item, WorkItem.target_of(event))
            if wip is not None:
                warnings.append(("over_wip_limit", wip_warning(WorkItem.target_of(event), wip)))
            await self._d.work.transition_item(
                principal,
                ref,
                TransitionInput(
                    event=event.value,
                    reason=move.reason,
                    session_id=move.session_id,
                    base_version=move.base_version,
                ),
                via="board",
                wip={"limit": wip.limit, "count": wip.count} if wip is not None else None,
            )
        if not isinstance(move.responsible, Unchanged):
            take = await self._assign_or_take(principal, ref, move)
        if move.after is not None or move.before is not None:
            await self._rerank(principal, ref, move)
        view = await self._d.work.item(principal, ref)
        visible = await self._d.portfolio.visible_projects(principal)
        view = (await self._requesters({view.item.id: view}, principal, visible))[view.item.id]
        if take is not None and take.warnings:
            warnings += [(w.code, w.text) for w in take.warnings]
        return MoveOutcome(view, take if take is not None and not take.taken else None, tuple(warnings))

    async def _assign_or_take(self, principal: Principal, ref: str, move: BoardMove) -> TakeOutcome:
        """The new responsible through the rule (``via`` board); moving one's own card into one's own lane that the
        rule refuses opens a take request instead (R57.7)."""
        spec = move.responsible if isinstance(move.responsible, AssigneeSpec) else None
        change = RoleChange(responsible=spec, reason=move.assignment_reason, via=Via.BOARD)
        own_lane = spec is not None and (
            spec.member_id == principal.member_id or (spec.agent_id is not None and spec.agent_id == principal.agent_id)
        )
        try:
            view, assignment = await self._d.work.assign_item(principal, ref, change, based_on=None)
        except (Forbidden, PersonRequired):
            if not own_lane:
                raise
            for_person = spec is not None and spec.member_id is not None and principal.agent_id is not None
            return await self._d.work.take_item(
                principal, ref, for_person=for_person, note=move.assignment_reason, based_on=None
            )
        return TakeOutcome(view, None, None, assignment.warnings)

    async def _rerank(self, principal: Principal, ref: str, move: BoardMove) -> None:
        """A new rank between the neighbors in the card's column of the board the move names (D150)."""
        item = await self._d.work.resolve_item(principal.org_id, ref)
        after = await self._d.work.resolve_item(principal.org_id, move.after) if move.after else None
        before = await self._d.work.resolve_item(principal.org_id, move.before) if move.before else None
        filters = self._board_filters(move, item)
        scope = await self._scope(principal, filters)
        rows = await self._rows(principal, await self._queries(principal, filters, scope))
        column = [_placed(row) for row in rows if row.state is item.state]
        low, high = neighbors(column, item.id, after=after.id if after else None, before=before.id if before else None)
        rank = rank_between(low, high)
        await self._d.items.set_rank(principal.org_id, item.id, rank)
        # The neighbors are follows and precedes: every item entry's after is the item's verified state (ADR 0035).
        payload = {"follows": str(after.id) if after else None, "precedes": str(before.id) if before else None}
        await self._d.work.record_item(principal, item, [DomainEvent("item.reranked", "item", item.id, payload)])

    def _board_filters(self, move: BoardMove, item: WorkItem) -> BoardFilters:
        kind, ref = move.board_kind, move.board_id
        if kind == BoardKind.PLAN and ref:
            return BoardFilters(plan_board=ref, show_canceled=True)
        if kind == BoardKind.TEAM and ref:
            return BoardFilters(team_id=uuid.UUID(ref), show_canceled=True)
        if kind == BoardKind.MINE:
            return BoardFilters(mine=True, show_canceled=True)
        if item.project_id is not None:
            return BoardFilters(project_id=item.project_id, show_canceled=True)
        if item.initiative_id is not None:
            return BoardFilters(initiative_id=item.initiative_id, show_canceled=True)
        raise ValidationFailed("The move names no board.", errors=[("/board", "required")])

    async def _wip(self, principal: Principal, move: BoardMove, item: WorkItem, target: ItemState) -> WipCheck | None:
        filters = self._board_filters(move, item)
        scope = await self._scope(principal, filters)
        limits = await self._limits(principal, scope)
        if target not in limits:
            return None
        rows = await self._rows(principal, await self._queries(principal, filters, scope))
        count = sum(1 for row in rows if row.state is target and row.id != item.id)
        return wip_after_move(limits[target].limit, count)

    async def visible(self, principal: Principal) -> frozenset[uuid.UUID]:
        """The projects the reader may see (a card's marks count only results there)."""
        return await self._d.portfolio.visible_projects(principal)

    async def moves_of(self, principal: Principal, view: ItemView) -> list[ItemEvent]:
        return (await self._moves(principal, {view.item.id: view})).get(view.item.id, [])

    async def request_bodies(self, org_id: uuid.UUID, requests: Sequence[Any]) -> list[dict[str, Any]]:
        return await self._d.work.request_bodies(org_id, requests)

    async def scope_id(self, principal: Principal, kind: BoardScopeKind, scope: str) -> uuid.UUID:
        """The board ``putBoardLimits`` names: a ``prj_`` id, a plan's ``P-`` id or a ``team_`` id."""
        if kind is BoardScopeKind.PLAN:
            return (await self._d.plans.resolve_plan(principal.org_id, scope)).id
        prefix = "prj" if kind is BoardScopeKind.PROJECT else "team"
        try:
            return decode(scope, prefix)
        except InvalidTypeIdError:
            raise ValidationFailed("No such board.", errors=[(f"/query/{kind.value}", "unknown")]) from None

    # -- putBoardLimits ------------------------------------------------------------------------------------------

    async def _board_page(self, principal: Principal, kind: BoardScopeKind, scope_id: uuid.UUID) -> str:
        """The console page where a person sets this board's limits: a project's Work, a plan's page, a team's
        page; My work for a project the caller may not see, so the link names no project it could not read."""
        if kind is BoardScopeKind.PROJECT:
            if scope_id in await self._d.portfolio.visible_projects(principal):
                project = (await self._d.portfolio.projects(principal.org_id, [scope_id])).get(scope_id)
                if project is not None:
                    return f"/projects/{project.key}/work"
            return "/my-work"
        if kind is BoardScopeKind.PLAN:
            plan = await self._d.plans.plan_by_id(principal.org_id, scope_id)
            return f"/plans/{plan.human_id}" if plan is not None else "/my-work"
        return f"/org/teams/{encode('team', scope_id)}"

    async def put_limits(
        self,
        principal: Principal,
        *,
        kind: BoardScopeKind,
        scope_id: uuid.UUID,
        limits: Sequence[WipLimit],
        based_on: int | None,
    ) -> tuple[BoardScopeKind, uuid.UUID, list[WipLimit], int]:
        """A project's maintainers, a plan's owner or a team's leads set its WIP limits; never an agent (D140). A plan
        the caller may not see answers as an unknown one before any of these rights is checked (R1.5)."""
        org_id = principal.org_id
        plan = None
        if kind is BoardScopeKind.PLAN:
            plan = await self._d.plans.plan_by_id(org_id, scope_id)
            if plan is None:
                raise NotFound("plan")
            await self._d.plans.require_visible(principal, plan)
        if channel_of(principal) is Channel.AGENT:
            raise PersonRequired(
                "Only a person sets a board's limits; your person makes this change.",
                console_path=await self._board_page(principal, kind, scope_id),
                command="baton board limits",
            )
        if self._d.limits is None:
            raise Conflict(ProblemType.UNAVAILABLE, "Board limits are not available yet.")
        if kind is BoardScopeKind.PROJECT:
            await self._d.portfolio.require_project(principal, scope_id, ProjectRole.MAINTAINER, scope=Scope.WORK)
        elif plan is not None:
            if principal.member_id != plan.owner_member_id and not principal.is_admin():
                raise Forbidden("The plan's owner sets its board's limits.")
            await self._d.plans.role_on(principal, plan, needed=ProjectRole.CONTRIBUTOR, scope=Scope.WORK)
        else:
            teams = await self._d.directory.teams_of(org_id, principal.member_id) if principal.member_id else {}
            role = teams.get(scope_id)
            if getattr(role, "value", role) != "lead" and not principal.is_admin():
                raise Forbidden("A team's leads set its board's limits.")
        states = [limit.state for limit in limits]
        if len(set(states)) != len(states) or ItemState.CANCELED in states:
            raise ValidationFailed("One limit per column, never canceled.", errors=[("/columns", "unique states")])
        await self._d.locks.lock(org_id, kind, scope_id)  # the version checked below stays the one replaced
        current = await self._d.limits.limits(org_id, kind, scope_id)
        version = max((limit.version for limit in current), default=0)
        if based_on is not None and current and based_on != version:
            raise StaleVersion(
                version,
                {
                    "scope": {
                        "kind": kind.value,
                        "id": encode({"project": "prj", "plan": "pln", "team": "team"}[kind.value], scope_id),
                    },
                    "columns": [
                        {"state": limit.state.value, "limit": limit.limit, "lane_limit": limit.lane_limit}
                        for limit in current
                    ],
                    "version": version,
                },
            )
        new_version = await self._d.limits.replace(org_id, kind, scope_id, limits)
        payload = {
            "scope_kind": kind.value,
            "scope": str(scope_id),
            "limits": [
                {"state": limit.state.value, "limit": limit.limit, "lane_limit": limit.lane_limit} for limit in limits
            ],
        }
        await self._d.work.record_board_limits(
            principal, kind, scope_id, DomainEvent("board.limits_changed", kind.value, scope_id, payload)
        )
        return kind, scope_id, list(await self._d.limits.limits(org_id, kind, scope_id)), new_version


ITEM_UNIT: Final = "item:"
STEP_UNIT: Final = "step:"
HOLDER_PREFIXES: Final = ("mbr", "agt", "team")
OPEN_STEP_STATES: Final = frozenset({"pending", "running", "blocked", "unverified"})


@dataclass(frozen=True, slots=True)
class AssignmentFilters:
    """``listAssignments``' query: whose work (None for ``me``, else a person's, an agent's or a team's id by its
    prefix), which role, and the project, plan and open filters."""

    holder: tuple[str, uuid.UUID] | None = None
    role: AssignmentRole = AssignmentRole.RESPONSIBLE
    project_id: uuid.UUID | None = None
    plan: str | None = None
    open: bool = True


def parse_holder(value: str | None, pointer: str) -> tuple[str, uuid.UUID] | None:
    """``holder``: None for ``me`` (the default), else the prefix and id of a ``mbr_``, ``agt_`` or ``team_`` id;
    422 on ``pointer`` for anything else."""
    if value is None or value == "me":
        return None
    for prefix in HOLDER_PREFIXES:
        if value.startswith(f"{prefix}_"):
            try:
                return prefix, decode(value, prefix)
            except InvalidTypeIdError:
                break
    raise ValidationFailed("holder is me, or a mbr_, agt_ or team_ id.", errors=[(pointer, "me or a holder's id")])


def parse_role(value: str | None, pointer: str) -> AssignmentRole:
    """``role``: responsible (the default), accountable, consulted or informed; 422 on ``pointer`` otherwise."""
    if value is None:
        return AssignmentRole.RESPONSIBLE
    try:
        return AssignmentRole(value)
    except ValueError:
        raise ValidationFailed(
            "role is responsible, accountable, consulted or informed.", errors=[(pointer, "a role")]
        ) from None


@component
@dataclass(slots=True)
class MyWorkDeps:
    work: WorkService
    plans: PlanService
    plan_rows: PlanRepository
    portfolio: PortfolioApi
    directory: Directory
    units: HeldUnits
    inbox: Inbox | None = None


@service
class MyWorkService:
    """My work (``listAssignments``, R26.10, R57.1, R57.14 to R57.16): the items and the steps someone holds a role on,
    among the units the reader may see (``Seen``, worked out at each read), in one order: by due date, undated units
    last, a step by its run's item's; at one date items before steps, the steps of one run by number, then the unit.
    One cursor of those five keys pages across both. The first page of the default read (role responsible, open
    work, now) counts the units every page lists and the work given to the holder's teams that nobody took."""

    def __init__(self, deps: MyWorkDeps) -> None:
        self._d = deps

    async def holder(self, principal: Principal, filters: AssignmentFilters) -> HeldBy:
        """Who ``holder`` names: ``me`` is the calling agent alone, or the calling person with their agents; a
        ``mbr_`` id a person with their agents, an ``agt_`` id that agent, a ``team_`` id that team (404 when the
        organization has no such holder)."""
        org_id, role = principal.org_id, filters.role
        if filters.holder is None:
            if principal.agent_id is not None:
                return HeldBy(role, agents=frozenset({principal.agent_id}))
            if principal.member_id is None:
                return HeldBy(role)
            return await self._person(org_id, principal.member_id, role)
        kind, holder_id = filters.holder
        if kind == "mbr":
            if holder_id not in await self._d.directory.members(org_id, [holder_id]):
                raise NotFound("member")
            return await self._person(org_id, holder_id, role)
        if kind == "agt":
            if holder_id not in await self._d.directory.agents(org_id, [holder_id]):
                raise NotFound("agent")
            return HeldBy(role, agents=frozenset({holder_id}))
        if holder_id not in await self._d.directory.team_names(org_id, [holder_id]):
            raise NotFound("team")
        return HeldBy(role, teams=frozenset({holder_id}))

    async def _person(self, org_id: uuid.UUID, member_id: uuid.UUID, role: AssignmentRole) -> HeldBy:
        agents = await self._d.directory.agents_of(org_id, member_id)
        return HeldBy(role, people=frozenset({member_id}), agents=frozenset(agents))

    async def assignments(
        self,
        principal: Principal,
        filters: AssignmentFilters,
        *,
        limit: int | None,
        cursor: str | None,
        moment: AsOf | None = None,
    ) -> AssignmentPage:
        """A page of My work, now or as of ``moment``; who may see a unit is decided at the time of the read, for a
        past read too (ADR 0036)."""
        page = PageRequest.of(limit, cursor)
        after = _after(page)
        held = await self.holder(principal, filters)
        plan_id = None
        if filters.plan is not None:
            plan = await self._d.plans.resolve_plan(principal.org_id, filters.plan)
            await self._d.plans.role_on(principal, plan, needed=ProjectRole.VIEWER, scope=Scope.READ)
            plan_id = plan.id
        roles = await self._d.portfolio.roles(principal)
        initiatives = await self._d.portfolio.initiatives(principal)
        query = UnitQuery(
            held,
            seen_of(principal, roles, initiatives),
            project_id=filters.project_id,
            plan_id=plan_id,
            open=filters.open,
        )
        org_id = principal.org_id
        rows = list(await self._d.units.page(org_id, query, after=after, limit=page.limit + 1, moment=moment))
        next_cursor = None
        if len(rows) > page.limit:
            rows = rows[: page.limit]
            next_cursor = _cursor(rows[-1]).encode()
        own = [row.id for row in rows if row.place.kind is UnitKind.ITEM]
        served = {row.item_id for row in rows if row.item_id is not None}
        items = await self._d.units.items(org_id, {*own, *served}, moment=moment)
        steps = await self._d.units.steps(
            org_id, [row.id for row in rows if row.place.kind is UnitKind.STEP], moment=moment
        )
        scope_roles = dict(roles)
        scope_roles.update(
            {iid: ProjectRole.CONTRIBUTOR if a.member else ProjectRole.VIEWER for iid, a in initiatives.items()}
        )
        views = {
            view.item.id: view
            for view in await self._d.work.views(
                principal, [items[i] for i in own if i in items], scope_roles, moment=moment
            )
        }
        at = moment.committed_at if moment is not None else None

        async def overdue(org: uuid.UUID, found: Sequence[WorkItem]) -> set[uuid.UUID]:
            return await self._d.work.overdue(org, found, at=at)

        named = await run_items(org_id, [items[i] for i in served if i in items], query.seen, overdue)
        assigned = await self._assigned(org_id, [steps[row.id] for row in rows if row.id in steps], moment)
        units: list[ItemView | AssignedStep] = []
        for row in rows:
            if row.place.kind is UnitKind.ITEM:
                if row.id in views:
                    units.append(views[row.id])
            elif row.id in assigned:
                found = assigned[row.id]
                units.append(dataclasses.replace(found, item=named.get(row.item_id) if row.item_id else None))
        counts = None
        if after is None and filters.role is AssignmentRole.RESPONSIBLE and filters.open and moment is None:
            counts = await self._d.units.counts(org_id, query, teams=await self._working_teams(org_id, held))
        type_names = await self._d.units.type_names(org_id, {view.item.type.value for view in views.values()})
        return AssignmentPage(units, next_cursor, counts, type_names)

    async def _working_teams(self, org_id: uuid.UUID, held: HeldBy) -> frozenset[uuid.UUID]:
        """The teams a person holder works in, as a lead or a member, never as a viewer (ADR 0048): work given to them
        is counted apart until taken (D472); an agent or a team holder has none."""
        if len(held.people) != 1:
            return frozenset()
        (person,) = held.people
        return frozenset(
            team for team, role in (await self._d.directory.teams_of(org_id, person)).items() if str(role) != "viewer"
        )

    async def _assigned(
        self, org_id: uuid.UUID, steps: Sequence[ListedStep], moment: AsOf | None
    ) -> dict[uuid.UUID, AssignedStep]:
        """Each step with its plan's P- id (as of ``moment`` too), its team holders' names and its open take
        requests: the page's plans in one read and its open steps' take requests in another, whatever its size."""
        plan_ids = {s.plan_id for s in steps if s.plan_id is not None}
        plans: Mapping[uuid.UUID, str] = {}
        if plan_ids:
            plans = (
                await self._d.plan_rows.human_ids(org_id, plan_ids)
                if moment is None
                else await self._d.work.history().plan_human_ids(org_id, plan_ids, moment=moment)
            )
        holders = [h for s in steps for h in (s.responsible, *s.consulted, *s.informed) if h is not None]
        teams = await self._d.directory.team_names(org_id, {h.team_id for h in holders if h.team_id is not None})
        units = {s.step_id: f"{STEP_UNIT}{encode('stp', s.step_id)}" for s in steps if s.state in OPEN_STEP_STATES}
        takes: Mapping[str, int] = {}
        if self._d.inbox is not None and units:
            takes = await self._d.inbox.open_take_counts(org_id, units.values(), moment=moment)
        return {
            step.step_id: AssignedStep(
                step,
                plans.get(step.plan_id) if step.plan_id is not None else None,
                teams,
                takes.get(units[step.step_id], 0) if step.step_id in units else 0,
            )
            for step in steps
        }


_KINDS = {kind.value: kind for kind in UnitKind}


def _after(page: PageRequest) -> UnitPlace | None:
    """Where the cursor's unit sits in My work's order; 422 for a cursor of any other list or order, the two-key
    cursors of the earlier order included."""
    if page.after is None:
        return None
    found = _position(page.after.keys)
    if found is None:
        raise ValidationFailed("The cursor is not one this API returned.", errors=[("/cursor", "invalid cursor")])
    return found


def _position(keys: Sequence[object]) -> UnitPlace | None:
    """A My work cursor's keys (the last unit's due date, kind, run, number and unit) as a place; None for others."""
    if len(keys) != len(("due_date", "kind", "run", "number", "unit")):
        return None
    due, kind, run, number, unit = keys
    if not isinstance(unit, str) or not isinstance(kind, str) or kind not in _KINDS:
        return None
    if not (due is None or isinstance(due, str)):
        return None
    try:
        day = dt.date.fromisoformat(due) if due is not None else None
        if _KINDS[kind] is UnitKind.ITEM and unit.startswith(ITEM_UNIT) and run is None and number is None:
            return UnitPlace(day, UnitKind.ITEM, None, None, unit.removeprefix(ITEM_UNIT))
        if _KINDS[kind] is UnitKind.STEP and unit.startswith(STEP_UNIT) and isinstance(run, str):
            if not isinstance(number, int) or isinstance(number, bool):
                return None
            step_id = decode(unit.removeprefix(STEP_UNIT), "stp")
            return UnitPlace(day, UnitKind.STEP, decode(run, "run"), number, str(step_id))
    except (ValueError, InvalidTypeIdError):
        return None
    return None


def _cursor(row: UnitRow) -> Cursor:
    """The cursor after ``row``: its place's five keys as the contract names them (the run and unit as wire ids)."""
    place = row.place
    due = place.due_date.isoformat() if place.due_date is not None else None
    if place.kind is UnitKind.ITEM:
        return Cursor((due, place.kind.value, None, None, f"{ITEM_UNIT}{place.key}"), None)
    run = encode("run", place.run_id) if place.run_id is not None else None
    return Cursor((due, place.kind.value, run, place.number, f"{STEP_UNIT}{encode('stp', row.id)}"), None)


def _replace(query: ItemQuery, **changes: Any) -> ItemQuery:
    return dataclasses.replace(query, **changes)


def _placed(row: BoardRow) -> Placed:
    return Placed(
        row.id,
        row.state,
        row.rank,
        member_id=row.assignee_member_id,
        agent_id=row.assignee_agent_id,
        team_id=row.assignee_team_id,
        plan_id=row.plan_id,
        milestone_id=row.milestone_id,
        priority=row.priority,
    )


def _lane_kind(key: str, by: LaneBy) -> str:
    if key == "all":
        return "all"
    if key == "unassigned":
        return "unassigned"
    return by.value


def _lane_label(key: str, by: LaneBy, labels: dict[str, str]) -> str:
    if key == "all":
        return "All"
    if key == UNKNOWN_PLAN and by is LaneBy.PLAN:
        return "Unknown plan"
    if key == "unassigned":
        # The unassigned lane has one name, from this label to the console's menu (D1040).
        return {LaneBy.PLAN: "No plan", LaneBy.MILESTONE: "No milestone"}.get(by, "Nobody yet")
    if by is LaneBy.PRIORITY:
        return key.capitalize()
    fallback = {LaneBy.PERSON: "Former member", LaneBy.PLAN: "Unknown plan"}.get(by, key)
    return labels.get(key, fallback)


def _wire_key(key: str, by: LaneBy, plan_ids: dict[str, str]) -> str:
    if key in ("all", "unassigned") or by is LaneBy.PRIORITY:
        return key
    if by is LaneBy.PLAN:
        return plan_ids.get(key, UNKNOWN_PLAN)
    prefix = {LaneBy.PERSON: "mbr", LaneBy.AGENT: "agt", LaneBy.TEAM: "team", LaneBy.MILESTONE: "mst"}[by]
    return encode(prefix, uuid.UUID(key))


def lane_of(wire: str) -> str:
    """The lane key of an address (``listBoardCards``' ``lane``): a TypeID becomes its id; the rest stays."""
    if "_" in wire and wire.split("_", 1)[0] in ("mbr", "agt", "team", "mst"):
        prefix = wire.split("_", 1)[0]
        try:
            return str(decode(wire, prefix))
        except InvalidTypeIdError:
            raise ValidationFailed(
                "lane is a lane key of the board.", errors=[("/query/lane", "unknown lane")]
            ) from None
    return wire


def _holder_prefix(by: LaneBy) -> str:
    return {LaneBy.PERSON: "mbr", LaneBy.AGENT: "agt", LaneBy.TEAM: "team"}[by]


def _lane_order(lane: LaneView, by: LaneBy) -> tuple[int, str, str]:
    """Lanes in R57.3's order: priority high to low; otherwise unassigned first, then the rest by name."""
    if by is LaneBy.PRIORITY:
        return ({"high": 0, "normal": 1, "low": 2}.get(lane.key, 3), "", lane.key)
    return (0 if lane.key == "unassigned" else 1, lane.label.casefold(), lane.key)
