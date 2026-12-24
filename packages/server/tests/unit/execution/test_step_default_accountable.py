"""Steps take the plan's default accountable, or the run's owner (R26.11, R28.11): every step of a run in a
plan answers to the plan's default accountable, and every step of a run in no plan to the person who started it."""

from packages.server.tests.unit.execution.test_playbook_runs import session_of, started
from packages.server.tests.unit.execution.world import ANA, BEN, PROJECT, World

PLAN = "P-ii8hy6i0cnzb"


async def test_a_runs_steps_answer_to_its_plans_default_accountable_and_in_no_plan_to_its_owner() -> None:
    """AC-332: the plan's default accountable is Ben; Ana's market study for an item already in the plan belongs to
    the item's plan and answers to Ben at every step, as a study started in the plan with a new item does, and her
    document generation run for an item in no plan answers to her at every step."""
    world = World()
    plan_id = world.items.plan(PLAN, owner=ANA, default_accountable=BEN)
    world.items.add("RS-ii8hy6i0cnzc", PROJECT.project_id, plan=plan_id)

    _, study = await started(world, title="EU fee study", plan=PLAN)
    _, of_item = await started(world, principal=await session_of(world, "host-3"), item="RS-ii8hy6i0cnzc")
    _, document = await started(
        world,
        "document-generation",
        principal=await session_of(world, "host-2"),
        title="EU fee report",
        inputs={"document": "EU fee report", "audience": "the pricing board", "purpose": "decide the EU fees"},
    )

    assert (study.plan_id, of_item.plan_id, document.plan_id) == (plan_id, plan_id, None)
    assert [step.accountable_member_id for step in study.steps] == [BEN] * len(study.steps)
    assert [step.accountable_member_id for step in of_item.steps] == [BEN] * len(of_item.steps)
    assert [step.accountable_member_id for step in document.steps] == [ANA] * len(document.steps)
    assert min(len(study.steps), len(document.steps)) > 1
