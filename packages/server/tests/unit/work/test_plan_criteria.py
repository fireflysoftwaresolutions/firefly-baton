"""A plan holds its work and its person owns it (R26.8, R26.9, R46.7, ADR 0044): adding work to an approved plan
keeps its approval and journals each addition with its author and reason; a contributor who owns no plan moves no
work between plans; an agent's plan belongs to its person, whose agent never hands it to someone else.

Ana leads the project's team and so maintains it (Lea in the criteria), Ben is a contributor, and Ana's agent works
through its session token."""

import dataclasses

import pytest

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Forbidden, PersonRequired
from baton_server.shared.kernel.principal import Surface
from baton_server.work.domain.plans import PlanState
from packages.server.tests.unit.work.test_plan_work import AGENT, AGENT_SESSION_KIND, Plans, plans
from packages.server.tests.unit.work.test_work_services import ANA, BEN, principal

__all__ = ["plans"]  # the plan work fixture

WHY = "Scope of the interim readout"


async def test_a_plan_holds_its_work_with_its_approval_kept_and_only_its_owner_or_a_maintainer_moves_it(
    plans: Plans,
) -> None:
    """AC-289 (R26.8, R26.9): P-7 is approved and Ana owns it; she adds three items with a reason. P-7 lists them,
    is still approved at the same version, and the addition is a journal entry with Ana and the reason. Ben, a
    contributor who owns no plan, moves one of them to P-9: refused with 403 naming the plan's owner and the
    maintainers, and it stays in P-7. (A run joins a plan's work the same way: test_plan_work_runs.py.)"""
    seven = await plans.plan(by=BEN, title="EU pricing study")
    approved = await plans.service.approve_plan(principal(ANA), seven, version=1, reason=None)
    await plans.work.update_settings(principal(ANA), seven, owner=ANA, reason=WHY, based_on=1)
    nine = await plans.plan(by=ANA, title="FR pricing study")
    items = [await plans.harness.new(title, by=ANA) for title in ("RS-12", "DAT-4", "DOC-3")]

    held = await plans.work.add_work(principal(ANA), seven, items=items, runs=[], reason=WHY)

    assert [unit.item.item.human_id for unit in held.units.items if unit.item] == items
    after = (await plans.service.plan(principal(BEN), seven)).plan
    assert (after.owner_member_id, after.state, after.version, after.approved_version) == (
        ANA,
        PlanState.APPROVED,
        approved.plan.version,
        approved.plan.approved_version,
    )
    (added,) = plans.harness.entries("plan.work_added")
    assert added.attribution.member_id == ANA
    texts = plans.harness.memory.texts
    assert [(field, texts[text_id].body) for field, text_id, _ in added.text_refs] == [("reason", WHY)]
    assert len(added.payload["items"]) == 3

    with pytest.raises(Forbidden) as refused:
        await plans.work.add_work(principal(BEN), nine, items=[items[2]], runs=[], reason=WHY)
    assert "plan's owner, a maintainer" in str(refused.value)
    moved = (await plans.harness.service.item(principal(ANA), items[2])).item
    stored = await plans.harness.plans.get_by_human_id(moved.org_id, seven)
    assert stored is not None
    assert moved.plan_id == stored.id
    assert len(plans.harness.entries("plan.work_added")) == 1


async def test_an_agents_plan_belongs_to_its_person_and_its_agent_never_gives_it_to_someone_else(
    plans: Plans,
) -> None:
    """AC-290 (R26.8, R46.7): Ana's Claude Cowork agent creates the plan "Fee sources": its owner is Ana, and its
    first revision names Ana with the agent and its surface. The agent then changes the owner to Ben: refused with
    403 person-required, and the owner is still Ana."""
    agent = dataclasses.replace(
        principal(ANA), agent_id=AGENT, token_kind=AGENT_SESSION_KIND, surface=Surface.CLAUDE_CONNECTORS
    )
    created = await plans.service.create_plan(
        agent, kind="plan", title="Fee sources", body=None, project_id=plans.harness.project
    )
    assert created.plan.owner_member_id == ANA
    (first,) = (await plans.service.revisions(principal(BEN), created.plan.human_id, limit=None, cursor=None)).items
    attribution = first.revision.attribution
    assert attribution is not None
    assert (attribution.member_id, attribution.agent_id) == (ANA, AGENT)

    with pytest.raises(PersonRequired) as refused:
        await plans.work.update_settings(agent, created.plan.human_id, owner=BEN, reason=WHY, based_on=1)
    assert refused.value.slug is ProblemType.PERSON_REQUIRED
    assert (await plans.service.plan(principal(BEN), created.plan.human_id)).plan.owner_member_id == ANA
