"""Steps take the plan's default accountable, or the run's owner (R26.11, R28.11): every step of a run in a
plan answers to the plan's default accountable, and every step of a run in no plan to the person who started it."""

from packages.server.tests.unit.execution.test_playbook_runs import session_of, started
from packages.server.tests.unit.execution.world import ANA, BEN, World

PLAN = "P-ii8hy6i0cnzb"


async def test_a_runs_steps_answer_to_its_plans_default_accountable_and_in_no_plan_to_its_owner() -> None:
    """AC-332 (in part: a run of an existing item of the plan starts in no plan, so its steps answer to its owner
    rather than the plan's default accountable): the plan's default accountable is Ben; Ana's market study started in
    the plan answers to Ben at every step, and her document generation run for an item in no plan answers to her at
    every step."""
    world = World()
    world.items.plan(PLAN, owner=ANA, default_accountable=BEN)

    _, study = await started(world, title="EU fee study", plan=PLAN)
    _, document = await started(
        world,
        "document-generation",
        principal=await session_of(world, "host-2"),
        title="EU fee report",
        inputs={"document": "EU fee report", "audience": "the pricing board", "purpose": "decide the EU fees"},
    )

    assert (study.plan_id, document.plan_id) == (world.items.plans[PLAN], None)
    assert [step.accountable_member_id for step in study.steps] == [BEN] * len(study.steps)
    assert [step.accountable_member_id for step in document.steps] == [ANA] * len(document.steps)
    assert min(len(study.steps), len(document.steps)) > 1
