"""A step a live session runs changes hands only by handing it over (R54.7): a maintainer's reassignment of it is
refused naming the session and a handoff of its run, and the step stays where it was. Execution's services on
in-memory ports and the built-in code change playbook, whose first step Ana's session runs."""

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.execution.application.assignments import AssigneeSpec
from baton_server.execution.domain.work import StepState
from baton_server.shared.kernel.assignment import Holder
from packages.server.tests.unit.execution.test_playbook_runs import step_of
from packages.server.tests.unit.execution.test_run_end import LEA
from packages.server.tests.unit.execution.test_step_reassign import REASON, refused, running
from packages.server.tests.unit.execution.world import ANA, BEN, World, console_principal


async def test_a_maintainers_reassignment_of_a_step_a_live_session_runs_is_refused_naming_the_session() -> None:
    """AC-296 (R54.7): Ana's live session runs the step "plan" of her run; Lea, a maintainer of the project,
    reassigns it to Ben with a reason; the reassignment is refused with 409 naming Ana's session and a handoff of the
    run, and the step stays Ana's, running in that session."""
    world = World()
    world.projects.maintainers.add(LEA)
    principal, run, step_id = await running(world)
    assert principal.session_id is not None

    error = await refused(
        ProblemType.WORK_IN_PROGRESS,
        world.playbooks.reassign(
            console_principal(LEA), run.id, step_id, to=AssigneeSpec(member_id=BEN), reason=REASON
        ),
    )

    assert (error.status, error.extensions["session"]["id"]) == (409, encode("ses", principal.session_id))
    assert "a handoff of its run" in error.detail
    step = step_of(await world.runs.run(console_principal(ANA), run.id), "plan")
    assert (step.responsible, step.state, step.session_id) == (
        Holder.person(ANA),
        StepState.RUNNING,
        principal.session_id,
    )
