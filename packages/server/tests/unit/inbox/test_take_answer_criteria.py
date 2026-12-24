"""Answering take requests (R56.4, R56.5): a decline needs a reason the requester reads, and accepting one request
for a unit withdraws the others, says who took it, and leaves nothing for a second accept.

Ana is the decider (Lea in the criteria); Ben asks to take the unit; Carl's agent asks too (Ana's Claude Cowork
agent in the criteria)."""

import pytest

from baton_protocol.problems import ProblemType
from baton_server.inbox.domain.requests import RequestState
from baton_server.shared.kernel.errors import TransitionNotAllowed, ValidationFailed
from packages.server.tests.unit.inbox.test_inbox_services import ANA, BEN, BENS_AGENT, CARL, Harness, principal
from packages.server.tests.unit.inbox.test_take_requests import _asked, harness

__all__ = ["harness"]  # the inbox fixture

REASON = "Cara already has the DE figures"


async def test_a_decline_needs_a_reason_and_the_requester_reads_it(harness: Harness) -> None:
    """AC-303 (R56.4): Ben's take request is open. Ana declines it with "No": refused with 422 reason-required, and
    the request stays open. With "Cara already has the DE figures" it is declined, and Ben reads the reason."""
    request_id = await _asked(harness)
    request = await harness.service.readable(principal(ANA), request_id)
    with pytest.raises(ValidationFailed) as short:
        await harness.takes.decline(principal(ANA), request, reason="No")
    assert short.value.slug is ProblemType.REASON_REQUIRED
    assert harness.requests.rows[request_id].state is RequestState.OPEN

    await harness.takes.decline(
        principal(ANA), await harness.service.readable(principal(ANA), request_id), reason=REASON
    )
    seen = await harness.service.request_view(await harness.service.readable(principal(BEN), request_id))
    assert seen.request.state is RequestState.DECLINED
    assert seen.request.answer_text is not None
    assert seen.request.answer_text.text == REASON


async def test_accepting_one_request_withdraws_the_other_says_who_took_it_and_a_second_accept_changes_nothing(
    harness: Harness,
) -> None:
    """AC-306 (R56.5): Ben and Carl's agent both asked to take the unit. Ana accepts Ben's: the agent's request is
    withdrawn as taken by Ben, and Carl is told so. Ana's accept of the agent's request a moment later answers 409
    and changes nothing."""
    bens = await _asked(harness)
    agents = await _asked(harness, requester=CARL, agent=BENS_AGENT)
    await harness.takes.accept(principal(ANA), await harness.service.readable(principal(ANA), bens), note=None)
    assert harness.requests.rows[agents].state is RequestState.WITHDRAWN
    told = [item.summary for item in harness.inbox.rows.values() if (item.member_id, item.kind) == (CARL, "notice")]
    assert told == ["Your take request was withdrawn: taken by Ben"]
    accepted = len(harness.accepted)

    with pytest.raises(TransitionNotAllowed) as late:
        await harness.takes.accept(principal(ANA), await harness.service.readable(principal(ANA), agents), note=None)
    assert late.value.status == 409
    assert (harness.requests.rows[agents].state, len(harness.accepted)) == (RequestState.WITHDRAWN, accepted)
