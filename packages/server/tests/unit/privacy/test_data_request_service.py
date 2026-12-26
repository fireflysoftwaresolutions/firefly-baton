"""Asking, reading, answering, the link and the download, on in-memory ports: who may do what, what is journaled and
what the member's inbox is told."""

import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.privacy.application.services import DataRequestService
from baton_server.privacy.domain.requests import RequestKind, RequestState
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    NotFound,
    PersonRequired,
    TransitionNotAllowed,
    ValidationFailed,
)
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.privacy.fakes import MemberRow, World, member, person
from packages.server.tests.unit.shared.clock import START

ANA = person("ana")
BEN = person("ben")
ANA_AGENT = person("ana", token_kind="session")  # noqa: S106 - a token kind, not a secret
ADA = person("ada", role=OrgRole.ADMIN, stepped_up=START + dt.timedelta(minutes=10))
ADA_STALE = person("ada", role=OrgRole.ADMIN)
AUDITOR = person("ben", role=OrgRole.AUDITOR)
AUDITOR_AGENT = person("ben", role=OrgRole.AUDITOR, token_kind="session")  # noqa: S106 - a token kind, not a secret
ADMIN_AGENT = person("ada", role=OrgRole.ADMIN, token_kind="session")  # noqa: S106 - a token kind, not a secret


@pytest.fixture
def world() -> World:
    return World()


def service(world: World) -> DataRequestService:
    return DataRequestService(world.requests, world.people, world.notices, world.journal, world.clock)


async def completed_export(world: World) -> uuid.UUID:
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    stored = world.requests.rows[request.id]
    stored.start()
    stored.complete(START)
    world.requests.artifacts[request.id] = b'{"format":"baton-member-export"}'
    return request.id


async def test_a_member_asks_for_their_own_export_journaled_with_their_id_and_reason_text(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, "  for my records ")
    assert (request.member_id, request.requested_by_member_id, request.state) == (
        member("ana"),
        member("ana"),
        RequestState.REQUESTED,
    )
    (entry,) = world.entries()
    assert (entry.type, entry.payload["member"]) == ("data_request.created", str(member("ana")))
    (text,) = world.store.texts.values()
    assert (text.field, text.body, text.author_member_id) == ("reason", "for my records", member("ana"))


async def test_only_an_admin_asks_for_another_members_data(world: World) -> None:
    with pytest.raises(Forbidden):
        await service(world).ask(BEN, RequestKind.EXPORT, member("ana"), None)
    request = await service(world).ask(ADA, RequestKind.ERASURE, member("ana"), None)
    assert (request.member_id, request.requested_by_member_id) == (member("ana"), member("ada"))


async def test_an_agent_holding_an_admins_token_cannot_ask_for_another_members_export(world: World) -> None:
    """Asking for another member's data is the admin's own act; refused before the open request is read, the 403
    tells the agent nothing of who already asked."""
    await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    for kind in (RequestKind.EXPORT, RequestKind.ERASURE):
        with pytest.raises(PersonRequired):
            await service(world).ask(ADMIN_AGENT, kind, member("ana"), None)
    assert len(world.requests.rows) == 1
    own = await service(world).ask(ADMIN_AGENT, RequestKind.EXPORT, None, None)
    assert own.member_id == member("ada")


async def test_an_agent_holding_an_admins_token_learns_nothing_of_whether_a_member_exists(world: World) -> None:
    """The person check comes before the member lookup: an unknown member answers the agent 403 ``person-required``,
    as a known one does, never 404, so an agent cannot probe which member ids exist."""
    with pytest.raises(PersonRequired):
        await service(world).ask(ADMIN_AGENT, RequestKind.EXPORT, member("nobody"), None)


async def test_an_unknown_member_answers_404(world: World) -> None:
    with pytest.raises(NotFound):
        await service(world).ask(ADA, RequestKind.EXPORT, member("nobody"), None)


async def test_a_second_open_request_of_the_same_kind_answers_409_another_kind_is_fine(world: World) -> None:
    await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    with pytest.raises(TransitionNotAllowed):
        await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    assert len(world.requests.rows) == 2


async def test_an_erased_member_cannot_be_erased_again(world: World) -> None:
    world.people.people[member("ben")].status = "erased"
    with pytest.raises(TransitionNotAllowed):
        await service(world).ask(ADA, RequestKind.ERASURE, member("ben"), None)


async def test_an_agent_cannot_ask_for_its_members_erasure(world: World) -> None:
    with pytest.raises(PersonRequired):
        await service(world).ask(ANA_AGENT, RequestKind.ERASURE, None, None)
    assert world.requests.rows == {}


async def test_members_list_their_own_requests_admins_and_auditors_everyones(world: World) -> None:
    await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    world.clock.advance(minutes=1)
    await service(world).ask(BEN, RequestKind.EXPORT, None, None)
    page = PageRequest.of(50, None)
    assert [r.member_id for r in (await service(world).list(ANA, page)).items] == [member("ana")]
    assert [r.member_id for r in (await service(world).list(ADA, page)).items] == [member("ben"), member("ana")]
    assert len((await service(world).list(AUDITOR, page)).items) == 2


async def test_an_agent_holding_an_auditors_or_admins_token_lists_only_its_members_own_requests(world: World) -> None:
    await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    world.clock.advance(minutes=1)
    await service(world).ask(BEN, RequestKind.EXPORT, None, None)
    page = PageRequest.of(50, None)
    assert [r.member_id for r in (await service(world).list(AUDITOR_AGENT, page)).items] == [member("ben")]
    assert (await service(world).list(ADMIN_AGENT, page)).items == []


async def test_an_admins_token_and_an_auditors_device_cli_list_and_read_every_members_requests(world: World) -> None:
    """The admin token and the device CLI act as the person: like the console, they read every member's requests."""
    admin_token = person("ada", role=OrgRole.ADMIN, token_kind="admin")  # noqa: S106 - a token kind, not a secret
    auditor_cli = person("ben", role=OrgRole.AUDITOR, token_kind="device")  # noqa: S106 - a token kind, not a secret
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    page = PageRequest.of(50, None)
    for principal in (admin_token, auditor_cli):
        assert [r.member_id for r in (await service(world).list(principal, page)).items] == [member("ana")]
        assert (await service(world).readable(principal, request.id)).id == request.id


async def test_an_agent_holding_an_auditors_token_reads_another_members_request_as_unknown(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    with pytest.raises(NotFound):
        await service(world).readable(AUDITOR_AGENT, request.id)
    assert (await service(world).readable(AUDITOR, request.id)).id == request.id


async def test_another_members_request_reads_as_unknown(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    with pytest.raises(NotFound):
        await service(world).readable(BEN, request.id)
    assert (await service(world).readable(ADA, request.id)).id == request.id


async def test_answering_needs_a_recent_sign_in(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    with pytest.raises(Forbidden) as refused:
        await service(world).answer(ADA_STALE, request.id, approve=True, reason=None)
    assert refused.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED
    assert world.requests.rows[request.id].state is RequestState.REQUESTED


async def test_an_approval_during_a_legal_hold_answers_legal_hold(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    world.people.people[member("ana")] = MemberRow("deactivated")  # an erasure is approved once deactivated (D579)
    world.people.organization_row.legal_hold = True
    with pytest.raises(Conflict) as held:
        await service(world).answer(ADA, request.id, approve=True, reason=None)
    assert held.value.slug is ProblemType.LEGAL_HOLD
    assert world.requests.rows[request.id].state is RequestState.REQUESTED


async def test_an_approval_is_journaled_and_told_to_the_member(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    world.people.people[member("ana")] = MemberRow("deactivated")  # an erasure is approved once deactivated (D579)
    answered = await service(world).answer(ADA, request.id, approve=True, reason=None)
    assert (answered.state, answered.approved_by_member_id) == (RequestState.APPROVED, member("ada"))
    assert world.types() == ["data_request.created", "data_request.approved"]
    (notice,) = world.notices.sent
    assert (notice.member_id, notice.request_id, notice.reason) == (member("ana"), request.id, None)
    assert "approved" in notice.summary


async def test_a_refusal_needs_a_reason_which_the_member_reads(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    with pytest.raises(ValidationFailed) as missing:
        await service(world).answer(ADA, request.id, approve=False, reason="   ")
    assert missing.value.slug is ProblemType.REASON_REQUIRED
    refused = await service(world).answer(ADA, request.id, approve=False, reason="Your records are under audit.")
    assert refused.state is RequestState.REFUSED
    (notice,) = world.notices.sent
    assert (notice.reason, notice.reason_author_member_id) == ("Your records are under audit.", member("ada"))
    assert world.store.texts[refused.refusal_text_id].body == "Your records are under audit."  # type: ignore[index]


async def test_an_export_is_not_answered(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    with pytest.raises(TransitionNotAllowed):
        await service(world).answer(ADA, request.id, approve=True, reason=None)


async def test_the_member_downloads_once_with_the_link_and_the_artifact_goes(world: World) -> None:
    request_id = await completed_export(world)
    _, reference = await service(world).issue_link(ANA, request_id)
    assert world.requests.rows[request_id].artifact_ref_hash == reference.digest
    content = await service(world).download(ANA, request_id, reference.text)
    assert content == b'{"format":"baton-member-export"}'
    assert request_id not in world.requests.artifacts
    assert world.types()[-1] == "data_request.downloaded"
    with pytest.raises(NotFound):
        await service(world).download(ANA, request_id, reference.text)


async def test_a_replaced_link_stops_working(world: World) -> None:
    request_id = await completed_export(world)
    _, first = await service(world).issue_link(ANA, request_id)
    _, second = await service(world).issue_link(ANA, request_id)
    with pytest.raises(NotFound):
        await service(world).download(ANA, request_id, first.text)
    assert await service(world).download(ANA, request_id, second.text)


async def test_nobody_else_gets_a_link_or_the_download_not_even_an_admin(world: World) -> None:
    request_id = await completed_export(world)
    with pytest.raises(NotFound):
        await service(world).issue_link(ADA, request_id)
    _, reference = await service(world).issue_link(ANA, request_id)
    for caller in (ADA, BEN):
        with pytest.raises(NotFound):
            await service(world).download(caller, request_id, reference.text)
    assert request_id in world.requests.artifacts


async def test_an_agent_holding_the_members_token_cannot_download(world: World) -> None:
    request_id = await completed_export(world)
    _, reference = await service(world).issue_link(ANA, request_id)
    with pytest.raises(NotFound):
        await service(world).download(ANA_AGENT, request_id, reference.text)
    with pytest.raises(PersonRequired):
        await service(world).issue_link(ANA_AGENT, request_id)
    assert request_id in world.requests.artifacts, "the person can still download it"
    assert await service(world).download(ANA, request_id, reference.text)


async def test_a_malformed_reference_answers_404_without_touching_the_request(world: World) -> None:
    request_id = await completed_export(world)
    await service(world).issue_link(ANA, request_id)
    with pytest.raises(NotFound):
        await service(world).download(ANA, request_id, "not-a-reference")
    assert world.requests.rows[request_id].downloaded_at is None
