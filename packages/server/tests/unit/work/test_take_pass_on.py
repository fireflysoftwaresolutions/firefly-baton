"""The scheduled pass-on of take requests (R56.3): an open request whose decider is away today or holds no role on the
project any more goes to the next decider of the item's chain, once; a request whose decider can answer, or that
nobody else can decide, stays where it is."""

import datetime as dt
import uuid

import pytest

from baton_server.inbox.domain.events import DeciderBasis, PassedOver, PassReason
from baton_server.work.application.jobs import TakeRequestTimer
from packages.server.tests.unit.shared.transactions import memory_transactions
from packages.server.tests.unit.work.fakes import TakeRecord
from packages.server.tests.unit.work.test_work_services import (
    ANA,
    BEN,
    CARL,
    CARL_IN_PROJECT,
    ORG,
    TEAM,
    Harness,
    principal,
)

DANA = CARL_IN_PROJECT
WHY = "Carl reviews the pricing work this quarter"


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    await built.portfolio.put_grant(principal(ANA), built.project, CARL, role="maintainer", reason=WHY)
    return built


async def _asked(harness: Harness, *, accountable: object) -> TakeRecord:
    human_id = await harness.new(
        "Interview five distributors", by=ANA, assignee_member_id=DANA, accountable_member_id=accountable, reason=WHY
    )
    outcome = await harness.service.take_item(principal(BEN), human_id, for_person=True, note=None, based_on=None)
    assert outcome.request is not None
    return harness.inbox.takes[outcome.request.id]


async def test_a_request_whose_decider_is_away_passes_to_the_next_decider_once(harness: Harness) -> None:
    request = await _asked(harness, accountable=ANA)
    assert (request.to.member_id, request.basis) == (ANA, "accountable")
    back = harness.clock.current.date() + dt.timedelta(days=4)
    harness.directory.away(ANA, back)
    assert await harness.service.pass_on_takes(ORG) == 1
    assert (request.to.member_id, request.basis) == (CARL, DeciderBasis.MAINTAINER.value)
    assert request.passed_over[-1] == PassedOver(ANA, PassReason.AWAY, back)
    assert await harness.service.pass_on_takes(ORG) == 0  # the new decider can answer: nothing more happens


async def test_a_request_whose_decider_lost_the_role_passes_on_and_one_nobody_else_can_decide_stays(
    harness: Harness,
) -> None:
    request = await _asked(harness, accountable=CARL)
    assert request.to.member_id == CARL
    await harness.portfolio.delete_grant(principal(ANA), harness.project, CARL)
    assert await harness.service.pass_on_takes(ORG) == 1
    assert (request.to.member_id, request.passed_over[-1]) == (ANA, PassedOver(CARL, PassReason.NO_ROLE))
    harness.directory.away(ANA, harness.clock.current.date())
    assert await harness.service.pass_on_takes(ORG) == 0  # nobody else may decide: it waits for its due time
    assert request.to.member_id == ANA


async def test_a_request_whose_decider_can_still_answer_stays_though_the_chain_now_starts_elsewhere(
    harness: Harness,
) -> None:
    request = await _asked(harness, accountable=None)
    assert request.to.member_id == ANA  # the creator answers for the work they created
    item = next(i for i in harness.items.rows.values() if i.human_id == request.unit.removeprefix("item:"))
    item.accountable_member_id = CARL  # the work now answers to Carl, who would decide a new request
    assert await harness.service.pass_on_takes(ORG) == 0
    assert request.to.member_id == ANA


class Organizations:
    def __init__(self, *org_ids: uuid.UUID) -> None:
        self.org_ids = list(org_ids)

    async def organization_ids(self) -> list[uuid.UUID]:
        return self.org_ids


async def test_the_timer_passes_each_organizations_requests_and_a_failing_one_stops_no_other(
    harness: Harness,
) -> None:
    request = await _asked(harness, accountable=ANA)
    harness.directory.away(ANA, harness.clock.current.date())
    broken = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000e4404")  # an organization whose read fails
    original = harness.portfolio_api.active_project_ids

    async def projects(org_id: uuid.UUID) -> list[uuid.UUID]:
        if org_id == broken:
            raise RuntimeError("the organization's read failed")
        return await original(org_id)

    harness.portfolio_api.active_project_ids = projects
    with memory_transactions():
        passed = await TakeRequestTimer(harness.service, Organizations(broken, ORG)).pass_on()
    assert (passed, request.to.member_id) == (1, CARL)


async def test_a_take_that_assigns_the_work_withdraws_the_open_requests_naming_who_took_it(harness: Harness) -> None:
    """R56.5: Carl, outside the team, asks to take the team's item; Ben, of the team, takes it himself; Carl's
    request is withdrawn with the words he is told, "taken by" Ben."""
    human_id = await harness.new("Interview five distributors", by=ANA, assignee_team_id=TEAM)
    asked = await harness.service.take_item(principal(CARL), human_id, for_person=True, note=None, based_on=None)
    assert asked.request is not None
    await harness.service.take_item(principal(BEN), human_id, for_person=True, note=None, based_on=None)
    request = harness.inbox.takes[asked.request.id]
    assert (request.state, request.reason, request.words) == ("withdrawn", "taken_by_other", "taken by Ben")
