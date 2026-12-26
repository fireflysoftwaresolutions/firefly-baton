"""The work context's published interface (layout.md rule 3), in the caller's unit of work.

The composition root subscribes ``on_item_lock_expired`` and ``on_item_lock_changed`` to coordination's
``ItemLockExpired`` and ``ItemLockChanged`` facts; portfolio and knowledge keep their search documents through
``index`` and ``unindex``; the briefing and the reports read items through the rest.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pyfly.container import service
from pyfly.context.events import app_event_listener

from baton_server.coordination.domain.events import ItemLockChanged, ItemLockExpired, ItemLockExpiring, ItemLockRenewed
from baton_server.handoffs.domain.events import HandoffAccepted
from baton_server.inbox.domain.events import TakeAccepted, TeamAssignmentTaken
from baton_server.journal.application.api import AsOf
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    PersonRequired,
    TransitionNotAllowed,
    ValidationFailed,
)
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope
from baton_server.shared.kernel.work_units import RunItem
from baton_server.work.application.board import BoardFilters, BoardService
from baton_server.work.application.bodies import WorkBodies
from baton_server.work.application.load import run_items, seen_by
from baton_server.work.application.plan_work import PlanWorkService
from baton_server.work.application.plans import ImportedPlan, PlanService
from baton_server.work.application.ports import (
    ItemCounts,
    ItemLocks,
    ItemQuery,
    ItemTitles,
    LoadCount,
    MilestoneCounts,
    PlanRepository,
    RoleNotice,
    RoleNotices,
    SearchIndex,
    WorkItemRepository,
    WorkLoad,
)
from baton_server.work.application.services import NewItem, TransitionInput, WorkService
from baton_server.work.application.views import ItemView
from baton_server.work.domain.ids import new_human_id
from baton_server.work.domain.imports import ImportedChange
from baton_server.work.domain.items import ItemState, WorkItem
from baton_server.work.domain.plans import Plan
from baton_server.work.domain.search import DocumentKind, SearchDocument

OPEN_ITEMS_LIMIT = 5_000

__all__ = [
    "DocumentKind",
    "ImportHistory",
    "ImportedPlan",
    "InitiativeProgress",
    "ItemCounts",
    "ItemDirectory",
    "ItemList",
    "ItemSummary",
    "ItemView",
    "PlanSummary",
    "RoleNotice",
    "SearchDocument",
    "WorkApi",
    "new_human_id",
]


ImportHistory = ImportedChange
"""One devkit changelog entry of an imported item or plan, its actor mapped to a member or placeholder id."""


@dataclass(frozen=True, slots=True)
class InitiativeProgress:
    items_open: int
    items_done: int


@dataclass(frozen=True, slots=True)
class ItemSummary:
    id: uuid.UUID
    human_id: str
    title: str
    state: ItemState
    project_id: uuid.UUID | None
    initiative_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class ItemName:
    """An item as a standup names it: its title, its work item type and its state."""

    title: str
    type: str
    state: ItemState


@dataclass(frozen=True, slots=True)
class PlanSummary:
    id: uuid.UUID
    human_id: str
    title: str
    kind: str
    state: str | None
    project_id: uuid.UUID | None
    initiative_id: uuid.UUID | None
    version: int
    owner_member_id: uuid.UUID | None = None
    open_to_take: bool = False
    default_accountable_member_id: uuid.UUID | None = None
    anchors: frozenset[str] = frozenset()
    """The requirement and criterion ids its body carries or once carried (R26.5): the ids ``P-…#R4`` may name."""


def _plan_summary(plan: Plan) -> PlanSummary:
    return PlanSummary(
        plan.id,
        plan.human_id,
        plan.title,
        plan.kind.value,
        plan.state.value if plan.state is not None else None,
        plan.project_id,
        plan.initiative_id,
        plan.version,
        owner_member_id=plan.owner_member_id,
        open_to_take=plan.open_to_take,
        default_accountable_member_id=plan.default_accountable_member_id,
        anchors=frozenset(plan.anchors),
    )


@service
class ItemDirectory:
    """Items and plans by their human ids, for contexts that name them the way the API does (the ledger's results
    and trace nodes). It reads the repositories only, so the contexts work itself depends on can depend on it."""

    def __init__(self, items: WorkItemRepository, plans: PlanRepository) -> None:
        self._items = items
        self._plans = plans

    async def items_by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, ItemSummary]:
        found = await self._items.many_by_human_id(org_id, human_ids)
        return {
            human_id: ItemSummary(item.id, item.human_id, item.title, item.state, item.project_id, item.initiative_id)
            for human_id, item in found.items()
        }

    async def item_summaries(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, ItemSummary]:
        found = await self._items.many(org_id, item_ids)
        return {
            item.id: ItemSummary(item.id, item.human_id, item.title, item.state, item.project_id, item.initiative_id)
            for item in found.values()
        }

    async def template_refs(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        """The template version each item follows now (``template_ref``), for the items that follow one: what a run
        serving the item must meet beside its playbook (ADR 0034 decision 4)."""
        found = await self._items.many(org_id, item_ids)
        return {item.id: item.template_ref for item in found.values() if item.template_ref is not None}

    async def responsible_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None = None
    ) -> Sequence[uuid.UUID]:
        """The open items whose responsible is the member or one of their agents, in those projects (every project
        when None), by id: what a handoff carries when someone leaves a team or is deactivated (R59.4)."""
        found = await self._items.open_of(org_id, [member_id], project_ids)
        return sorted({item.id for item in found})

    async def plans_by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, PlanSummary]:
        found = await self._plans.many_by_human_id(org_id, human_ids)
        return {human_id: _plan_summary(plan) for human_id, plan in found.items()}

    async def plan_summaries(
        self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, PlanSummary]:
        """The plans of ``plan_ids`` that exist, by id, in one read (the trace edges of runs and decisions)."""
        found = await self._plans.many(org_id, plan_ids) if plan_ids else {}
        return {plan_id: _plan_summary(plan) for plan_id, plan in found.items()}

    async def plan_summary(self, org_id: uuid.UUID, plan_id: uuid.UUID) -> PlanSummary | None:
        """One plan by its id, with its owner and whether it is open to take (a run step's take, R56)."""
        plan = await self._plans.get(org_id, plan_id)
        return _plan_summary(plan) if plan is not None else None


@dataclass(frozen=True, slots=True)
class ItemList:
    """Up to ``limit`` items and how many there are in all (the briefing shows 5 and counts the rest)."""

    items: list[ItemView]
    total: int


@service
class WorkApi:
    def __init__(
        self,
        service: WorkService,
        plans: PlanService,
        items: WorkItemRepository,
        search: SearchIndex,
        locks: ItemLocks,
        portfolio: PortfolioApi,
        bodies: WorkBodies,
        load: WorkLoad | None = None,
        board: BoardService | None = None,
        titles: ItemTitles | None = None,
        plan_work: PlanWorkService | None = None,
        notices: RoleNotices | None = None,
    ) -> None:
        self.service = service
        self.plans = plans
        self._items = items
        self._search = search
        self._locks = locks
        self._portfolio = portfolio
        self._bodies = bodies
        self._load = load
        self._board = board
        self._titles = titles
        self._plan_work = plan_work
        self._notices = notices

    # -- titles of items other records name (the live board's pending handoffs) ------------------------------------

    async def item_titles(self, principal: Principal, refs: Sequence[str]) -> dict[str, str]:
        """The titles of the items ``refs`` names (human ids) that the principal may read, as ``getItem`` decides
        it: the read scope, and a project the principal sees or, for an initiative's own item, an initiative it may
        read. Items that do not exist or that the principal may not read are absent, so an answer never says they
        exist. One read of the items and one of the principal's projects, whatever the number of refs."""
        if self._titles is None:
            raise RuntimeError("the work context was built without the item titles read")
        wanted = list(dict.fromkeys(refs))
        if not wanted or not principal.has_scope(Scope.READ):
            return {}
        found = await self._titles.titles_by_human_id(principal.org_id, wanted)
        if not found:
            return {}
        projects = frozenset(await self._portfolio.roles(principal))
        initiatives: frozenset[uuid.UUID] = frozenset()
        if any(row.project_id is None and row.initiative_id is not None for row in found.values()):
            initiatives = frozenset(await self._portfolio.initiatives(principal))
        readable = {
            ref: row.title
            for ref, row in found.items()
            if (row.project_id is not None and row.project_id in projects)
            or (row.project_id is None and row.initiative_id is not None and row.initiative_id in initiatives)
        }
        return {ref: readable[ref] for ref in wanted if ref in readable}

    async def item_names(
        self, principal: Principal, refs: Sequence[str], *, moment: AsOf | None = None
    ) -> dict[str, ItemName]:
        """The title, type and state of each item ``refs`` names (human ids) that the principal may read now, by
        :meth:`item_titles`' rule; as of ``moment``, each as it stood then, and absent if it did not exist then."""
        readable = await self.item_titles(principal, refs)
        if not readable:
            return {}
        current = await self._items.many_by_human_id(principal.org_id, list(readable))
        found = current
        if moment is not None:
            ids = [item.id for item in current.values()]
            past = await self.service.history().many(principal.org_id, ids, moment=moment)
            found = {item.human_id: item for item in past.values()}
        return {
            ref: ItemName(found[ref].title, str(found[ref].type), found[ref].state) for ref in readable if ref in found
        }

    # -- the team view and the project overview (R31.6, R31.7, R58.9) ----------------------------------------------

    async def load(self, principal: Principal, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, LoadCount]:
        """Each person's open items and steps (their own and their agents') over the projects the reader may see
        (D152); people with nothing open are absent."""
        if self._load is None or not member_ids:
            return {}
        return await self._load.load(principal.org_id, member_ids, seen=await seen_by(self._portfolio, principal))

    async def agents_responsible(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        """The agents of these people responsible for an open item of those projects (R46.9, D530)."""
        if not member_ids or not project_ids:
            return frozenset()
        found = await self._items.open_of(org_id, member_ids, project_ids)
        return frozenset(item.assignee_agent_id for item in found if item.assignee_agent_id is not None)

    async def in_progress_of(
        self, principal: Principal, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[str]]:
        """The human ids of each person's items in progress (theirs and their agents'), over the projects the reader
        may see, by human id."""
        visible = frozenset(await self._portfolio.visible_projects(principal))
        found: dict[uuid.UUID, list[str]] = {}
        for member_id in dict.fromkeys(member_ids):
            query = ItemQuery(visible_projects=visible, state=ItemState.IN_PROGRESS, assignee_member_id=member_id)
            ids: list[str] = []
            cursor: str | None = None
            while len(ids) < OPEN_ITEMS_LIMIT:
                page = await self._items.list(principal.org_id, query, PageRequest.of(500, cursor))
                ids.extend(item.human_id for item in page.items)
                if page.next_cursor is None:
                    break
                cursor = page.next_cursor
            found[member_id] = sorted(ids)
        return found

    async def over_limit_columns(self, principal: Principal, project_id: uuid.UUID) -> list[dict[str, Any]]:
        """The project board's ``BoardColumn`` bodies over their WIP limit (R57.6)."""
        if self._board is None:
            return []
        view = await self._board.board(principal, BoardFilters(project_id=project_id, per_cell=1))
        columns = (await self._bodies.board(principal.org_id, view))["columns"]
        return [column for column in columns if column["over_limit"]]

    async def run_items(self, principal: Principal, item_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, RunItem]:
        """The items runs serve, as a step's ``WorkUnit`` names them (R57.15, D580), for those the reader may see now:
        each one's id, title, due date and whether it is overdue; one read of the items, whatever their number."""
        if not item_ids:
            return {}
        found = await self._items.many(principal.org_id, item_ids)
        seen = await seen_by(self._portfolio, principal)
        return await run_items(principal.org_id, found.values(), seen, self.service.overdue)

    async def unit_bodies(self, principal: Principal, items: Sequence[WorkItem]) -> list[dict[str, Any]]:
        """The contract's ``WorkUnit`` bodies of these items, in their order, as the reader sees them."""
        roles = dict(await self._portfolio.roles(principal))
        return await self._bodies.units(principal.org_id, await self.service.views(principal, items, roles))

    # -- the work of a playbook start (startPlaybookRun), in the start's unit -----------------------------------------

    async def create_run_item(
        self, principal: Principal, *, project_id: uuid.UUID, item_type: str, title: str, plan: str | None
    ) -> uuid.UUID:
        """The item a new playbook run serves, made as ``createItem`` makes an item of ``item_type`` titled
        ``title`` in the project, in ``plan`` when given: its id."""
        view = await self.service.create_item(
            principal, NewItem(type=item_type, title=title, project_id=project_id, plan=plan)
        )
        return view.item.id

    async def admit_run(self, principal: Principal, plan: str, project_id: uuid.UUID) -> uuid.UUID:
        """The id of the plan ``plan`` (``P-…``) a new run of the project starts in (``PlanWorkService.admit_run``)."""
        if self._plan_work is None:
            raise RuntimeError("work was built without its plans' work")
        return await self._plan_work.admit_run(principal, plan, project_id)

    async def item_run_plan(self, principal: Principal, item_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        """The plan a new run of the project for an existing item belongs to (``PlanWorkService.item_run_plan``)."""
        if self._plan_work is None:
            raise RuntimeError("work was built without its plans' work")
        return await self._plan_work.item_run_plan(principal, item_id, project_id)

    async def start_for_activity(self, principal: Principal, item_id: uuid.UUID, session_id: uuid.UUID) -> None:
        """An activity's start starts its item (R2.7, the Activity state machine's Start): an item that is ready or in
        the backlog moves to in progress under the starter's lock, linked to the session's branch, as ``start`` does,
        when the starter can take the lock; an item in any other state, whose lock another member holds, or that the
        starter may not take (a person who may not work in the project, an agent on someone else's work) is left as
        it is, and the activity starts all the same."""
        found = (await self._items.many(principal.org_id, [item_id])).get(item_id)
        if found is None or found.state not in (ItemState.READY, ItemState.BACKLOG) or found.project_id is None:
            return
        view = await self.service.item(principal, found.human_id)
        if view.lock is not None and view.lock.holder_member_id != principal.member_id:
            return
        try:
            await self.service.transition_item(
                principal, found.human_id, TransitionInput("start", session_id=session_id)
            )
        except (ValidationFailed, PersonRequired, Conflict, Forbidden, TransitionNotAllowed):
            # The start's refusals of the starter come before it writes anything: who takes the item is decided, and
            # the lock taken, ahead of the item's save. A token without the work scope (403) and a start the item's
            # state machine refuses leave the item as it is too; the activity starts all the same.
            return

    # -- the devkit importer (ADR 0015): in its batch unit, upserts by human id ------------------------------------

    async def import_item(
        self,
        principal: Principal,
        *,
        human_id: str,
        type: str,
        title: str,
        state: str,
        bucket: str,
        priority: str,
        body: str,
        version: int,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        assignee_member_id: uuid.UUID | None = None,
        due_date: dt.date | None = None,
        links: Sequence[str] = (),
        created_at: dt.datetime | None = None,
        updated_at: dt.datetime | None = None,
        original_member: uuid.UUID | None = None,
        history: Sequence[ImportHistory] = (),
    ) -> uuid.UUID:
        return await self.service.import_item(
            principal,
            human_id=human_id,
            type=type,
            title=title,
            state=state,
            bucket=bucket,
            priority=priority,
            body=body,
            version=version,
            project_id=project_id,
            initiative_id=initiative_id,
            assignee_member_id=assignee_member_id,
            due_date=due_date,
            links=links,
            created_at=created_at,
            updated_at=updated_at,
            original_member=original_member,
            history=history,
        )

    async def import_plan(
        self,
        principal: Principal,
        *,
        human_id: str | None,
        path: str,
        title: str,
        kind: str,
        status: str,
        version: int,
        body: str,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        supersedes: str | None = None,
        created_at: dt.datetime | None = None,
        original_member: uuid.UUID | None = None,
        approved_by: uuid.UUID | None = None,
        history: Sequence[ImportHistory] = (),
    ) -> ImportedPlan:
        """One devkit version of a plan: the plan, and the plan its ``supersedes`` names when it stays as it was
        because the importer does not maintain its project or initiative."""
        return await self.plans.import_plan(
            principal,
            human_id=human_id,
            path=path,
            title=title,
            kind=kind,
            status=status,
            version=version,
            body=body,
            project_id=project_id,
            initiative_id=initiative_id,
            supersedes=supersedes,
            created_at=created_at,
            original_member=original_member,
            approved_by=approved_by,
            history=history,
        )

    @app_event_listener
    async def on_item_lock_expired(self, fact: ItemLockExpired) -> None:
        await self.service.on_item_lock_expired(fact)

    @app_event_listener
    async def on_item_lock_changed(self, fact: ItemLockChanged) -> None:
        """An item's lock ended or moved: ``item.lock_changed`` at the unit's end when nothing else journals it."""
        await self.service.on_item_lock_changed(fact)

    @app_event_listener
    async def on_team_assignment_taken(self, fact: TeamAssignmentTaken) -> None:
        await self.service.on_team_assignment_taken(fact)

    @app_event_listener
    async def on_handoff_accepted(self, fact: HandoffAccepted) -> None:
        await self.service.on_handoff_accepted(fact)

    @app_event_listener
    async def on_item_lock_expiring(self, fact: ItemLockExpiring) -> None:
        """An hour before a lock runs out: the holder's ``lock_expiring`` notice with the renew action."""
        await self.service.on_item_lock_expiring(fact)

    @app_event_listener
    async def on_item_lock_renewed(self, fact: ItemLockRenewed) -> None:
        """What renewed an item's lock, on the item (``lock_renewed_by``), in the renewal's unit."""
        await self.service.on_item_lock_renewed(fact)

    @app_event_listener
    async def on_take_accepted(self, fact: TakeAccepted) -> None:
        """An accepted take request of an item assigns it through the rule in the answer's unit."""
        await self.service.on_take_accepted(fact)

    async def milestone_counts(
        self, principal: Principal, milestone_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, MilestoneCounts]:
        """A milestone's items over the projects the reader may see: total, done, open per state, overdue; now, or
        as of ``moment`` (overdue on that day)."""
        if not milestone_ids:
            return {}
        visible = await self._portfolio.visible_projects(principal)
        if moment is not None:
            return await self.service.history().milestone_counts(
                principal.org_id,
                milestone_ids,
                today=moment.committed_at.date(),
                visible_projects=visible,
                moment=moment,
            )
        today = (await self.service.now()).date()
        return await self._items.milestone_counts(
            principal.org_id, milestone_ids, today=today, visible_projects=visible
        )

    async def open_milestone_items(
        self, org_id: uuid.UUID, project_id: uuid.UUID, milestone_id: uuid.UUID
    ) -> list[str]:
        """The human ids of the milestone's open items (closing it with open items needs a reason naming them)."""
        query = ItemQuery(visible_projects=frozenset({project_id}), milestone_id=milestone_id, open=True)
        found: list[str] = []
        cursor: str | None = None
        while True:
            page = await self._items.list(org_id, query, PageRequest.of(500, cursor))
            found += [item.human_id for item in page.items]
            if page.next_cursor is None or len(found) >= OPEN_ITEMS_LIMIT:
                break
            cursor = page.next_cursor
        return sorted(found)

    async def index(self, org_id: uuid.UUID, document: SearchDocument) -> None:
        await self._search.upsert(org_id, document)

    async def unindex(self, org_id: uuid.UUID, kind: DocumentKind, record_id: uuid.UUID) -> None:
        await self._search.remove(org_id, kind, record_id)

    async def initiative_progress(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> InitiativeProgress:
        """Open and done items linked to the initiative; as of ``moment``, then."""
        counts = await self._items.initiative_counts(org_id, initiative_id, moment=moment)
        return InitiativeProgress(counts.open, counts.done)

    async def item_counts(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None) -> ItemCounts:
        """Open, Now and done items of the project; as of ``moment``, then."""
        return await self._items.counts(org_id, project_id, moment=moment)

    async def open_branches(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[str]:
        """Distinct linked branches of the project's open items; as of ``moment``, of the items open then."""
        return await self._items.open_branches(org_id, project_id, moment=moment)

    async def summaries(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, ItemSummary]:
        found = await self._items.many(org_id, item_ids)
        return {
            item.id: ItemSummary(item.id, item.human_id, item.title, item.state, item.project_id, item.initiative_id)
            for item in found.values()
        }

    async def open_items(
        self,
        principal: Principal,
        project_ids: Collection[uuid.UUID],
        *,
        initiative_id: uuid.UUID | None = None,
        moment: AsOf | None = None,
    ) -> list[WorkItem]:
        """Every open item of the projects (or of the initiative) the caller may see, for the reports (R31.3); as of
        ``moment``, the items open then, as they stood then."""
        roles = await self._portfolio.roles(principal)
        initiatives = await self._portfolio.initiatives(principal)
        query = ItemQuery(
            visible_projects=frozenset(p for p in project_ids if p in roles),
            visible_initiatives=frozenset({initiative_id})
            if initiative_id is not None and initiative_id in initiatives
            else frozenset(),
            initiative_id=initiative_id,
            open=True,
        )
        found: list[WorkItem] = []
        cursor: str | None = None
        while len(found) < OPEN_ITEMS_LIMIT:
            page = (
                await self.service.history().items(principal.org_id, query, PageRequest.of(500, cursor), moment=moment)
                if moment is not None
                else await self._items.list(principal.org_id, query, PageRequest.of(500, cursor))
            )
            found.extend(page.items)
            if page.next_cursor is None:
                break
            cursor = page.next_cursor
        return found[:OPEN_ITEMS_LIMIT]

    async def item_bodies(self, org_id: uuid.UUID, views: Sequence[ItemView]) -> list[dict[str, Any]]:
        """The contract's ``WorkItem`` bodies of these items (the briefing's lists), in their order."""
        return await self._bodies.items(org_id, views)

    async def now_items(self, principal: Principal, project_ids: Collection[uuid.UUID], *, limit: int = 5) -> ItemList:
        """The caller's open items in bucket Now (R29.4), among projects it may see."""
        if principal.member_id is None:
            return ItemList([], 0)
        roles = await self._portfolio.roles(principal)
        visible = [project_id for project_id in project_ids if project_id in roles]
        page = await self._items.now_items(principal.org_id, principal.member_id, visible, 200)
        views = await self.service.views(principal, list(page.items)[:limit], dict(roles))
        return ItemList(views, len(page.items))

    async def agent_notices(
        self, principal: Principal, agent_id: uuid.UUID, since: dt.datetime, until: dt.datetime, *, limit: int = 5
    ) -> tuple[list[RoleNotice], int]:
        """The changes of items and runs' steps in projects the caller may see that the agent is consulted or
        informed on, recorded after ``since`` and up to ``until`` (R54.3, ADR 0057 decision 3): the newest ``limit``,
        and how many there are."""
        if self._notices is None:
            return [], 0
        roles = await self._portfolio.roles(principal)
        return await self._notices.agent_notices(principal.org_id, agent_id, list(roles), since, until, limit)

    async def locked_by_others(self, principal: Principal, project_id: uuid.UUID, *, limit: int = 5) -> ItemList:
        """Items of the project whose lock another member holds (R29.4)."""
        roles = await self._portfolio.roles(principal)
        if project_id not in roles:
            return ItemList([], 0)
        running = list(await self._items.in_progress(principal.org_id, project_id))
        locks = await self._locks.item_locks(principal.org_id, [item.id for item in running])
        others = [
            item for item in running if item.id in locks and locks[item.id].holder_member_id != principal.member_id
        ]
        views = await self.service.views(
            principal, others[:limit], {project_id: roles.get(project_id, ProjectRole.VIEWER)}
        )
        return ItemList(views, len(others))
