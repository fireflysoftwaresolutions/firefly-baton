"""Take requests (D139, R56.2 to R56.8): the decider baton chooses, the request in the decider's inbox, accept and
decline by the current decider only, the unit's other requests withdrawn on accept, and passing a request on."""

import dataclasses
import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.inbox.application.api import (
    Decider,
    DeciderBasis,
    PassedOver,
    PassReason,
    TakeFor,
    choose_decider,
)
from baton_server.inbox.domain.inbox import InboxKind
from baton_server.inbox.domain.requests import RequestState
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.errors import (
    Conflict,
    NotFound,
    PersonRequired,
    RateLimited,
    ValidationFailed,
)
from packages.server.tests.unit.inbox.test_inbox_services import (
    ANA,
    BEN,
    BENS_AGENT,
    CARL,
    ORG,
    Harness,
    chat,
    principal,
)

UNIT = "item:T-ihu5cyodam75"
OTHER_PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000ff0e1")


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


WHY_NOT = "Ben has three reviews due this week already"


def test_the_decider_is_the_first_of_the_chain_who_holds_a_role_and_is_not_away() -> None:
    """AC-305 (in part: inbox, words to Ben, Raj told): An away decider is skipped."""
    chain = [(DeciderBasis.ACCOUNTABLE, ANA), (DeciderBasis.PLAN_OWNER, BEN), (DeciderBasis.MAINTAINER, CARL)]
    back = dt.date(2027, 1, 5)
    chosen = choose_decider(chain, away={ANA: back}, with_role={ANA, CARL})
    assert chosen == Decider(
        CARL,
        DeciderBasis.MAINTAINER,
        (PassedOver(ANA, PassReason.AWAY, back), PassedOver(BEN, PassReason.NO_ROLE)),
    )


def test_the_requester_never_decides_their_own_request_and_nobody_eligible_is_none() -> None:
    chain = [(DeciderBasis.ACCOUNTABLE, BEN), (DeciderBasis.MAINTAINER, ANA)]
    assert choose_decider(chain, away={}, with_role={ANA, BEN}, requester=BEN) == Decider(ANA, DeciderBasis.MAINTAINER)
    assert choose_decider(chain, away={ANA: None}, with_role={ANA, BEN}, requester=BEN) is None


async def _asked(harness: Harness, *, requester: uuid.UUID = BEN, agent: uuid.UUID | None = None) -> uuid.UUID:
    request = await harness.api.open_take(
        principal(requester, agent=agent),
        unit=UNIT,
        title="Interview five distributors",
        project_id=harness.project,
        decider=Decider(ANA, DeciderBasis.PLAN_OWNER, (PassedOver(CARL, PassReason.NO_ROLE),)),
        take_for=TakeFor.AGENT if agent is not None else TakeFor.PERSON,
        note="I know the region",
    )
    return request.id


async def test_a_take_request_reaches_its_decider_and_journals_the_unit_and_the_basis(harness: Harness) -> None:
    request_id = await _asked(harness)
    sent = harness.entries("request.sent")[-1].payload
    assert (sent["kind"], sent["unit"], sent["for"], sent["decider_basis"], sent["to"]) == (
        "take",
        UNIT,
        "person",
        "plan_owner",
        str(ANA),
    )
    inbox = [item for item in harness.inbox.rows.values() if item.member_id == ANA]
    assert [(item.kind, item.summary) for item in inbox] == [
        (InboxKind.REQUEST, "Asked to take Interview five distributors")
    ]
    assert [r.id for r in await harness.api.open_takes(ORG, UNIT)] == [request_id]


async def test_accepting_tells_the_units_context_and_withdraws_the_other_requests(harness: Harness) -> None:
    """AC-306 (in part: second accept answers 409, requester told): Accepting one request withdraws the others."""
    first = await _asked(harness)
    second = await _asked(harness, requester=CARL)
    request = await harness.service.readable(principal(ANA), first)
    view = await harness.takes.accept(principal(ANA), request, note=None)
    assert (view.request.state, view.request.accepted) == (RequestState.ANSWERED, True)
    [fact] = harness.accepted
    assert (fact.request_id, fact.unit, fact.take_for, fact.requester.member_id, fact.decider.member_id) == (
        first,
        UNIT,
        "person",
        BEN,
        ANA,
    )
    other = harness.requests.rows[second]
    assert other.state is RequestState.WITHDRAWN
    assert harness.entries("request.withdrawn")[-1].payload["reason"] == "taken_by_other"
    assert harness.entries("request.answered")[-1].payload["accepted"] is True


async def test_a_requester_whose_request_an_accept_withdraws_is_told_who_took_the_work(harness: Harness) -> None:
    """R56.5: accepting Ben's request withdraws Carl's, and Carl is told it was taken by Ben."""
    first = await _asked(harness)
    await _asked(harness, requester=CARL)
    request = await harness.service.readable(principal(ANA), first)
    await harness.takes.accept(principal(ANA), request, note=None)
    told = [item.summary for item in harness.inbox.rows.values() if (item.member_id, item.kind) == (CARL, "notice")]
    assert told == ["Your take request was withdrawn: taken by Ben"]


async def test_only_the_current_decider_answers_and_an_agent_needs_the_confirmed_tool(harness: Harness) -> None:
    request_id = await _asked(harness)
    request = await harness.service.readable(principal(BEN), request_id)
    with pytest.raises(Conflict) as stale:
        await harness.takes.accept(principal(CARL), request, note=None)
    assert stale.value.code == ProblemType.TRANSITION_NOT_ALLOWED.value
    with pytest.raises(PersonRequired):
        await harness.takes.accept(principal(ANA, agent=BENS_AGENT), request, note=None)
    with pytest.raises(PersonRequired):  # the device token without a used person confirmation (ADR 0047)
        await harness.takes.accept(dataclasses.replace(principal(ANA), confirmation_required=True), request, note=None)
    with pytest.raises(Conflict) as elsewhere:
        await harness.takes.accept(principal(ANA, agent=BENS_AGENT), request, note=None, confirmed_tool=True)
    assert elsewhere.value.code == ProblemType.SESSION_NOT_ELIGIBLE.value
    with pytest.raises(Conflict) as cli:
        await harness.takes.accept(
            principal(ANA, agent=BENS_AGENT), request, note=None, confirmed_tool=True, session_is_own_chat=True
        )
    assert cli.value.code == ProblemType.SESSION_NOT_ELIGIBLE.value
    view = await harness.takes.accept(
        chat(ANA, agent=BENS_AGENT), request, note=None, confirmed_tool=True, session_is_own_chat=True
    )
    assert view.request.accepted is True


async def test_declining_needs_a_reason_the_requester_reads(harness: Harness) -> None:
    request_id = await _asked(harness)
    request = await harness.service.readable(principal(ANA), request_id)
    with pytest.raises(ValidationFailed) as short:
        await harness.takes.decline(principal(ANA), request, reason="no")
    assert short.value.code == ProblemType.REASON_REQUIRED.value
    view = await harness.takes.decline(principal(ANA), request, reason=WHY_NOT)
    assert (view.request.state, view.request.accepted) == (RequestState.DECLINED, False)
    assert harness.accepted == []
    told = [item for item in harness.inbox.rows.values() if item.member_id == BEN]
    assert [item.summary for item in told] == ["Your take request was declined"]


async def test_an_agents_requests_count_apart_from_its_persons(harness: Harness) -> None:
    await _asked(harness)
    asked = await _asked(harness, agent=BENS_AGENT)
    assert await harness.api.open_takes_of(ORG, harness.project, BEN, BENS_AGENT) == [asked]
    assert len(await harness.api.open_takes_of(ORG, harness.project, BEN, None)) == 1


async def test_a_request_passed_on_goes_to_the_next_decider_and_the_old_one_no_longer_answers(
    harness: Harness,
) -> None:
    request_id = await _asked(harness)
    back = dt.date(2027, 1, 5)
    moved = await harness.api.pass_take_on(
        ORG,
        request_id,
        Decider(CARL, DeciderBasis.MAINTAINER, (PassedOver(ANA, PassReason.AWAY, back),)),
    )
    assert (moved.to.member_id, moved.decider_basis) == (CARL, DeciderBasis.MAINTAINER)
    assert harness.entries("request.passed")[-1].payload == {"from": str(ANA), "to": str(CARL), "reason": "away"}
    with pytest.raises(Conflict):
        await harness.takes.accept(principal(ANA), moved, note=None)


async def test_archiving_withdraws_the_projects_take_requests(harness: Harness) -> None:
    request_id = await _asked(harness)
    assert await harness.api.withdraw_takes_in_project(ORG, harness.project, reason="project_archived") == 1
    assert harness.requests.rows[request_id].state is RequestState.WITHDRAWN


async def test_a_second_open_request_for_the_same_unit_answers_the_limit_naming_the_first(harness: Harness) -> None:
    first = await _asked(harness)
    with pytest.raises(RateLimited) as again:
        await _asked(harness)
    assert again.value.extensions["open_requests"] == [first]


async def test_a_removal_withdraws_the_open_take_requests_of_the_member_and_their_agents_there(
    harness: Harness,
) -> None:
    own = await _asked(harness)
    agents = await harness.api.open_take(
        principal(BEN, agent=BENS_AGENT),
        unit="item:T-ihu5cyodam76",
        title="Summarize the interviews",
        project_id=harness.project,
        decider=Decider(ANA, DeciderBasis.PLAN_OWNER),
        take_for=TakeFor.AGENT,
        note=None,
    )
    elsewhere = await harness.api.open_take(
        principal(BEN),
        unit="item:T-ihu5cyodam77",
        title="Draft the pricing section",
        project_id=OTHER_PROJECT,
        decider=Decider(ANA, DeciderBasis.MAINTAINER),
        take_for=TakeFor.PERSON,
        note=None,
    )
    carls = await _asked(harness, requester=CARL)
    withdrawn = await harness.api.withdraw_takes_of(ORG, BEN, [harness.project])
    states = {r: harness.requests.rows[r].state for r in (own, agents.id, elsewhere.id, carls)}
    assert (withdrawn, states) == (
        2,
        {
            own: RequestState.WITHDRAWN,
            agents.id: RequestState.WITHDRAWN,
            elsewhere.id: RequestState.OPEN,
            carls: RequestState.OPEN,
        },
    )
    assert [e.payload["reason"] for e in harness.entries("request.withdrawn")] == ["requester_ineligible"] * 2
    assert await harness.api.withdraw_takes_of(ORG, BEN, None) == 1
    assert harness.requests.rows[elsewhere.id].state is RequestState.WITHDRAWN


async def test_a_take_request_as_of_a_moment_is_read_as_it_was_by_its_parties(harness: Harness) -> None:
    request_id = await _asked(harness)
    harness.history.take(3)
    request = await harness.service.readable(principal(ANA), request_id)
    await harness.takes.decline(principal(ANA), request, reason=WHY_NOT)
    then = AsOf(3, dt.datetime(2026, 12, 1, 9, 3, tzinfo=dt.UTC), 9)
    past = await harness.service.request(principal(BEN), request_id, moment=then)
    present = await harness.service.request(principal(BEN), request_id)
    assert (past.request.state, present.request.state) == (RequestState.OPEN, RequestState.DECLINED)
    assert [r.id for r in await harness.api.open_takes(ORG, UNIT, moment=then)] == [request_id]
    assert await harness.api.open_takes(ORG, UNIT) == []
    listed = await harness.service.list_requests(principal(BEN), limit=None, cursor=None, moment=then)
    assert [view.request.state for view in listed.items] == [RequestState.OPEN]
    with pytest.raises(NotFound):
        await harness.service.request(principal(CARL), request_id, moment=then)
    later = await _asked(harness, requester=CARL)
    with pytest.raises(NotFound) as unknown:
        await harness.service.request(principal(CARL), later, moment=then)
    assert "did_not_exist_as_of" in unknown.value.extensions


async def test_a_removal_withdraws_the_members_open_take_requests_in_the_projects_it_concerns_only(
    harness: Harness,
) -> None:
    here = await _asked(harness)
    elsewhere = await harness.api.open_take(
        principal(BEN),
        unit="item:T-ihu5cyodam76",
        title="Size the market",
        project_id=OTHER_PROJECT,
        decider=Decider(ANA, DeciderBasis.MAINTAINER),
        take_for=TakeFor.PERSON,
        note=None,
    )
    assert await harness.takes.withdraw_of(ORG, BEN, [], reason="member_removed") == 0
    assert await harness.takes.withdraw_of(ORG, BEN, [harness.project], reason="member_removed") == 1
    assert (harness.requests.rows[here].state, harness.requests.rows[elsewhere.id].state) == (
        RequestState.WITHDRAWN,
        RequestState.OPEN,
    )
    assert [r.id for r in await harness.takes.open_by(ORG, BEN, None)] == [elsewhere.id]
