"""Taking a work item (R56.3, R56.6): with no accountable and no plan a maintainer decides, skipping one who is
away; work someone is doing is handed over, never taken.

Ana leads the project's team and Carl maintains it by a grant (Lea and Cara in the criteria); Dana is responsible for
RS-14 and works on DAT-4 (Raj and Cara in the criteria); Ben asks."""

import dataclasses
import datetime as dt

import pytest

from baton_protocol.problems import ProblemType
from baton_server.inbox.domain.events import DeciderBasis, PassedOver, PassReason
from baton_server.shared.kernel.errors import DomainError
from baton_server.work.application.assignments import RoleChange
from baton_server.work.application.services import NewItem, TransitionInput
from packages.server.tests.unit.work.test_take_pass_on import harness
from packages.server.tests.unit.work.test_work_services import (
    ANA,
    ANAS_AGENT,
    BEN,
    CARL,
    CARL_IN_PROJECT,
    SESSION_TOKEN,
    Harness,
    principal,
)

__all__ = ["harness"]  # the work service fixture with Carl a maintainer by a grant

DANA = CARL_IN_PROJECT


async def test_with_no_accountable_and_no_plan_a_maintainer_decides_and_an_away_one_is_skipped(
    harness: Harness,
) -> None:
    """AC-305 (in part: the words to Ben come from the MCP tool and the console, which this test does not read):
    RS-14 is in no plan, has no accountable and is Dana's; Ana is away for a week. Ben asks to take it: the request
    goes to Carl, not Ana, naming Ana as passed over while away until her return, and Dana is told of the request."""
    back = harness.clock.current.date() + dt.timedelta(days=8)
    harness.directory.away(ANA, back)
    rs = await harness.new("RS-14", by=ANA, assignee_member_id=DANA)
    nobody = RoleChange(accountable=None, reason="Nobody answers for the survey yet")
    await harness.service.assign_item(principal(ANA), rs, nobody, based_on=None)
    assert (await harness.service.item(principal(ANA), rs)).item.accountable_member_id is None

    asked = await harness.service.take_item(principal(BEN), rs, for_person=True, note=None, based_on=None)

    assert asked.request is not None
    record = harness.inbox.takes[asked.request.id]
    assert (record.to.member_id, record.basis) == (CARL, DeciderBasis.MAINTAINER.value)
    assert record.passed_over == (PassedOver(ANA, PassReason.AWAY, back),)
    told = [(kind, summary) for members, kind, summary in harness.inbox.summaries if DANA in members]
    assert told[-1:] == [("notice", f"Ben asked to take {rs}, which is yours; Carl decides")]
    assert [summary for members, _, summary in harness.inbox.summaries if ANA in members and rs in summary] == []


async def test_a_responsible_who_decides_the_request_gets_it_once(harness: Harness) -> None:
    """R54.6, R56.3: the survey is Carl's and nobody else answers for it, so Carl, a maintainer, decides Ben's request
    to take it; his inbox holds the request and no second notice that someone asked to take his work."""
    rs = await harness.new("RS-15", by=ANA, assignee_member_id=CARL)
    nobody = RoleChange(accountable=None, reason="Nobody answers for the survey yet")
    await harness.service.assign_item(principal(ANA), rs, nobody, based_on=None)
    harness.directory.away(ANA, harness.clock.current.date() + dt.timedelta(days=8))

    asked = await harness.service.take_item(principal(BEN), rs, for_person=True, note=None, based_on=None)

    assert asked.request is not None
    assert harness.inbox.takes[asked.request.id].to.member_id == CARL
    told = [summary for members, _, summary in harness.inbox.summaries if CARL in members and rs in summary]
    assert [summary for summary in told if "asked to take" in summary] == []


async def test_a_request_for_work_an_agent_holds_tells_its_person_nothing(harness: Harness) -> None:
    """R54.3: an agent that is responsible hears of a take request in its briefing, never in its person's inbox. Ana's
    agent holds the vendor landscape; Ben asks to take it, and Ana gets no notice of it, only the request she
    decides."""
    harness.directory.agent(ANAS_AGENT, ANA)
    session = dataclasses.replace(principal(ANA), agent_id=ANAS_AGENT, token_kind=SESSION_TOKEN)
    held = await harness.service.create_item(
        session,
        NewItem(type="research", title="Vendor landscape", project_id=harness.project, assignee_agent_id=ANAS_AGENT),
    )
    landscape = held.item.human_id
    nobody = RoleChange(accountable=None, reason="Nobody answers for the landscape yet")
    await harness.service.assign_item(principal(ANA), landscape, nobody, based_on=None)

    asked = await harness.service.take_item(principal(BEN), landscape, for_person=True, note=None, based_on=None)

    assert asked.request is not None
    assert [kind for members, kind, summary in harness.inbox.summaries if "asked to take" in summary] == []


async def test_work_someone_is_doing_is_refused_with_409_naming_its_holder_and_nothing_opens(harness: Harness) -> None:
    """AC-307 (R56.6): Dana holds the lock of DAT-4. Ben asks to take it: refused with 409 work-in-progress naming
    Dana as the holder and that she or a maintainer hands it over, and no request opens."""
    dat = await harness.new("DAT-4", by=ANA)
    await harness.service.transition_item(principal(DANA), dat, TransitionInput("start", branch="feat/fees"))

    with pytest.raises(DomainError) as refused:
        await harness.service.take_item(principal(BEN), dat, for_person=True, note=None, based_on=None)

    assert (refused.value.status, refused.value.slug) == (409, ProblemType.WORK_IN_PROGRESS)
    assert refused.value.extensions["holder"]["member"]["display_name"] == "Dana"
    assert "the holder or a maintainer delegates it" in refused.value.detail
    assert harness.inbox.takes == {}
