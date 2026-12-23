"""Execution's published reads of runs follow the one rule of who sees a run (``sees_run``, D592): a plan's steps for
work's plans, and the runs and steps that traces and references describe. Owning a run of a project is no right to
read it once the owner no longer reads the project; an admin and an auditor keep their organization-wide reads.

The work is a market study: Ana's EU fee benchmarks, with the step that collects its sources."""

import dataclasses
import uuid

from baton_server.execution.domain.work import ProgressRun, RunState, Step, StepState
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import OrgRole, Principal
from packages.server.tests.unit.execution.world import ANA, BEN, ORG, PROJECT, World, device_principal
from packages.server.tests.unit.shared.clock import START

PLAN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000091a0")


def benchmarks(world: World) -> ProgressRun:
    """Ana's run of the plan in the project, with one running step of hers."""
    sources = Step(
        id=uuid.uuid4(),
        number=1,
        name="collect the sources",
        state=StepState.RUNNING,
        assignee_member_id=ANA,
        kind_of_work="research",
    )
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        owner_member_id=ANA,
        goal=TextField("goal", "EU fee benchmarks"),
        now=START,
        steps=(sources,),
        project_id=PROJECT.project_id,
    )
    run.plan_id = PLAN
    run.state = RunState.RUNNING
    world.state.runs[run.id] = run
    return run


def admin_and_auditor() -> list[Principal]:
    """An admin and an auditor, neither of whom reads the project."""
    return [
        dataclasses.replace(device_principal(BEN, uuid.uuid4()), org_role=role)
        for role in (OrgRole.ADMIN, OrgRole.AUDITOR)
    ]


async def test_a_plans_steps_leave_out_a_run_whose_owner_left_its_project_and_admins_and_auditors_keep_it() -> None:
    world = World()
    run = benchmarks(world)
    sources = run.steps[0].id
    assert (await world.api.plan_steps(device_principal(), PLAN)).run_ids == (run.id,)

    world.projects.outsiders.update({ANA, BEN})

    left = await world.api.plan_steps(device_principal(), PLAN)
    assert (left.run_ids, left.steps) == ((), ())
    for reader in admin_and_auditor():
        work = await world.api.plan_steps(reader, PLAN)
        assert (work.run_ids, [step.step_id for step in work.steps]) == ((run.id,), [sources])


async def test_a_run_and_its_steps_are_not_described_to_an_owner_who_left_its_project_but_are_to_admins() -> None:
    world = World()
    run = benchmarks(world)
    sources = run.steps[0].id
    owner = device_principal()
    assert set(await world.api.describe(owner, "run", [run.id])) == {run.id}
    assert set(await world.api.describe(owner, "step", [sources])) == {sources}

    world.projects.outsiders.update({ANA, BEN})

    assert await world.api.describe(owner, "run", [run.id]) == {}
    assert await world.api.describe(owner, "step", [sources]) == {}
    for reader in admin_and_auditor():
        assert set(await world.api.describe(reader, "run", [run.id])) == {run.id}
        assert set(await world.api.describe(reader, "step", [sources])) == {sources}
