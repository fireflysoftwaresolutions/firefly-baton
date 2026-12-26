"""An erasure is approved only for a member who is no longer active (R9.10, D579): approving one for an active member
answers 409 ``transition-not-allowed`` saying to deactivate the member first, and the request stays requested; a
refusal needs no deactivation. A member whose erasure is approved is not reactivated: privacy refuses the
reactivation with 409 naming the request (D584)."""

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.identity.domain.events import MemberReactivating
from baton_server.privacy.domain.requests import RequestKind, RequestState
from baton_server.shared.kernel.errors import Conflict
from packages.server.tests.unit.privacy.fakes import ORG, MemberRow, World, member
from packages.server.tests.unit.privacy.test_data_request_service import ADA, ANA, service


@pytest.fixture
def world() -> World:
    return World()


async def test_approving_the_erasure_of_an_active_member_answers_deactivate_first(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)

    with pytest.raises(Conflict) as refused:
        await service(world).answer(ADA, request.id, approve=True, reason=None)

    assert refused.value.slug is ProblemType.TRANSITION_NOT_ALLOWED
    assert "deactivate the member first" in refused.value.detail.lower()
    assert world.requests.rows[request.id].state is RequestState.REQUESTED
    assert world.types() == ["data_request.created"], "nothing approved, nothing journaled"
    assert world.notices.sent == []


async def test_a_deactivated_members_erasure_is_approved(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    world.people.people[member("ana")] = MemberRow("deactivated")

    answered = await service(world).answer(ADA, request.id, approve=True, reason=None)

    assert answered.state is RequestState.APPROVED


async def test_approving_the_erasure_of_a_member_already_erased_answers_transition_not_allowed(world: World) -> None:
    """A request asked while the job committed the member's erasure under another one: approving it would leave a
    request the job refuses every 30 s for ever."""
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    world.people.people[member("ana")] = MemberRow("erased")

    with pytest.raises(Conflict) as refused:
        await service(world).answer(ADA, request.id, approve=True, reason=None)

    assert refused.value.slug is ProblemType.TRANSITION_NOT_ALLOWED
    assert "already erased" in refused.value.detail.lower()
    assert world.requests.rows[request.id].state is RequestState.REQUESTED
    assert world.types() == ["data_request.created"]


async def test_an_active_members_erasure_is_still_refused_with_a_reason(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)

    refused = await service(world).answer(ADA, request.id, approve=False, reason="Your records are under audit.")

    assert refused.state is RequestState.REFUSED


async def test_a_member_whose_erasure_is_approved_is_not_reactivated(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    world.people.people[member("ana")] = MemberRow("deactivated")
    await service(world).answer(ADA, request.id, approve=True, reason=None)

    with pytest.raises(Conflict) as refused:
        await service(world).on_member_reactivating(MemberReactivating(ORG, member("ana")))

    assert refused.value.slug is ProblemType.TRANSITION_NOT_ALLOWED
    assert encode("dsr", request.id) in refused.value.detail


async def test_a_member_whose_erasure_waits_for_its_answer_is_reactivated(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    world.people.people[member("ana")] = MemberRow("deactivated")

    await service(world).on_member_reactivating(MemberReactivating(ORG, member("ana")))  # refuses nothing

    assert world.requests.rows[request.id].state is RequestState.REQUESTED, "the request still waits for its answer"


async def test_an_approval_reads_the_members_status_under_the_members_row_lock(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    world.people.people[member("ana")] = MemberRow("deactivated")

    await service(world).answer(ADA, request.id, approve=True, reason=None)

    assert world.people.locked == [member("ana")], "a reactivation holding the row is waited for"
