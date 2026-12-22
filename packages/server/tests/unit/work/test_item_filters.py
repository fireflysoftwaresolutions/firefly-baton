"""listItems' filters of who does what (ADR 0044, R57.4): a plan, a milestone, the responsible (a person with their
agents, one agent, a team, the caller, or nobody), the accountable, and work due within a number of days."""

import datetime as dt
import uuid

import pytest

from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.work.application.services import ItemFilters
from baton_server.work.domain.items import ItemState
from packages.server.tests.unit.work.test_plan_work import WHY, Plans
from packages.server.tests.unit.work.test_work_services import ANA, BEN, CARL_IN_PROJECT, TEAM, Harness, principal

DANA = CARL_IN_PROJECT
ANAS_AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e17000a1a1")
MILESTONE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-3e1e57000001")


@pytest.fixture
async def plans() -> Plans:
    harness = Harness()
    await harness.setup()
    return Plans(harness)


async def _listed(harness: Harness, filters: ItemFilters, by: uuid.UUID = ANA) -> list[str]:
    page = await harness.service.list_items(principal(by), filters, limit=None, cursor=None)
    return sorted(view.item.human_id for view in page.items)


async def test_the_responsible_filter_names_a_person_with_their_agents_an_agent_a_team_the_caller_or_nobody(
    plans: Plans,
) -> None:
    harness = plans.harness
    harness.directory.agent(ANAS_AGENT, ANA)
    bens = await harness.new("Interview five distributors", by=BEN, assignee_member_id=BEN)
    agents = await harness.new("Summarize the interviews", by=ANA)
    teams = await harness.new("Review the pricing deck", by=ANA)
    nobodys = await harness.new("Clean the survey data", by=ANA)
    harness.items.stored(agents).hold(Holder.agent(ANAS_AGENT, person=ANA))
    harness.items.stored(teams).assignee_team_id = TEAM
    assert await _listed(harness, ItemFilters(responsible_member_id=BEN)) == [bens]
    assert await _listed(harness, ItemFilters(responsible_member_id=ANA)) == [agents]
    assert await _listed(harness, ItemFilters(responsible_agent_id=ANAS_AGENT)) == [agents]
    assert await _listed(harness, ItemFilters(responsible_team_id=TEAM)) == [teams]
    assert await _listed(harness, ItemFilters(responsible="me"), by=ANA) == [agents]
    assert await _listed(harness, ItemFilters(responsible="unassigned")) == [nobodys]
    assert await _listed(harness, ItemFilters(assignee="me"), by=BEN) == [bens]


async def test_the_plan_milestone_and_accountable_filters_keep_only_that_work(plans: Plans) -> None:
    harness = plans.harness
    plan = await plans.plan()
    in_plan = await harness.new("Interview five distributors", by=ANA)
    outside = await harness.new("Draft the pricing section", by=ANA)
    await plans.work.add_work(principal(ANA), plan, items=[in_plan], runs=[], reason=WHY)
    harness.items.stored(outside).milestone_id = MILESTONE
    harness.items.stored(outside).accountable_member_id = DANA
    assert await _listed(harness, ItemFilters(plan=plan)) == [in_plan]
    assert await _listed(harness, ItemFilters(plan="P-ii8hy6i0cnzb")) == []
    assert await _listed(harness, ItemFilters(milestone_id=MILESTONE)) == [outside]
    assert await _listed(harness, ItemFilters(accountable_member_id=DANA)) == [outside]
    assert await _listed(harness, ItemFilters(accountable="me"), by=DANA) == [outside]


async def test_due_within_days_keeps_open_work_due_by_that_day_overdue_work_included(plans: Plans) -> None:
    harness = plans.harness
    today = harness.clock.current.date()
    overdue = await harness.new("Send the survey", by=ANA, due_date=today - dt.timedelta(days=1))
    on_the_day = await harness.new("Close the survey", by=ANA, due_date=today + dt.timedelta(days=3))
    after = await harness.new("Publish the findings", by=ANA, due_date=today + dt.timedelta(days=4))
    done = await harness.new("Draft the questions", by=ANA, due_date=today)
    harness.items.stored(done).state = ItemState.DONE
    assert await _listed(harness, ItemFilters(due_within_days=3)) == sorted([overdue, on_the_day])
    assert await _listed(harness, ItemFilters(due_within_days=0)) == [overdue]
    assert after not in await _listed(harness, ItemFilters(due_within_days=3))
    with pytest.raises(ValidationFailed):
        await _listed(harness, ItemFilters(due_within_days=366))
