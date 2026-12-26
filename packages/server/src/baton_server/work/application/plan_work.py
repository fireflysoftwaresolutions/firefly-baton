"""A plan holds its work (ADR 0044 decision 1, R26.8 to R26.10): Who does what, adding and removing work, the
plan's versioned settings, and the work that moves when a plan is superseded.

An item or a run belongs to at most one plan (``plan_id``); adding an item that is in another plan moves it, and the
journal names the plan it came from. The plan's owner, a maintainer of its project or an admin changes its work and
its settings; an agent only the work of a plan its own person owns, and never a plan's owner (403
``person-required``). None of this touches the plan's body, its version or its approval: settings have their own
version (R26.9).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

from pyfly.container import component, service

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import AsOf
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.assignment import (
    Candidate,
    Channel,
    Holder,
    HolderKind,
    channel_of,
    require_may_work,
)
from baton_server.shared.kernel.errors import Forbidden, NotFound, PersonRequired, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope
from baton_server.work.application.assignments import member_ref
from baton_server.work.application.load import run_items, seen_by
from baton_server.work.application.plans import PlanService
from baton_server.work.application.ports import (
    Directory,
    HeldUnits,
    Inbox,
    ItemQuery,
    ItemSort,
    PlanRepository,
    PlanRuns,
    RunStep,
    WorkItemRepository,
    WorkLoad,
)
from baton_server.work.application.services import WorkService, item_unit
from baton_server.work.application.views import ItemView, PlanView, StepFacts
from baton_server.work.domain.items import ItemState, WorkItem
from baton_server.work.domain.plans import Plan, PlanState
from baton_server.work.domain.values import UNSET, Unset

PLAN_ITEMS_LIMIT: Final = 2_000
REASON_MINIMUM: Final = 10
REASON_MAXIMUM: Final = 500
OPEN_STEP_STATES: Final = frozenset({"pending", "running", "blocked", "unverified"})
STEP_UNIT: Final = "step:"


@component
@dataclass(slots=True)
class PlanWorkDeps:
    plans: PlanRepository
    items: WorkItemRepository
    work: WorkService
    plan_service: PlanService
    portfolio: PortfolioApi
    directory: Directory
    runs: PlanRuns | None = None
    load: WorkLoad | None = None
    inbox: Inbox | None = None
    units: HeldUnits | None = None


@dataclass(frozen=True, slots=True)
class PersonLoad:
    """A responsible person's load (``Load``): open work over the reader's visible projects, and capacity."""

    member_id: uuid.UUID
    open: int
    capacity: int


@dataclass(frozen=True, slots=True)
class Unit:
    """One unit of a plan's work: an item's view, or one of its runs' steps."""

    item: ItemView | None = None
    step: RunStep | None = None

    @property
    def id(self) -> uuid.UUID:
        if self.item is not None:
            return self.item.item.id
        if self.step is None:
            raise ValueError("a unit is an item or a step")
        return self.step.step_id

    @property
    def state(self) -> str:
        return self.item.item.state.value if self.item is not None else (self.step.state if self.step else "")

    @property
    def responsible(self) -> Holder | None:
        return self.item.item.responsible if self.item is not None else (self.step.responsible if self.step else None)

    @property
    def open(self) -> bool:
        if self.item is not None:
            return self.item.item.state.open
        return self.step is not None and self.step.state in OPEN_STEP_STATES


@dataclass(frozen=True, slots=True)
class PlanWorkView:
    """Who does what: the plan, the page of its units in rank order (each item's run steps after it), its runs,
    and totals over the whole plan."""

    plan: PlanView
    owner_active: bool
    units: Page[Unit]
    run_ids: list[uuid.UUID]
    by_state: dict[str, int]
    unassigned: int
    overdue: int
    blocked: int
    take_requests_waiting: int
    load: list[PersonLoad] = field(default_factory=list[PersonLoad])
    step_takes: dict[uuid.UUID, int] = field(default_factory=dict[uuid.UUID, int])
    step_facts: dict[uuid.UUID, StepFacts] = field(default_factory=dict[uuid.UUID, StepFacts])


def require_reason(reason: str | None) -> str:
    """Plan work and owner changes take a reason of 10 to 500 characters (422 ``reason-required``)."""
    text = reason.strip() if reason is not None else ""
    if not REASON_MINIMUM <= len(text) <= REASON_MAXIMUM:
        raise ValidationFailed(
            "This change needs a reason of 10 to 500 characters.",
            errors=[("/reason", "10 to 500 characters")],
            slug=ProblemType.REASON_REQUIRED,
        )
    return text


def order_units(items: Sequence[ItemView], steps: Sequence[RunStep]) -> list[Unit]:
    """Items by their rank, each item's run steps after it by number, then the steps of runs with no item of the
    plan, by run and number (``PlanWork.units``)."""
    by_item: dict[uuid.UUID, list[RunStep]] = {}
    loose: list[RunStep] = []
    held = {view.item.id for view in items}
    for step in steps:
        if step.item_id is not None and step.item_id in held:
            by_item.setdefault(step.item_id, []).append(step)
        else:
            loose.append(step)
    units: list[Unit] = []
    for view in sorted(items, key=lambda v: (v.item.board_rank or "", v.item.id)):
        units.append(Unit(item=view))
        units += [Unit(step=step) for step in sorted(by_item.get(view.item.id, []), key=lambda s: s.number)]
    units += [Unit(step=step) for step in sorted(loose, key=lambda s: (str(s.run_id), s.number))]
    return units


@service
class PlanWorkService:
    def __init__(self, deps: PlanWorkDeps) -> None:
        self._d = deps

    # -- rights --------------------------------------------------------------------------------------------------

    async def _role(self, principal: Principal, plan: Plan, needed: ProjectRole, scope: Scope) -> ProjectRole:
        return await self._d.plan_service.role_on(principal, plan, needed=needed, scope=scope)

    async def _require_manager(self, principal: Principal, plan: Plan, *, how: str) -> ProjectRole:
        """The plan's owner, a maintainer of its project or an admin; an agent only for its own person's plan. An
        owner who only views the project changes nothing in it (ADR 0048)."""
        role = await self._role(principal, plan, ProjectRole.CONTRIBUTOR, Scope.PLANS)
        owner = principal.member_id is not None and principal.member_id == plan.owner_member_id
        if channel_of(principal) is Channel.AGENT and not owner:
            raise PersonRequired(
                "An agent changes only its own person's plans; your person makes this change.",
                console_path=f"/plans/{plan.human_id}",
                command=how,
            )
        if not (owner or role.at_least(ProjectRole.MAINTAINER) or principal.is_admin()):
            raise Forbidden("The plan's owner, a maintainer or an admin changes a plan's work and settings.")
        return role

    # -- Who does what -------------------------------------------------------------------------------------------

    async def plan_items(self, principal: Principal, plan: Plan, *, moment: AsOf | None = None) -> list[WorkItem]:
        """The plan's items the caller may see, in rank order (at most 2,000): now, or as of ``moment``."""
        roles = await self._d.portfolio.roles(principal)
        initiatives = await self._d.portfolio.initiatives(principal)
        query = ItemQuery(
            visible_projects=frozenset(roles),
            visible_initiatives=frozenset(initiatives),
            plan_id=plan.id,
            sort=ItemSort.RANK,
        )
        found: list[WorkItem] = []
        cursor: str | None = None
        while len(found) < PLAN_ITEMS_LIMIT:
            request = PageRequest.of(500, cursor)
            page = (
                await self._d.items.list(principal.org_id, query, request)
                if moment is None
                else await self._d.work.history().items(principal.org_id, query, request, moment=moment)
            )
            found.extend(page.items)
            if page.next_cursor is None:
                break
            cursor = page.next_cursor
        return found[:PLAN_ITEMS_LIMIT]

    async def plan_steps(
        self, principal: Principal, plan: Plan, *, moment: AsOf | None = None
    ) -> tuple[list[RunStep], list[uuid.UUID]]:
        if self._d.runs is None:
            return [], []
        found = await self._d.runs.plan_steps(principal, plan.id, moment=moment)
        return list(found.steps), list(found.run_ids)

    async def step_facts(
        self, principal: Principal, steps: Sequence[RunStep], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, StepFacts]:
        """What each step's ``WorkUnit`` names beside the step (D580), now or as of ``moment``: its run's item when the
        reader may see it, its run's goal and the first open step it waits for; one read of the steps and one of the
        items, whatever their number."""
        if self._d.units is None or not steps:
            return {}
        org_id = principal.org_id
        listed = await self._d.units.steps(org_id, [step.step_id for step in steps], moment=moment)
        served = {step.item_id for step in listed.values() if step.item_id is not None}
        found = await self._d.units.items(org_id, served, moment=moment) if served else {}
        at = moment.committed_at if moment is not None else None

        async def overdue(org: uuid.UUID, items: Sequence[WorkItem]) -> set[uuid.UUID]:
            return await self._d.work.overdue(org, items, at=at)

        named = await run_items(org_id, found.values(), await seen_by(self._d.portfolio, principal), overdue)
        return {
            step_id: StepFacts(named.get(step.item_id) if step.item_id is not None else None, step.goal, step.waits_for)
            for step_id, step in listed.items()
        }

    async def work(
        self, principal: Principal, ref: str, *, limit: int | None, cursor: str | None, moment: AsOf | None = None
    ) -> PlanWorkView:
        """``getPlanWork``: every item and step of the plan with its roles; totals over the whole plan (R26.10).
        As of ``moment``, the plan, its items, its steps and its take requests are read as they were then; who may
        read it is decided at the present, and 404 ``did_not_exist_as_of`` answers only them (ADR 0036)."""
        plan = await self._d.plan_service.resolve_plan(principal.org_id, ref)
        role = await self._role(principal, plan, ProjectRole.VIEWER, Scope.READ)
        if moment is not None:
            past = await self._d.work.history().plan(principal.org_id, plan.id, moment=moment)
            if past is None:
                raise NotFound.did_not_exist("plan", moment.committed_at)
            plan = past
        items = await self.plan_items(principal, plan, moment=moment)
        scope = plan.project_id or plan.initiative_id
        roles = dict(await self._d.portfolio.roles(principal))
        if scope is not None:
            roles[scope] = role
        views = await self._d.work.views(principal, items, roles, moment=moment)
        steps, run_ids = await self.plan_steps(principal, plan, moment=moment)
        units = order_units(views, steps)
        step_takes: dict[uuid.UUID, int] = {}
        open_steps = {
            step.step_id: f"{STEP_UNIT}{_stp(step.step_id)}" for step in steps if step.state in OPEN_STEP_STATES
        }
        if self._d.inbox is not None and open_steps:  # the open steps' take requests, counted in one read
            counted = await self._d.inbox.open_take_counts(principal.org_id, set(open_steps.values()), moment=moment)
            step_takes = {step_id: counted.get(unit, 0) for step_id, unit in open_steps.items()}
        by_state: dict[str, int] = {}
        for unit in units:
            by_state[unit.state] = by_state.get(unit.state, 0) + 1
        page = page_of(_after(units, PageRequest.of(limit, cursor)), PageRequest.of(limit, cursor), _cursor)
        owner = (
            (await self._d.directory.members(principal.org_id, [plan.owner_member_id])).get(plan.owner_member_id)
            if plan.owner_member_id is not None
            else None
        )
        return PlanWorkView(
            plan=await self._d.plan_service.view(principal, plan),
            owner_active=owner is not None and not owner.former,
            units=page,
            run_ids=run_ids,
            by_state=by_state,
            unassigned=sum(1 for unit in units if unit.open and unit.responsible is None),
            overdue=sum(1 for view in views if view.overdue),
            blocked=sum(1 for unit in units if unit.state == ItemState.BLOCKED.value),
            take_requests_waiting=sum(view.take_requests_open for view in views) + sum(step_takes.values()),
            load=await self._loads(principal, units),
            step_takes=step_takes,
            step_facts=await self.step_facts(
                principal, [unit.step for unit in page.items if unit.step is not None], moment=moment
            ),
        )

    async def _loads(self, principal: Principal, units: Sequence[Unit]) -> list[PersonLoad]:
        """Each responsible person of the plan in name order, never by load (R36.2), with their load over the
        projects the reader may see (D152)."""
        people = {
            unit.responsible.member_id
            for unit in units
            if unit.open
            and unit.responsible is not None
            and unit.responsible.kind is not HolderKind.TEAM
            and unit.responsible.member_id is not None
        }
        if not people:
            return []
        seen = await seen_by(self._d.portfolio, principal)
        counts = await self._d.load.load(principal.org_id, people, seen=seen) if self._d.load else {}
        facts = await self._d.directory.work_facts(principal.org_id, people)
        names = await self._d.directory.members(principal.org_id, people)
        ordered = sorted(people, key=lambda m: (names[m].display_name.casefold() if m in names else "", str(m)))
        return [
            PersonLoad(m, counts[m].open if m in counts else 0, facts[m].capacity if m in facts else 0) for m in ordered
        ]

    # -- the plan's work ------------------------------------------------------------------------------------------

    async def _items_of_scope(self, principal: Principal, plan: Plan, refs: Sequence[str]) -> list[WorkItem]:
        items: list[WorkItem] = []
        for n, ref in enumerate(refs):
            item = await self._d.work.resolve_item(principal.org_id, ref)
            if not _of_scope(plan, item):
                raise ValidationFailed(
                    "An item joins a plan of its own project or initiative.", errors=[(f"/items/{n}", "other scope")]
                )
            items.append(item)
        return items

    async def add_work(
        self, principal: Principal, ref: str, *, items: Sequence[str], runs: Sequence[uuid.UUID], reason: str | None
    ) -> PlanWorkView:
        """``addPlanWork``: an item in another plan moves here, and the entry names the plan it came from. The rights
        come before the plan's kind and state, which answer only someone who may see the plan."""
        plan = await self._d.plan_service.resolve_plan(principal.org_id, ref)
        await self._require_manager(principal, plan, how=f'baton plan work add {plan.human_id} --reason "…"')
        plan.require_work()
        why = await self._reason_text(principal, require_reason(reason))
        moved_from: list[dict[str, str]] = []
        added: list[uuid.UUID] = []
        for item in await self._items_of_scope(principal, plan, items):
            if item.plan_id == plan.id:
                continue
            if item.plan_id is not None:
                moved_from.append({"item": str(item.id), "plan": str(item.plan_id)})
            item.plan_id = plan.id
            await self._d.items.save(item, based_on=item.version)
            added.append(item.id)
        within = await self._projects_of(principal, plan)
        moved_runs = await self._move_runs(principal, runs, plan.id, why, within=within, leaving=None)
        if added or moved_runs:
            payload = {
                "items": [str(i) for i in added],
                "runs": [str(r) for r in moved_runs],
                "moved_from": moved_from,
            }
            await self._d.plan_service.record(
                principal, plan, [DomainEvent("plan.work_added", "plan", plan.id, payload, (why,))]
            )
        return await self.work(principal, ref, limit=None, cursor=None)

    async def admit_run(self, principal: Principal, ref: str, project_id: uuid.UUID) -> uuid.UUID:
        """The plan a new run of ``project_id`` starts in (``startPlaybookRun``'s ``plan``), by id: its owner, a
        maintainer or an admin adds the run, as ``addPlanWork`` adds work. A plan of another scope answers as an
        unknown one, 422 at ``/plan``, so the start tells nothing about plans outside the run's project; the rights
        come before the plan's kind and state. The run's own ``run.started`` entry records the plan."""
        plan = await self._d.plans.get_by_human_id(principal.org_id, ref)
        if plan is None or project_id not in await self._projects_of(principal, plan):
            raise ValidationFailed("No such plan in this project.", errors=[("/plan", "unknown plan")])
        await self._require_manager(principal, plan, how=f"baton playbook start … --plan {plan.human_id}")
        plan.require_work()
        return plan.id

    async def item_run_plan(self, principal: Principal, item_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        """The plan a new run of ``project_id`` for the existing item ``item_id`` belongs to (R28.11): the item's own
        plan, which its managers chose when they added the item, so the start asks no right of theirs; none when the
        item is in no plan, or its plan holds no work, was superseded, or holds no run of ``project_id``, the plans
        ``admit_run`` refuses."""
        item = await self._d.items.get(principal.org_id, item_id)
        plan = await self._d.plans.get(principal.org_id, item.plan_id) if item and item.plan_id else None
        if plan is None or not plan.holds_work or plan.state is PlanState.SUPERSEDED:
            return None
        return plan.id if project_id in await self._projects_of(principal, plan) else None

    async def remove_work(
        self, principal: Principal, ref: str, *, items: Sequence[str], runs: Sequence[uuid.UUID], reason: str | None
    ) -> PlanWorkView:
        """``removePlanWork``: the items and runs leave the plan; nothing else about them changes."""
        plan = await self._d.plan_service.resolve_plan(principal.org_id, ref)
        await self._require_manager(principal, plan, how=f'baton plan work remove {plan.human_id} --reason "…"')
        why = await self._reason_text(principal, require_reason(reason))
        removed: list[uuid.UUID] = []
        for n, item_ref in enumerate(items):
            item = await self._d.work.resolve_item(principal.org_id, item_ref)
            if item.plan_id != plan.id:
                raise ValidationFailed("The item is not in this plan.", errors=[(f"/items/{n}", "not in the plan")])
            item.plan_id = None
            await self._d.items.save(item, based_on=item.version)
            removed.append(item.id)
        moved_runs = await self._move_runs(principal, runs, None, why, within=None, leaving=plan.id)
        if removed or moved_runs:
            payload = {"items": [str(i) for i in removed], "runs": [str(r) for r in moved_runs], "moved_from": []}
            event = DomainEvent("plan.work_removed", "plan", plan.id, payload, (why,))
            await self._d.plan_service.record(principal, plan, [event])
        return await self.work(principal, ref, limit=None, cursor=None)

    async def _move_runs(
        self,
        principal: Principal,
        runs: Sequence[uuid.UUID],
        plan_id: uuid.UUID | None,
        why: TextField,
        *,
        within: frozenset[uuid.UUID] | None,
        leaving: uuid.UUID | None,
    ) -> list[uuid.UUID]:
        """Execution moves the runs, each read as a write (403 to a viewer of its project, D425): 422 for a run of a
        project outside ``within`` or, with ``leaving``, a run that is not in that plan."""
        if not runs:
            return []
        if self._d.runs is None:
            raise ValidationFailed("Runs cannot join a plan here.", errors=[("/runs", "unavailable")])
        moved = await self._d.runs.move_runs_to_plan(
            principal, runs, plan_id, reason=why, within=within, leaving=leaving
        )
        return list(moved)

    async def _projects_of(self, principal: Principal, plan: Plan) -> frozenset[uuid.UUID]:
        """The projects whose runs a plan holds: its own, or its initiative's member projects."""
        if plan.project_id is not None:
            return frozenset({plan.project_id})
        if plan.initiative_id is None:
            return frozenset()
        access = (await self._d.portfolio.initiatives(principal)).get(plan.initiative_id)
        return access.project_ids if access is not None else frozenset()

    async def _reason_text(self, principal: Principal, reason: str) -> TextField:
        return await self._d.plan_service.text(principal, "reason", reason)

    # -- settings ------------------------------------------------------------------------------------------------

    async def update_settings(
        self,
        principal: Principal,
        ref: str,
        *,
        owner: uuid.UUID | Unset = UNSET,
        open_to_take: bool | Unset = UNSET,
        default_accountable: uuid.UUID | Unset | None = UNSET,
        milestone: uuid.UUID | Unset | None = UNSET,
        reason: str | None = None,
        based_on: int | None = None,
    ) -> PlanView:
        """``updatePlanSettings``: its own version; a new owner needs a reason and a person (never an agent), and
        must be someone who may see the plan (R26.8)."""
        plan = await self._d.plan_service.resolve_plan(principal.org_id, ref)
        await self._require_manager(principal, plan, how=f"baton plan set {plan.human_id}")
        if isinstance(owner, uuid.UUID) and owner != plan.owner_member_id:
            if channel_of(principal) is Channel.AGENT:
                raise PersonRequired(
                    "An agent never changes a plan's owner; your person makes this change.",
                    console_path=f"/plans/{plan.human_id}",
                    command=f"baton plan set {plan.human_id} --owner <member>",
                )
            await self._require_worker(principal, plan, owner, "/owner")
        if isinstance(default_accountable, uuid.UUID):
            await self._require_worker(principal, plan, default_accountable, "/default_accountable")
        if isinstance(milestone, uuid.UUID):
            if plan.project_id is None:
                raise ValidationFailed("A milestone belongs to a project.", errors=[("/milestone", "no project")])
            await self._d.portfolio.require_milestone(principal, milestone, project_id=plan.project_id)
        why = await self._reason_text(principal, reason.strip()) if reason and reason.strip() else None
        stored = plan.settings_version
        events = plan.change_settings(
            based_on=based_on if based_on is not None else stored,
            owner=owner,
            open_to_take=open_to_take,
            default_accountable=default_accountable,
            milestone=milestone,
            reason=why,
        )
        if events:
            await self._d.plans.save_settings(plan, based_on_settings=stored)
            await self._d.plan_service.record(principal, plan, events)
        return await self._d.plan_service.view(principal, plan)

    async def _require_worker(self, principal: Principal, plan: Plan, member: uuid.UUID, pointer: str) -> None:
        """A plan's owner and its default accountable decide about its work, so they may work in its project: a
        contributor or more, never a viewer; the assignment rule's 422 names the person (ADR 0048)."""
        known = await self._d.directory.members(principal.org_id, [member])
        if plan.project_id is None:
            if member not in known or known[member].former:
                raise ValidationFailed("No such active member.", errors=[(pointer, "unknown member")])
            return
        workers = await self._d.portfolio.members_with_role(
            principal.org_id, plan.project_id, ProjectRole.CONTRIBUTOR, among=[member]
        )
        summary = known.get(member)
        require_may_work(
            pointer,
            Candidate(
                Holder.person(member),
                may_work=member in workers,
                person_ref=member_ref(member, summary.display_name, summary) if summary is not None else None,
            ),
        )

    # -- supersede ----------------------------------------------------------------------------------------------

    async def supersede(self, principal: Principal, ref: str, *, by: str, reason: str) -> PlanView:
        """``supersedePlan``: the open items and the runs still in flight move to the superseding plan with the
        reason (R26.9); the plan becomes terminal. The rights come first (``PlanService.require_supersede``), then
        the successor's scope: an open item or a run in flight it may not hold, as ``addPlanWork`` decides, answers
        422 naming each at ``/by``, and nothing moves (D494)."""
        plan = await self._d.plan_service.resolve_plan(principal.org_id, ref)
        successor = await self._d.plan_service.resolve_plan(principal.org_id, by)
        await self._d.plan_service.require_supersede(principal, plan, successor)
        moved_items: list[uuid.UUID] = []
        moved_runs: list[uuid.UUID] = []
        if plan.holds_work and successor.holds_work and successor.id != plan.id:
            items = [item for item in await self.plan_items(principal, plan) if item.state.open]
            steps, _ = await self.plan_steps(principal, plan)
            project_of = {step.run_id: step.project_id for step in steps if step.state in OPEN_STEP_STATES}
            in_flight = sorted(project_of, key=str)
            within = await self._projects_of(principal, successor)
            outside = [_other_scope(item.human_id) for item in items if not _of_scope(successor, item)]
            outside += [_other_scope(encode("run", run)) for run in in_flight if project_of[run] not in within]
            if outside:
                raise ValidationFailed("Only work of the successor's own scope moves to it.", errors=outside)
            why = await self._reason_text(principal, reason)
            for item in items:
                item.plan_id = successor.id
                await self._d.items.save(item, based_on=item.version)
                moved_items.append(item.id)
            moved_runs = await self._move_runs(principal, in_flight, successor.id, why, within=within, leaving=plan.id)
        return await self._d.plan_service.supersede_plan(
            principal, ref, by=by, reason=reason, moved_items=tuple(moved_items), moved_runs=tuple(moved_runs)
        )


def _of_scope(plan: Plan, item: WorkItem) -> bool:
    """A plan holds only items of its own project, or items linked to its own initiative (addPlanWork's rule)."""
    return (plan.project_id is not None and item.project_id == plan.project_id) or (
        plan.initiative_id is not None and item.initiative_id == plan.initiative_id
    )


def _other_scope(ref: str) -> tuple[str, str]:
    """supersedePlan's 422 names each item or run its successor may not hold, at the successor it names."""
    return ("/by", f"other scope: {ref}")


def _stp(step_id: uuid.UUID) -> str:
    return encode("stp", step_id)


def _cursor(unit: Unit) -> Cursor:
    return Cursor((None,), unit.id)


def _after(units: list[Unit], page: PageRequest) -> list[Unit]:
    if page.after is None or page.after.id is None:
        return units[: page.limit + 1]
    ids = [unit.id for unit in units]
    start = ids.index(page.after.id) + 1 if page.after.id in ids else len(units)
    return units[start : start + page.limit + 1]


__all__ = ["PersonLoad", "PlanWorkDeps", "PlanWorkService", "PlanWorkView", "Unit", "item_unit", "order_units"]
