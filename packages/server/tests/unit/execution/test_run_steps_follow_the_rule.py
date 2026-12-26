"""A run created with its steps (``createRun``) gives them out under the one assignment rule, as ``addSteps`` does
(R54.1, ADR 0044): a step for an agent whose person may not work in the project, or answering to such a person, is
refused with 422 naming the person and no run starts; a step for a team, with an accountable of its own, starts with
both."""

import uuid

from baton_protocol.problems import ProblemType
from baton_server.execution.domain.work import ProgressRun, RunMode, Step
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.test_step_assignment import refused
from packages.server.tests.unit.execution.test_step_takes import CARLA, agent_of
from packages.server.tests.unit.execution.world import ANA, BEN, PROJECT, World, session_principal

RESEARCH = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000007ea0")
DANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000da7a")


async def owner_of(world: World) -> Principal:
    world.identity.names.update({ANA: "Ana", BEN: "Ben", CARLA: "Carla", DANA: "Dana Weiss"})
    return session_principal((await world.start()).session.id)


async def start(world: World, owner: Principal, step: Step) -> ProgressRun:
    return await world.runs.start_run(
        owner,
        goal="EU market study",
        mode=RunMode.AUTO,
        kind_of_work=None,
        estimate_minutes=None,
        project_id=PROJECT.project_id,
        session_id=None,
        steps=(Step(uuid.uuid4(), 0, "desk research"), step),
    )


async def test_a_run_whose_step_goes_to_or_answers_to_someone_who_may_not_work_here_does_not_start() -> None:
    world = World()
    owner = await owner_of(world)
    world.projects.outsiders.add(DANA)
    danas_agent = agent_of(world, DANA).agent_id

    to_agent = await refused(
        ProblemType.VALIDATION,
        start(world, owner, Step(uuid.uuid4(), 0, "check the FR figures", assignee_agent_id=danas_agent)),
    )
    answering = await refused(
        ProblemType.VALIDATION,
        start(world, owner, Step(uuid.uuid4(), 0, "check the FR figures", accountable_member_id=DANA)),
    )

    assert [(error.status, error.extensions["person"]["display_name"]) for error in (to_agent, answering)] == [
        (422, "Dana Weiss"),
        (422, "Dana Weiss"),
    ]
    assert world.state.runs == {}


async def test_a_run_starts_with_a_step_for_a_team_and_the_accountable_it_names() -> None:
    world = World()
    owner = await owner_of(world)
    world.identity.teams[RESEARCH] = {BEN, CARLA}

    run = await start(
        world,
        owner,
        Step(uuid.uuid4(), 0, "check the FR figures", assignee_team_id=RESEARCH, accountable_member_id=BEN),
    )

    figures = run.steps[1]
    assert (figures.responsible, figures.accountable_member_id) == (Holder.team(RESEARCH), BEN)
