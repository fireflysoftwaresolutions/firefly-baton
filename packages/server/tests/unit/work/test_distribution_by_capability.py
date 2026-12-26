"""A distribution by capability chooses among people and their agents (R55.1, R46.1, R59.5), and an agent never gets
more than its person has free (R46.8, R55.3): the examples of the requirements, with DOC-3 of P-7 and the steps of
U-8, over the work context's services and fakes."""

import uuid

import pytest

from baton_server.shared.kernel.assignment import Holder
from baton_server.work.application.assignments import AssigneeSpec
from baton_server.work.application.services import ItemUpdate
from packages.server.tests.unit.work.test_distribution import Distribution, _StepRuns, proposed, with_steps
from packages.server.tests.unit.work.test_plan_work import _Step
from packages.server.tests.unit.work.test_work_services import ANA, BEN, CARL_IN_PROJECT, Harness, principal

CARA = CARL_IN_PROJECT
ANAS_COWORK = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e17000a0c1")  # Ana's Claude Cowork agent
U8 = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a008")


@pytest.fixture
async def dist() -> Distribution:
    harness = Harness()
    await harness.setup()
    return Distribution(harness)


async def load(dist: Distribution, member: uuid.UUID, units: int) -> None:
    """``units`` open items of the project, outside the plan, with ``member`` responsible."""
    for number in range(units):
        item = await dist.harness.new(f"Earlier work {number + 1}", by=ANA)
        await dist.harness.service.update_item(
            principal(ANA), item, ItemUpdate(assignee_member_id=member), based_on=1, reason=None
        )


async def test_a_distribution_by_capability_proposes_the_person_who_lists_it_and_the_apply_makes_them_responsible(
    dist: Distribution,
) -> None:
    """AC-345: DOC-3 names writing; Ben lists writing with capacity 5 and load 3, Ana's Claude Cowork agent lists
    research only, Cara lists data. The preview proposes Ben with "has writing; free capacity 2", and the apply with
    Lea's reason makes Ben responsible, journaled with the distribution."""
    directory = dist.harness.directory
    directory.capacities = {ANA: 4, BEN: 5, CARA: 3}
    directory.capabilities = {BEN: ("writing",), CARA: ("data",)}
    directory.agent(ANAS_COWORK, ANA, capabilities=("research",), capacity=3)
    await load(dist, BEN, 3)
    plan, (doc3,) = await dist.plan_with("EU fee report", capability="writing")

    preview = await dist.service.preview(principal(CARA), plan, by=("capability",), reassign_not_started=False)
    assert proposed(preview) == [("EU fee report", BEN)]
    assert preview.proposals[0].why == "has writing; free capacity 2"
    assert [holder for holder, *_ in preview.proposals[0].candidates] == [Holder.person(BEN)]

    applied = await dist.service.apply(
        principal(ANA),
        plan,
        by=("capability",),
        reassign_not_started=False,
        inputs_sha256=preview.inputs_sha256,
        changes=[(f"item:{doc3}", AssigneeSpec(member_id=BEN))],
        reason="Ben writes the report",
    )
    assert [view.item.responsible for view in applied.views] == [Holder.person(BEN)]
    [assigned] = [e for e in dist.harness.entries("item.assigned") if e.payload.get("via") == "distribution"]
    assert (assigned.subject_id, assigned.payload["to_member"], assigned.payload["distribution"]) == (
        str(applied.views[0].item.id),
        str(BEN),
        str(applied.distribution),
    )
    [entry] = dist.harness.entries("distribution.applied")
    assert (entry.payload["units"], entry.payload["inputs_sha256"]) == (1, preview.inputs_sha256)


async def test_an_agent_gets_no_more_than_its_person_has_free_and_the_next_step_goes_to_someone_else(
    dist: Distribution,
) -> None:
    """AC-346: two unassigned research steps of U-8; Ana has capacity 4 and load 3, her Claude Cowork agent lists
    research with capacity 3 and no load, Ben lists research with capacity 2 and load 1. The first step goes to Ana's
    agent with "has research; free capacity 1" (the lower of its 3 and Ana's 1, and fewer open units than Ben); the
    second to Ben with "has research; free capacity 1", because Ana has no free capacity left."""
    directory = dist.harness.directory
    directory.capacities = {ANA: 4, BEN: 2, CARA: 3}
    directory.capabilities = {BEN: ("research",)}
    directory.agent(ANAS_COWORK, ANA, capabilities=("research",), capacity=3)
    await load(dist, ANA, 3)
    await load(dist, BEN, 1)
    plan, _ = await dist.plan_with()
    project = dist.harness.project
    first = _Step(U8, None, uuid.uuid4(), 1, "Collect fee sources", kind_of_work="research", project_id=project)
    second = _Step(U8, None, uuid.uuid4(), 2, "Screen fee sources", kind_of_work="research", project_id=project)
    service = with_steps(dist, _StepRuns(first, second))

    preview = await service.preview(principal(CARA), plan, by=("capability", "load"), reassign_not_started=False)
    assert [(p.unit.step.step_id if p.unit.step else None, p.proposed, p.why) for p in preview.proposals] == [
        (first.step_id, Holder.agent(ANAS_COWORK, person=ANA), "has research; free capacity 1"),
        (second.step_id, Holder.person(BEN), "has research; free capacity 1"),
    ]
    frees = {(holder.agent_id or holder.member_id): free for holder, free, _, _ in preview.proposals[0].candidates}
    assert frees == {ANAS_COWORK: 1, BEN: 1}
