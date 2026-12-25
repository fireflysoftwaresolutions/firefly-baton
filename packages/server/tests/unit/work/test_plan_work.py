"""A plan holds its work (ADR 0044 decision 1, R26.8 to R26.10): Who does what in rank order with the totals, adding
work moves it out of another plan, the rights to change a plan's work, versioned settings that leave the body and
its approval alone, and the open work a superseded plan hands to its successor."""

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Sequence

import pytest

from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import AsOf
from baton_server.portfolio.application.services import ProjectRegistration
from baton_server.portfolio.domain.projects import ProjectChanges
from baton_server.shared.kernel.assignment import Assignment, Holder
from baton_server.shared.kernel.errors import Forbidden, NotFound, PersonRequired, ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.bodies import WorkBodies
from baton_server.work.application.plan_work import PlanWorkDeps, PlanWorkService
from baton_server.work.application.plans import PlanDeps, PlanService
from baton_server.work.application.services import ItemUpdate
from baton_server.work.domain.plans import PlanKind, PlanState
from packages.server.tests.unit.work.fakes import RecordingPlanApprovals
from packages.server.tests.unit.work.test_work_services import (
    ANA,
    BEN,
    CARL,
    CARL_IN_PROJECT,
    ORG,
    OTHER_TEAM,
    Harness,
    principal,
)
from packages.server.tests.web.support import FakeReferences, schema_named, validate

DANA = CARL_IN_PROJECT
START = dt.datetime(2026, 12, 1, 9, 3, tzinfo=dt.UTC)  # journal position 3 of the positions fake
WHY = "the export belongs with the Q1 close"
BODY = "# Plan\n\n## R1 Export\n\nThe export streams rows.\n"
AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000001")
AGENT_SESSION_KIND = "session"  # the kind of token an agent's session holds, not a secret


class Plans:
    def __init__(self, harness: Harness) -> None:
        self.harness = harness
        self.service = PlanService(
            PlanDeps(
                plans=harness.plans,
                search=harness.search,
                portfolio=harness.portfolio_api,
                directory=harness.directory,
                journal=harness.journal,
                clock=harness.clock,
                inbox=harness.inbox,
                approvals=RecordingPlanApprovals(),
            )
        )
        self.work = PlanWorkService(
            PlanWorkDeps(
                plans=harness.plans,
                items=harness.items,
                work=harness.service,
                plan_service=self.service,
                portfolio=harness.portfolio_api,
                directory=harness.directory,
                load=harness.load,
                inbox=harness.inbox,
            )
        )

    async def plan(self, by: uuid.UUID = ANA, title: str = "Q1 close") -> str:
        view = await self.service.create_plan(
            principal(by), kind="plan", title=title, body=BODY, project_id=self.harness.project
        )
        return view.plan.human_id


def _agent(member: uuid.UUID) -> Principal:
    """The member's agent, acting through a session token (an agent's token: deny by default, R46.7)."""
    return dataclasses.replace(principal(member), agent_id=AGENT, token_kind=AGENT_SESSION_KIND)


@pytest.fixture
async def plans() -> Plans:
    harness = Harness()
    await harness.setup()
    return Plans(harness)


async def test_who_does_what_lists_the_plans_items_in_rank_order_with_the_totals(plans: Plans) -> None:
    plan = await plans.plan()
    first = await plans.harness.new("Interview five distributors", by=ANA)
    second = await plans.harness.new("Draft the pricing section", by=ANA, assignee_member_id=BEN)
    await plans.work.add_work(principal(ANA), plan, items=[first, second], runs=[], reason=WHY)
    found = await plans.work.work(principal(BEN), plan, limit=None, cursor=None)
    assert [unit.item.item.human_id for unit in found.units.items if unit.item] == [first, second]
    assert (found.unassigned, found.by_state, found.owner_active) == (1, {"ready": 2}, True)
    assert [(load.member_id, load.open, load.capacity) for load in found.load] == [(BEN, 1, 5)]


async def test_adding_an_item_of_another_plan_moves_it_and_names_where_it_came_from(plans: Plans) -> None:
    old, new = await plans.plan(title="Old close"), await plans.plan(title="Q1 close")
    item = await plans.harness.new(by=ANA)
    await plans.work.add_work(principal(ANA), old, items=[item], runs=[], reason=WHY)
    await plans.work.add_work(principal(ANA), new, items=[item], runs=[], reason=WHY)
    [first, moved] = plans.harness.entries("plan.work_added")
    stored = (await plans.harness.service.item(principal(ANA), item)).item
    old_plan = await plans.harness.plans.get_by_human_id(stored.org_id, old)
    assert old_plan is not None
    assert moved.payload["moved_from"] == [{"item": str(stored.id), "plan": str(old_plan.id)}]
    assert first.payload["moved_from"] == []
    new_plan = await plans.harness.plans.get_by_human_id(ORG, new)
    assert new_plan is not None
    assert stored.plan_id == new_plan.id
    removed = await plans.work.remove_work(principal(ANA), new, items=[item], runs=[], reason=WHY)
    assert removed.units.items == []
    assert (await plans.harness.service.item(principal(ANA), item)).item.plan_id is None


async def test_only_the_owner_a_maintainer_or_an_admin_changes_a_plans_work_and_with_a_reason(plans: Plans) -> None:
    """AC-289 (in part: 403 names, approval kept, journal): Only the owner or a maintainer changes a plan's work."""
    plan = await plans.plan(by=ANA)
    item = await plans.harness.new(by=BEN)
    with pytest.raises(Forbidden):
        await plans.work.add_work(principal(BEN), plan, items=[item], runs=[], reason=WHY)
    with pytest.raises(PersonRequired):
        await plans.work.add_work(_agent(DANA), plan, items=[item], runs=[], reason=WHY)
    with pytest.raises(ValidationFailed) as short:
        await plans.work.add_work(principal(ANA), plan, items=[item], runs=[], reason="too short")
    assert short.value.slug is ProblemType.REASON_REQUIRED
    own = await plans.plan(by=BEN, title="Ben's plan")
    added = await plans.work.add_work(_agent(BEN), own, items=[item], runs=[], reason=WHY)
    assert [unit.item.item.human_id for unit in added.units.items if unit.item] == [item]


async def test_a_new_run_joins_a_plan_of_its_own_project_by_the_owner_a_maintainer_or_an_admin(plans: Plans) -> None:
    plan = await plans.plan(by=ANA)
    stored = await plans.harness.plans.get_by_human_id(ORG, plan)
    assert stored is not None
    project = plans.harness.project
    assert await plans.work.admit_run(principal(ANA), plan, project) == stored.id
    with pytest.raises(Forbidden):
        await plans.work.admit_run(principal(BEN), plan, project)
    for ref, scope in ((plan, uuid.UUID(int=7)), ("P-ii8hy6i0cnzb", project)):
        with pytest.raises(ValidationFailed) as refused:
            await plans.work.admit_run(principal(ANA), ref, scope)
        assert refused.value.extensions["errors"] == [{"pointer": "/plan", "message": "unknown plan"}]


async def test_a_run_of_an_item_belongs_to_the_items_plan_only_where_the_plan_may_hold_it(plans: Plans) -> None:
    """R28.11: a run started for an item of Ana's plan belongs to the plan with no right of its managers, so Ben's
    run joins it; it joins none when the run is of another project than the plan's, when the plan holds no work, or
    when it was superseded, as admit_run refuses those."""
    plan = await plans.plan(by=ANA)
    item = await plans.harness.new(by=ANA)
    await plans.work.add_work(principal(ANA), plan, items=[item], runs=[], reason=WHY)
    stored = await plans.harness.plans.get_by_human_id(ORG, plan)
    assert stored is not None
    item_id, project = plans.harness.items.stored(item).id, plans.harness.project

    joined = await plans.work.item_run_plan(principal(BEN), item_id, project)
    elsewhere = await plans.work.item_run_plan(principal(BEN), item_id, uuid.UUID(int=7))
    plans.harness.plans.rows[stored.id].kind = PlanKind.DOC
    no_work = await plans.work.item_run_plan(principal(BEN), item_id, project)
    plans.harness.plans.rows[stored.id].kind = PlanKind.PLAN
    plans.harness.plans.rows[stored.id].state = PlanState.SUPERSEDED
    superseded = await plans.work.item_run_plan(principal(BEN), item_id, project)
    loose = await plans.work.item_run_plan(
        principal(BEN), plans.harness.items.stored(await plans.harness.new()).id, project
    )

    assert (joined, elsewhere, no_work, superseded, loose) == (stored.id, None, None, None, None)


async def test_settings_have_their_own_version_and_keep_the_body_and_its_approval(plans: Plans) -> None:
    plan_ref = await plans.plan(by=ANA)
    before = (await plans.service.plan(principal(ANA), plan_ref)).plan
    view = await plans.work.update_settings(principal(ANA), plan_ref, open_to_take=True, based_on=1)
    assert (view.plan.settings_version, view.plan.version, view.plan.open_to_take) == (2, before.version, True)
    with pytest.raises(ValidationFailed) as unexplained:
        await plans.work.update_settings(principal(ANA), plan_ref, owner=BEN, based_on=2)
    assert unexplained.value.slug is ProblemType.REASON_REQUIRED
    with pytest.raises(PersonRequired):
        await plans.work.update_settings(_agent(ANA), plan_ref, owner=BEN, reason=WHY, based_on=2)
    moved = await plans.work.update_settings(principal(ANA), plan_ref, owner=BEN, reason=WHY, based_on=2)
    assert moved.plan.owner_member_id == BEN
    assert [e.payload["to"] for e in plans.harness.entries("plan.owner_changed")] == [str(BEN)]


async def test_a_viewer_of_the_project_is_neither_a_plans_owner_nor_its_default_accountable(plans: Plans) -> None:
    plan_ref = await plans.plan(by=ANA)
    harness = plans.harness
    await harness.portfolio.put_grant(principal(ANA), harness.project, CARL, role="viewer", reason=WHY)
    with pytest.raises(ValidationFailed) as accountable:
        await plans.work.update_settings(principal(ANA), plan_ref, default_accountable=CARL, based_on=1)
    # The 422 names the person, as the assignment rule does for an item's or a step's accountable (ADR 0048).
    assert accountable.value.extensions["errors"] == [
        {"pointer": "/default_accountable", "message": "may not work here"}
    ]
    assert accountable.value.extensions["person"]["display_name"] == "Carl"
    with pytest.raises(ValidationFailed) as owner:
        await plans.work.update_settings(principal(ANA), plan_ref, owner=CARL, reason=WHY, based_on=1)
    assert owner.value.extensions["errors"][0]["pointer"] == "/owner"
    assert owner.value.extensions["person"]["display_name"] == "Carl"
    view = await plans.service.plan(principal(ANA), plan_ref)
    assert (view.plan.default_accountable_member_id, view.plan.owner_member_id) == (None, ANA)


async def test_a_superseded_plan_hands_its_open_items_to_its_successor(plans: Plans) -> None:
    old, new = await plans.plan(title="Old close"), await plans.plan(title="Q1 close")
    open_item = await plans.harness.new("Interview five distributors", by=ANA)
    await plans.work.add_work(principal(ANA), old, items=[open_item], runs=[], reason=WHY)
    await plans.harness.service.update_item(
        principal(ANA), open_item, ItemUpdate(priority="high"), based_on=1, reason=None
    )
    await plans.work.supersede(principal(ANA), old, by=new, reason="replaced by the Q1 close plan")
    successor = await plans.harness.plans.get_by_human_id(ORG, new)
    assert successor is not None
    assert (await plans.harness.service.item(principal(ANA), open_item)).item.plan_id == successor.id
    [superseded] = plans.harness.entries("plan.superseded")
    item_id = (await plans.harness.service.item(principal(ANA), open_item)).item.id
    assert superseded.payload["moved_items"] == [str(item_id)]


async def test_superseding_needs_write_on_the_successor_and_moves_nothing_for_its_viewer(plans: Plans) -> None:
    harness = plans.harness
    old = await plans.plan(title="Old close")
    open_item = await harness.new("Interview five distributors", by=ANA)
    await plans.work.add_work(principal(ANA), old, items=[open_item], runs=[], reason=WHY)
    web = await harness.portfolio.register_project(
        principal(CARL), ProjectRegistration(key="acme/web", name="Web", team_id=OTHER_TEAM, visibility="organization")
    )
    viewed = await plans.service.create_plan(
        principal(CARL), kind="plan", title="Checkout copy", body=BODY, project_id=web.project.id
    )
    with pytest.raises(Forbidden) as refused:
        await plans.work.supersede(principal(ANA), old, by=viewed.plan.human_id, reason="the web team takes it over")
    assert refused.value.extensions["role"] == "viewer"
    stored = await harness.plans.get_by_human_id(ORG, old)
    assert stored is not None
    assert (await harness.service.item(principal(ANA), open_item)).item.plan_id == stored.id
    assert (stored.state, harness.entries("plan.superseded")) == (PlanState.DRAFT, [])


async def test_a_new_plan_starts_open_to_take_when_its_project_says_so(plans: Plans) -> None:
    closed = await plans.service.plan(principal(ANA), await plans.plan(title="Q1 close"))
    await plans.harness.portfolio.update_project(
        principal(ANA), plans.harness.project, ProjectChanges(open_to_take_default=True), based_on=1
    )
    opened = await plans.service.plan(principal(ANA), await plans.plan(title="Q2 close"))
    assert (closed.plan.open_to_take, opened.plan.open_to_take) == (False, True)


async def test_who_does_what_as_of_a_moment_answers_the_plan_as_it_was_then(plans: Plans) -> None:
    harness = plans.harness
    plan = await plans.plan()
    first = await harness.new("Interview five distributors", by=ANA)
    await plans.work.add_work(principal(ANA), plan, items=[first], runs=[], reason=WHY)
    harness.history.take(3)
    harness.inbox.keep(3)
    second = await harness.new("Draft the pricing section", by=ANA, assignee_member_id=BEN)
    await plans.work.add_work(principal(ANA), plan, items=[second], runs=[], reason=WHY)
    await harness.service.take_item(principal(DANA), first, for_person=True, note=None, based_on=None)
    moment = AsOf(3, START, 9)
    then = await plans.work.work(principal(BEN), plan, limit=None, cursor=None, moment=moment)
    now = await plans.work.work(principal(BEN), plan, limit=None, cursor=None)
    assert [unit.item.item.human_id for unit in then.units.items if unit.item] == [first]
    assert (then.take_requests_waiting, now.take_requests_waiting) == (0, 1)
    assert [unit.item.item.human_id for unit in now.units.items if unit.item] == [first, second]
    later = await plans.plan(title="Q2 close")
    with pytest.raises(NotFound) as unknown:
        await plans.work.work(principal(BEN), later, limit=None, cursor=None, moment=moment)
    assert unknown.value.extensions["did_not_exist_as_of"] == "2026-12-01T09:03:00.000000Z"


@dataclasses.dataclass(frozen=True)
class _Step:
    """A step of one of the plan's runs, as execution's ``PlanStep`` answers it."""

    run_id: uuid.UUID
    item_id: uuid.UUID | None
    step_id: uuid.UUID
    number: int
    name: str
    state: str = "pending"
    kind_of_work: str | None = None
    estimate_minutes: int | None = None
    version: int = 1
    responsible: None = None
    accountable: uuid.UUID | None = None
    consulted: frozenset[Holder] = frozenset()
    informed: frozenset[Holder] = frozenset()
    project_id: uuid.UUID | None = None


@dataclasses.dataclass(frozen=True)
class _RunWork:
    steps: tuple[_Step, ...]
    run_ids: tuple[uuid.UUID, ...]


class _PlanRuns:
    def __init__(self, *steps: _Step) -> None:
        self.found = _RunWork(steps, tuple(dict.fromkeys(step.run_id for step in steps)))

    async def plan_steps(self, principal: Principal, plan_id: uuid.UUID, *, moment: AsOf | None = None) -> _RunWork:
        return self.found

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
        raise AssertionError("reading who does what never moves a run")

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
        raise AssertionError("reading who does what never assigns a step")


async def test_who_does_what_answers_each_steps_number_in_its_run_and_none_for_an_item(plans: Plans) -> None:
    plan = await plans.plan()
    item = await plans.harness.new("Interview five distributors", by=ANA)
    await plans.work.add_work(principal(ANA), plan, items=[item], runs=[], reason=WHY)
    run = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a001")
    steps = (
        _Step(run, None, uuid.UUID(int=31), 1, "Draft the survey", project_id=plans.harness.project),
        _Step(run, None, uuid.UUID(int=32), 2, "Review the survey", project_id=plans.harness.project),
    )
    harness = plans.harness
    work = PlanWorkService(
        PlanWorkDeps(
            plans=harness.plans,
            items=harness.items,
            work=harness.service,
            plan_service=plans.service,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            runs=_PlanRuns(*steps),
            load=harness.load,
            inbox=harness.inbox,
        )
    )
    found = await work.work(principal(ANA), plan, limit=None, cursor=None)
    references = FakeReferences()
    references.person(ANA, "Ana")
    bodies = WorkBodies(references, plans.harness.items)
    body = await bodies.plan_work(ORG, found)
    validate(body, schema_named("PlanWork"))
    assert [(unit["kind"], unit["title"], unit["number"]) for unit in body["units"]] == [
        ("item", "Interview five distributors", None),
        ("step", "Draft the survey", 1),
        ("step", "Review the survey", 2),
    ]
