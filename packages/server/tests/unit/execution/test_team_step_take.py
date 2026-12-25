"""A team takes its work, and an agent needs a person who may work in the project (R54.1, R28.10): a member of the
team a step is assigned to takes it at once, and a step is never given to an agent whose person may not work in the
step's project."""

import uuid

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.execution.application.assignments import AssigneeSpec, RoleChange
from baton_server.execution.application.runs import TAKEN_FROM_YOU
from baton_server.execution.domain.work import Step
from baton_server.shared.kernel.assignment import Holder
from packages.server.tests.unit.execution.test_step_assignment import refused
from packages.server.tests.unit.execution.test_step_takes import CARLA, agent_of, run_of
from packages.server.tests.unit.execution.world import BEN, World, device_principal

RESEARCH = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000007ea0")
DANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000da7a")


async def test_a_member_takes_the_teams_step_and_an_agent_whose_person_may_not_work_here_gets_no_step() -> None:
    """AC-331: "check the FR figures" is assigned to Research, Ben and Carla; Ben takes it and is responsible at
    once, and Carla, the team's other member, is told in her inbox that the step is now someone else's; giving the
    next step to the agent of Dana Weiss, who may not work in the project, is refused with 422 naming her, and that
    step stays unassigned."""
    world = World()
    world.identity.teams[RESEARCH] = {BEN, CARLA}
    owner, run_id, figures = await run_of(
        world,
        Step(uuid.uuid4(), 0, "check the FR figures", assignee_team_id=RESEARCH),
        Step(uuid.uuid4(), 1, "write the FR section"),
    )
    section = world.state.runs[run_id].steps[1].id
    world.identity.names[DANA] = "Dana Weiss"
    world.projects.outsiders.add(DANA)
    danas_agent = agent_of(world, DANA).agent_id
    assert danas_agent is not None

    taken = await world.step_takes.take(
        device_principal(BEN), run_id, figures, for_person=False, note=None, based_on=None
    )
    error = await refused(
        ProblemType.VALIDATION,
        world.runs.assign_step(
            owner, run_id, section, RoleChange(responsible=AssigneeSpec(agent_id=danas_agent)), base_version=None
        ),
    )

    run = world.state.runs[run_id]
    assert (taken.taken, run.step(figures).responsible) == (True, Holder.person(BEN))
    figures_ref = encode("stp", figures)
    told = [(member, summary) for member, _, ref, summary in world.inbox.told if ref == figures_ref]
    assert (CARLA, TAKEN_FROM_YOU) in told
    assert (BEN, TAKEN_FROM_YOU) not in told
    assert (error.status, error.extensions["person"]["display_name"]) == (422, "Dana Weiss")
    assert run.step(section).responsible is None


async def test_an_accountable_in_the_team_is_told_once_when_a_teammate_takes_its_step() -> None:
    """R54.6: Carla answers for "check the FR figures" and belongs to Research, the team it is assigned to; when Ben
    takes it, she gets the team's entry that the step is now someone else's, and no second one as its accountable."""
    world = World()
    world.identity.teams[RESEARCH] = {BEN, CARLA}
    _, run_id, figures = await run_of(
        world, Step(uuid.uuid4(), 0, "check the FR figures", assignee_team_id=RESEARCH, accountable_member_id=CARLA)
    )

    await world.step_takes.take(device_principal(BEN), run_id, figures, for_person=False, note=None, based_on=None)

    figures_ref = encode("stp", figures)
    assert [summary for member, _, ref, summary in world.inbox.told if (member, ref) == (CARLA, figures_ref)] == [
        TAKEN_FROM_YOU
    ]
