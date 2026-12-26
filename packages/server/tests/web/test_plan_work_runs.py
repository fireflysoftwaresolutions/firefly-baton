"""A plan's runs over HTTP (D425, R26.9): addPlanWork, removePlanWork and supersedePlan move runs through execution's
API, which reads each run as a write. The manager of an initiative's plan moves no run of a member project they only
view (403), the plan holds only runs of its initiative's member projects (422), and a run leaves only the plan it is
in (422). Superseding needs write on the successor (403 to its viewer, 404 when hidden, 409 when its project is
archived) and moves only work of the
successor's own scope (422 naming the rest); a refused supersede moves nothing (D494).

Work runs on the unit suite's in-memory ports, and execution's real API on its own in-memory world, joined by the
``ExecutionPlanRuns`` binding as the application joins them. The EU fee launch is the initiative: Ana leads the
payments team's project, only views the web team's, and leads a ledger project outside the initiative. Every answer is
checked against contracts/openapi.yaml."""

import dataclasses
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.execution.application.api import ExecutionApi
from baton_server.execution.domain.work import ProgressRun, Step
from baton_server.journal.application.api import Journal
from baton_server.portfolio.application.services import ProjectRegistration
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import OrgRole, ProjectRole
from baton_server.shared.kernel.references import References
from baton_server.shared.web.as_of import StateReads
from baton_server.work.adapters.web.controller import WorkController
from baton_server.work.application.bindings import ExecutionPlanRuns
from baton_server.work.application.board import BoardDeps, BoardService, MyWorkDeps, MyWorkService
from baton_server.work.application.bodies import WorkBodies
from baton_server.work.application.distribution import DistributionDeps, DistributionService
from baton_server.work.application.plan_work import PlanWorkDeps, PlanWorkService
from baton_server.work.application.plans import PlanDeps, PlanService
from baton_server.work.application.ports import ItemProgress, WorkItemRepository
from baton_server.work.application.services import NewItem, WorkService
from baton_server.work.domain.plans import Plan
from packages.server.tests.unit.execution.world import World
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.unit.work.fakes import (
    FakeItemProgress,
    MemoryPositions,
    MemoryUnits,
    RecordingPlanApprovals,
    RecordingTakes,
)
from packages.server.tests.unit.work.test_work_services import (
    ANA,
    BEN,
    CARL,
    ORG,
    OTHER_TEAM,
    TEAM,
    Harness,
    principal,
)
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client
from packages.server.tests.web.test_work import CALLERS, HANDLERS

BODY = "# Plan\n\n## R1 Benchmarks\n\nDesk research on EU card fees, then the brief.\n"
WHY = "the fee benchmarks belong with the EU fee launch"


class _Execution:
    """The ``Provider[ExecutionApi]`` the binding looks execution up through, over the execution world's API."""

    def __init__(self, api: ExecutionApi) -> None:
        self._api = api

    def get(self) -> ExecutionApi:
        return self._api


@dataclass
class Plans:
    """Work's plan services, with execution's runs behind the binding, and the beans a web client overrides."""

    plans: PlanService
    plan_work: PlanWorkService
    distribution: DistributionService
    overrides: dict[type, Any]


def plan_services(harness: Harness, world: World) -> Plans:
    runs = ExecutionPlanRuns(_Execution(world.api))  # pyright: ignore[reportArgumentType]
    plans = PlanService(
        PlanDeps(
            plans=harness.plans,
            search=harness.search,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            journal=harness.journal,
            clock=harness.clock,
            inbox=RecordingTakes({"ben": BEN}),
            approvals=RecordingPlanApprovals(),
        )
    )
    plan_work = PlanWorkService(
        PlanWorkDeps(
            plans=harness.plans,
            items=harness.items,
            work=harness.service,
            plan_service=plans,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            runs=runs,
            load=harness.load,
            inbox=harness.inbox,
        )
    )
    distribution = DistributionService(
        DistributionDeps(
            plans=plans,
            plan_work=plan_work,
            work=harness.service,
            items=harness.items,
            assignments=harness.assignments,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            journal=Journal(harness.memory, harness.clock, positions=MemoryPositions()),
            runs=runs,
            load=harness.load,
        )
    )
    board = BoardService(
        BoardDeps(
            items=harness.items,
            work=harness.service,
            plans=plans,
            assignments=harness.assignments,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            clock=harness.clock,
            limits=harness.board_limits,
            load=harness.load,
            locks=harness.board_limits,
            requesters=harness.inbox,
        )
    )
    my_work = MyWorkService(
        MyWorkDeps(
            work=harness.service,
            plans=plans,
            plan_rows=harness.plans,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            units=MemoryUnits(harness.items, {"task": "Task"}),
            inbox=harness.inbox,
        )
    )
    references = FakeReferences()
    for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARL, "Carl")):
        references.person(member, name)
    overrides: dict[type, Any] = {
        WorkService: harness.service,
        MyWorkService: my_work,
        PlanService: plans,
        PlanWorkService: plan_work,
        DistributionService: distribution,
        BoardService: board,
        StateReads: StateReads(Journal(harness.memory, harness.clock, positions=MemoryPositions())),
        WorkItemRepository: harness.items,
        References: references,
        DatabaseClock: harness.clock,
        ItemProgress: FakeItemProgress(),
    }
    return Plans(plans, plan_work, distribution, overrides)


@dataclass
class Launch:
    """The EU fee launch: its initiative's plan, and the three projects Ana's role differs in."""

    harness: Harness
    world: World
    services: Plans
    initiative: uuid.UUID
    plan: str
    plan_id: uuid.UUID
    worked: uuid.UUID
    viewed: uuid.UUID
    outside: uuid.UUID

    def run(self, project: uuid.UUID, plan: uuid.UUID | None = None, *, owner: uuid.UUID = BEN) -> ProgressRun:
        """``owner``'s run of ``project`` with one pending step, in ``plan``."""
        run, _ = ProgressRun.start(
            org_id=ORG,
            run_id=uuid.uuid4(),
            session_id=uuid.uuid4(),
            owner_member_id=owner,
            goal=TextField("goal", "Benchmark EU card fees"),
            now=START,
            steps=(Step(uuid.uuid4(), 1, "Collect the fee schedules"),),
            project_id=project,
        )
        run.plan_id = plan
        self.world.state.runs[run.id] = run
        return run

    async def initiative_plan(self, title: str) -> Plan:
        return await plan_of(self.services, self.initiative, title)


async def plan_of(services: Plans, initiative: uuid.UUID, title: str) -> Plan:
    """Ana's plan of the initiative."""
    view = await services.plans.create_plan(
        principal(ANA), kind="plan", title=title, body=BODY, initiative_id=initiative
    )
    return view.plan


async def eu_fee_launch() -> Launch:
    harness = Harness()
    await harness.setup()
    worked = harness.project
    viewed = (
        await harness.portfolio.register_project(
            principal(CARL),
            ProjectRegistration(key="acme/web", name="Web", team_id=OTHER_TEAM, visibility="organization"),
        )
    ).project.id
    outside = (
        await harness.portfolio.register_project(
            principal(ANA),
            ProjectRegistration(key="acme/ledger", name="Ledger", team_id=TEAM, visibility="organization"),
        )
    ).project.id
    roles = await harness.portfolio_api.roles(principal(ANA))
    assert (roles[worked], roles[viewed], roles[outside]) == (
        ProjectRole.MAINTAINER,
        ProjectRole.VIEWER,
        ProjectRole.MAINTAINER,
    )
    admin = dataclasses.replace(principal(CARL), org_role=OrgRole.ADMIN)  # who sets the initiative up
    initiative = await harness.portfolio.create_initiative(
        admin, slug="eu-fee-launch", name="EU fee launch", project_ids=[worked, viewed]
    )
    world = World()
    world.projects.also_visible |= {worked, viewed, outside}
    world.projects.viewers_in[viewed] = {ANA}  # as the portfolio answers: Ana only views the web team's project
    services = plan_services(harness, world)
    plan = await plan_of(services, initiative.initiative.id, "EU fee launch")
    return Launch(harness, world, services, initiative.initiative.id, plan.human_id, plan.id, worked, viewed, outside)


@pytest.fixture
async def launch() -> Launch:
    return await eu_fee_launch()


@pytest.fixture
async def client(launch: Launch) -> AsyncIterator[PyFlyTestClient]:
    async with web_client(
        WorkController, WorkBodies, *HANDLERS, callers=CALLERS, overrides=launch.services.overrides
    ) as started:
        yield started


def runs(*found: ProgressRun) -> list[str]:
    return [encode("run", run.id) for run in found]


# AC-289: a run joins a plan's work as its items do; the items are in tests/unit/work/test_plan_criteria.py.
def test_a_plans_manager_moves_no_run_of_a_member_project_they_only_view_in_or_out(
    client: PyFlyTestClient, launch: Launch
) -> None:
    viewed = launch.run(launch.viewed)
    worked = launch.run(launch.worked)
    planned = launch.run(launch.viewed, launch.plan_id)

    adding = client.post(
        f"/v1/plans/{launch.plan}/work", headers=bearer("ana"), json={"runs": runs(viewed), "reason": WHY}
    )
    removing = client.post(
        f"/v1/plans/{launch.plan}/work:remove", headers=bearer("ana"), json={"runs": runs(planned), "reason": WHY}
    )

    assert answer(adding, "addPlanWork", 403)["role"] == "viewer"
    assert answer(removing, "removePlanWork", 403)["role"] == "viewer"
    assert (viewed.plan_id, planned.plan_id) == (None, launch.plan_id)
    added = client.post(
        f"/v1/plans/{launch.plan}/work", headers=bearer("ana"), json={"runs": runs(worked), "reason": WHY}
    )
    assert encode("run", worked.id) in answer(added, "addPlanWork", 200)["runs"]
    assert worked.plan_id == launch.plan_id


def test_a_plan_holds_only_runs_of_its_member_projects_and_a_run_leaves_only_its_own_plan(
    client: PyFlyTestClient, launch: Launch
) -> None:
    worked = launch.run(launch.worked)
    outside = launch.run(launch.outside)
    elsewhere = launch.run(launch.worked, uuid.uuid4())

    joining = client.post(
        f"/v1/plans/{launch.plan}/work", headers=bearer("ana"), json={"runs": runs(worked, outside), "reason": WHY}
    )
    leaving = client.post(
        f"/v1/plans/{launch.plan}/work:remove", headers=bearer("ana"), json={"runs": runs(elsewhere), "reason": WHY}
    )

    [_, other], [away] = runs(worked, outside), runs(elsewhere)
    assert answer(joining, "addPlanWork", 422)["errors"] == [{"pointer": "/runs/1", "message": f"other scope: {other}"}]
    assert answer(leaving, "removePlanWork", 422)["errors"] == [
        {"pointer": "/runs/0", "message": f"not in the plan: {away}"}
    ]
    assert (worked.plan_id, outside.plan_id) == (None, None)
    assert elsewhere.plan_id not in (None, launch.plan_id)


async def test_superseding_a_plan_moves_no_run_in_flight_of_a_member_project_its_manager_only_views(
    client: PyFlyTestClient, launch: Launch
) -> None:
    in_flight = launch.run(launch.viewed, launch.plan_id)
    successor = await launch.initiative_plan("EU fee launch, second wave")

    superseding = client.post(
        f"/v1/plans/{launch.plan}:supersede",
        headers=bearer("ana"),
        json={"by": successor.human_id, "reason": "the second wave takes over the open benchmarks"},
    )

    assert answer(superseding, "supersedePlan", 403)["role"] == "viewer"
    assert in_flight.plan_id == launch.plan_id


@dataclass
class HeldWork:
    """The open work of the EU fee launch's plan: a payments item linked to the initiative, an item of the initiative
    alone, and a payments run in flight."""

    linked: str
    initiative_only: str
    run: ProgressRun


async def held_work(launch: Launch) -> HeldWork:
    work = launch.harness.service
    linked = await work.create_item(
        principal(ANA),
        NewItem(type="task", title="Benchmark EU card fees", project_id=launch.worked, initiative_id=launch.initiative),
    )
    alone = await work.create_item(
        principal(ANA), NewItem(type="task", title="Write the launch brief", initiative_id=launch.initiative)
    )
    items = [linked.item.human_id, alone.item.human_id]
    await launch.services.plan_work.add_work(principal(ANA), launch.plan, items=items, runs=[], reason=WHY)
    return HeldWork(linked.item.human_id, alone.item.human_id, launch.run(launch.worked, launch.plan_id))


async def plan_ids(launch: Launch, *items: str) -> list[uuid.UUID | None]:
    return [(await launch.harness.service.item(principal(ANA), item)).item.plan_id for item in items]


async def project_plan(launch: Launch, project: uuid.UUID, by: uuid.UUID, title: str) -> Plan:
    view = await launch.services.plans.create_plan(
        principal(by), kind="plan", title=title, body=BODY, project_id=project
    )
    return view.plan


async def state_of(launch: Launch, plan_id: uuid.UUID) -> str | None:
    plan = await launch.harness.plans.get(ORG, plan_id)
    assert plan is not None
    return plan.state.value if plan.state is not None else None


async def test_superseding_into_a_plan_its_caller_only_views_answers_403_and_moves_nothing(
    client: PyFlyTestClient, launch: Launch
) -> None:
    held = await held_work(launch)
    successor = await project_plan(launch, launch.viewed, CARL, "Web checkout, EU fees")

    superseding = client.post(
        f"/v1/plans/{launch.plan}:supersede",
        headers=bearer("ana"),
        json={"by": successor.human_id, "reason": "the web team takes over the fee benchmarks"},
    )

    assert answer(superseding, "supersedePlan", 403)["role"] == "viewer"
    assert await plan_ids(launch, held.linked, held.initiative_only) == [launch.plan_id, launch.plan_id]
    assert held.run.plan_id == launch.plan_id
    assert await state_of(launch, launch.plan_id) == "draft"


async def test_superseding_into_a_plan_its_caller_cannot_see_answers_404_and_moves_nothing(
    client: PyFlyTestClient, launch: Launch
) -> None:
    held = await held_work(launch)
    hidden = (
        await launch.harness.portfolio.register_project(
            principal(CARL),
            ProjectRegistration(key="acme/brand", name="Brand", team_id=OTHER_TEAM, visibility="team"),
        )
    ).project.id
    successor = await project_plan(launch, hidden, CARL, "Brand refresh")

    superseding = client.post(
        f"/v1/plans/{launch.plan}:supersede",
        headers=bearer("ana"),
        json={"by": successor.human_id, "reason": "the brand refresh takes over the fee benchmarks"},
    )

    assert answer(superseding, "supersedePlan", 404)["type"].endswith("/not-found")
    assert await plan_ids(launch, held.linked, held.initiative_only) == [launch.plan_id, launch.plan_id]
    assert held.run.plan_id == launch.plan_id
    assert await state_of(launch, launch.plan_id) == "draft"


async def test_superseding_into_a_plan_of_an_archived_project_answers_409_and_moves_nothing(
    client: PyFlyTestClient, launch: Launch
) -> None:
    held = await held_work(launch)
    successor = await project_plan(launch, launch.outside, ANA, "Ledger close, EU fees")
    await launch.harness.portfolio.archive_project(
        principal(ANA), launch.outside, reason="the ledger moved to the new accounting system"
    )

    superseding = client.post(
        f"/v1/plans/{launch.plan}:supersede",
        headers=bearer("ana"),
        json={"by": successor.human_id, "reason": "the ledger close takes over the fee benchmarks"},
    )

    assert answer(superseding, "supersedePlan", 409)["slug"] == "archived-project"
    assert await plan_ids(launch, held.linked, held.initiative_only) == [launch.plan_id, launch.plan_id]
    assert held.run.plan_id == launch.plan_id
    assert await state_of(launch, launch.plan_id) == "draft"


async def test_superseding_refuses_work_outside_the_successors_scope_naming_it_and_moves_nothing(
    client: PyFlyTestClient, launch: Launch
) -> None:
    held = await held_work(launch)
    ledger = launch.run(launch.outside, launch.plan_id)  # kept from before the ledger project left the initiative
    successor = await project_plan(launch, launch.worked, ANA, "Payments, EU fees")

    superseding = client.post(
        f"/v1/plans/{launch.plan}:supersede",
        headers=bearer("ana"),
        json={"by": successor.human_id, "reason": "the payments plan takes over the fee benchmarks"},
    )

    assert answer(superseding, "supersedePlan", 422)["errors"] == [
        {"pointer": "/by", "message": f"other scope: {held.initiative_only}"},
        {"pointer": "/by", "message": f"other scope: {encode('run', ledger.id)}"},
    ]
    assert await plan_ids(launch, held.linked, held.initiative_only) == [launch.plan_id, launch.plan_id]
    assert (held.run.plan_id, ledger.plan_id) == (launch.plan_id, launch.plan_id)
    assert await state_of(launch, launch.plan_id) == "draft"


async def test_a_maintainer_of_both_plans_supersedes_and_the_successors_own_work_moves(
    client: PyFlyTestClient, launch: Launch
) -> None:
    work = launch.harness.service
    linked = await work.create_item(
        principal(ANA),
        NewItem(type="task", title="Benchmark EU card fees", project_id=launch.worked, initiative_id=launch.initiative),
    )
    item = linked.item.human_id
    await launch.services.plan_work.add_work(principal(ANA), launch.plan, items=[item], runs=[], reason=WHY)
    in_flight = launch.run(launch.worked, launch.plan_id)
    successor = await project_plan(launch, launch.worked, ANA, "Payments, EU fees")

    superseding = client.post(
        f"/v1/plans/{launch.plan}:supersede",
        headers=bearer("ana"),
        json={"by": successor.human_id, "reason": "the payments plan takes over the fee benchmarks"},
    )

    body = answer(superseding, "supersedePlan", 200)
    assert (body["state"], body["superseded_by"]) == ("superseded", successor.human_id)
    assert await plan_ids(launch, item) == [successor.id]
    assert in_flight.plan_id == successor.id
