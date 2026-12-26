"""The person-confirmation gate in the command gateway and the channel (ADR 0047, D169): a device token's mutating
request is an agent until a confirmation of exactly that request is used in the write's own unit; a refusal stores
nothing under the idempotency key and names a new confirmation from a unit of its own; a used confirmation never
carries past its unit; console sessions, admin tokens and chat grants are never turned into the person by it."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from types import SimpleNamespace

import pytest
from pyfly.context.request_context import RequestContext
from pyfly.cqrs import Command, CommandHandler
from pyfly.cqrs.command.bus import DefaultCommandBus
from pyfly.cqrs.command.registry import HandlerRegistry
from pyfly.data import transactional
from pyfly.security import SecurityContextHolder
from starlette.requests import Request

from baton_protocol import canonical
from baton_protocol.problems import ProblemType
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.assignment import Channel, channel_of
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.confirmations import ConfirmableRequest, confirmed, needs_confirmation
from baton_server.shared.kernel.errors import DomainError, Forbidden, PersonRequired
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from baton_server.shared.web.commands import Answer, CommandGateway, body_digest
from baton_server.shared.web.principal import security_context_for
from baton_server.shared.web.security import (
    canonical_body,
    confirmable_operation,
    marked_for_confirmation,
    query_digest,
)
from packages.server.tests.unit.shared.test_command_gateway import MemoryGate
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager, memory_transactions

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
BEA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000000b")
DEVICE = Principal(
    org_id=ORG,
    kind=PrincipalKind.MEMBER,
    scopes=frozenset({Scope.READ, Scope.WORK}),
    trust=TrustLevel.DEVICE_CLI,
    surface=Surface.LOCAL,
    member_id=BEA,
    device_id=uuid.uuid4(),
    token_id=uuid.uuid4(),
    token_kind=TokenKind.DEVICE.value,
)
CONSOLE = dataclasses.replace(DEVICE, token_id=None, token_kind=None, device_id=None, console_session_id=uuid.uuid4())
ADMIN = dataclasses.replace(DEVICE, token_kind=TokenKind.ADMIN.value)
CHAT = dataclasses.replace(
    DEVICE,
    token_kind="oauth",  # noqa: S106 - the OAuth grant kind, which TokenKind does not name
    surface=Surface.CLAUDE_CONNECTORS,
    trust=TrustLevel.MCP_CONNECTOR,
)
PCF = "pcf_01jfb0q4z6x8n2m4k6h8g0f2d4"
ROUTE = "/v1/members/{member_id:typeid}/work-profile"
PATH = "/v1/members/mbr_01jfb0q4z6x8n2m4k6h8g0f2d4/work-profile"


@dataclass(frozen=True)
class SetCapacity(Command[dict[str, str]]):
    principal: Principal


class PersonOnlyHandler(CommandHandler[SetCapacity, dict[str, str]]):
    """A write only the person makes, as every person-only check is written: ``channel_of`` decides."""

    def __init__(self) -> None:
        super().__init__()
        self.channels: list[Channel] = []
        self.refuse_anyway = False

    @transactional
    async def do_handle(self, command: SetCapacity) -> dict[str, str]:
        channel = channel_of(command.principal)
        self.channels.append(channel)
        if channel is Channel.AGENT or self.refuse_anyway:
            raise PersonRequired("Set capacity yourself.", console_path="/me", command="baton me capacity")
        return {"capacity": "8"}


class FakeConfirmations:
    """The gate's rules over a set of approved ids: each serves one request; a refusal names a new confirmation."""

    def __init__(self, manager: MemoryTransactionManager) -> None:
        self._manager = manager
        self.approved: set[str] = set()
        self.used: list[ConfirmableRequest] = []
        self.refused: list[ConfirmableRequest] = []

    async def use(self, principal: Principal, request: ConfirmableRequest) -> bool:
        if request.presented not in self.approved:
            return False
        self.approved.discard(request.presented)
        self.used.append(request)
        return True

    async def refuse(self, principal: Principal, request: ConfirmableRequest, refused: PersonRequired) -> DomainError:
        self.refused.append(request)
        return Forbidden("confirm", slug=ProblemType.PERSON_CONFIRMATION_REQUIRED, extensions={"confirmation": {}})


@pytest.fixture
def manager() -> Iterator[MemoryTransactionManager]:
    RequestContext.init(request_id="req-1")
    with memory_transactions() as memory:
        yield memory
    RequestContext.clear()


def put(body: bytes, *, key: str = "k1", confirmation: str | None = None, query: bytes = b"") -> Request:
    headers = [(b"idempotency-key", key.encode())]
    if confirmation is not None:
        headers.append((b"x-baton-confirmation", confirmation.encode()))
    scope = {
        "type": "http",
        "method": "PUT",
        "path": PATH,
        "headers": headers,
        "query_string": query,
        "route": SimpleNamespace(path=ROUTE),
    }
    sent = False

    async def receive() -> dict[str, object]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


def gateway_of(handler: PersonOnlyHandler, idempotency: MemoryGate, gate: FakeConfirmations) -> CommandGateway:
    registry = HandlerRegistry()
    registry.register_command_handler(handler)
    return CommandGateway(DefaultCommandBus(registry), idempotency, gate)


def ok(result: dict[str, str]) -> Answer:
    return Answer(result)


async def send_as(principal: Principal, gateway: CommandGateway, request: Request) -> object:
    with SecurityContextHolder.using(security_context_for(principal)):
        return await gateway.send(request, SetCapacity(principal), ok)


async def test_a_confirmed_write_with_a_retry_key_writes_its_body_in_rfc_8785_form_once(
    manager: MemoryTransactionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The retry key's digest and the confirmation's binding read one form of the body: a push of 10,000 paths is
    written once, not once per reader and again to check that it can be."""
    written: list[object] = []
    encode = canonical._encode  # every RFC 8785 form is written from its top value here

    def counting(value: object, out: list[str], depth: int) -> None:
        if depth == 0:
            written.append(value)
        encode(value, out, depth)

    monkeypatch.setattr(canonical, "_encode", counting)
    handler, idempotency, gate = PersonOnlyHandler(), MemoryGate(manager), FakeConfirmations(manager)
    gate.approved.add(PCF)

    await send_as(
        marked_for_confirmation(DEVICE, "PUT"),
        gateway_of(handler, idempotency, gate),
        put(b'{"capacity": 8}', confirmation=PCF),
    )

    assert [value for value in written if value == {"capacity": 8}] == [{"capacity": 8}]
    assert [request.body_sha256 for request in gate.used] == [canonical_body(b'{"capacity":8}')[0]]


async def test_a_device_tokens_person_only_write_changes_nothing_and_names_a_new_confirmation(
    manager: MemoryTransactionManager,
) -> None:
    handler, idempotency, gate = PersonOnlyHandler(), MemoryGate(manager), FakeConfirmations(manager)
    marked = marked_for_confirmation(DEVICE, "PUT")

    with pytest.raises(Forbidden) as refused:
        await send_as(marked, gateway_of(handler, idempotency, gate), put(b'{ "capacity": 8, "base_version": 3 }'))

    assert refused.value.slug is ProblemType.PERSON_CONFIRMATION_REQUIRED
    assert handler.channels == [Channel.AGENT]
    assert manager.outcomes() == ["rollback", "commit"]  # the write rolls back; the confirmation commits alone
    ((_, stored),) = idempotency.rows.values()
    assert stored is None  # nothing under the key, so the confirmed retry runs the write
    (binding,) = gate.refused
    assert (binding.operation, binding.method, binding.path, binding.presented) == ("setMemberWork", "PUT", PATH, None)
    assert binding.body == {"capacity": 8, "base_version": 3}
    assert binding.body_sha256 == canonical_body(b'{"base_version":3,"capacity":8}')[0]


async def test_the_retry_with_an_approved_confirmation_is_the_persons_write_once(
    manager: MemoryTransactionManager,
) -> None:
    handler, idempotency, gate = PersonOnlyHandler(), MemoryGate(manager), FakeConfirmations(manager)
    gateway = gateway_of(handler, idempotency, gate)
    marked = marked_for_confirmation(DEVICE, "PUT")
    gate.approved.add(PCF)

    answered = await send_as(marked, gateway, put(b'{"capacity": 8}', confirmation=PCF))

    assert json.loads(bytes(answered.body)) == {"capacity": "8"}  # type: ignore[attr-defined]
    assert handler.channels == [Channel.PERSON]
    assert [request.presented for request in gate.used] == [PCF]
    # The confirmation is good only inside the unit that used it: after it, and in a second command of the same
    # request, the device token is an agent again.
    assert channel_of(marked) is Channel.AGENT
    with pytest.raises(Forbidden) as second:
        await send_as(marked, gateway, put(b'{"capacity": 9}', key="k2", confirmation=PCF))
    assert second.value.slug is ProblemType.PERSON_CONFIRMATION_REQUIRED
    assert handler.channels == [Channel.PERSON, Channel.AGENT]


async def test_a_confirmation_the_gate_does_not_accept_changes_nothing_and_names_a_new_one(
    manager: MemoryTransactionManager,
) -> None:
    handler, gate = PersonOnlyHandler(), FakeConfirmations(manager)
    marked = marked_for_confirmation(DEVICE, "PUT")

    with pytest.raises(Forbidden) as refused:
        await send_as(marked, gateway_of(handler, MemoryGate(manager), gate), put(b"{}", confirmation="pcf_forged"))

    assert refused.value.slug is ProblemType.PERSON_CONFIRMATION_REQUIRED
    assert handler.channels == [Channel.AGENT]
    assert [request.presented for request in gate.refused] == ["pcf_forged"]


async def test_a_used_confirmation_whose_write_still_needs_the_person_answers_person_required(
    manager: MemoryTransactionManager,
) -> None:
    handler, gate = PersonOnlyHandler(), FakeConfirmations(manager)
    handler.refuse_anyway = True
    gate.approved.add(PCF)

    with pytest.raises(PersonRequired):
        await send_as(
            marked_for_confirmation(DEVICE, "PUT"),
            gateway_of(handler, MemoryGate(manager), gate),
            put(b"{}", confirmation=PCF),
        )

    assert gate.refused == []  # no second confirmation for a request baton cannot confirm


@pytest.mark.parametrize("principal", [CONSOLE, ADMIN], ids=["console session", "admin token"])
async def test_a_console_session_and_an_admin_token_need_no_confirmation(
    manager: MemoryTransactionManager, principal: Principal
) -> None:
    handler, gate = PersonOnlyHandler(), FakeConfirmations(manager)

    await send_as(marked_for_confirmation(principal, "PUT"), gateway_of(handler, MemoryGate(manager), gate), put(b"{}"))

    assert handler.channels == [Channel.PERSON]
    assert gate.refused == gate.used == []


def test_only_a_device_tokens_mutating_request_waits_for_a_confirmation() -> None:
    """AC-342 (in part: confirmation bound to its one request): Agent and admin tokens never reach a confirmation."""
    assert needs_confirmation(marked_for_confirmation(DEVICE, "PATCH"))
    assert not needs_confirmation(marked_for_confirmation(DEVICE, "GET"))
    assert channel_of(marked_for_confirmation(DEVICE, "GET")) is Channel.PERSON  # reads keep the device as the person
    assert not marked_for_confirmation(CONSOLE, "POST").confirmation_required
    assert not marked_for_confirmation(ADMIN, "POST").confirmation_required
    assert not marked_for_confirmation(CHAT, "POST").confirmation_required


def test_a_chat_grant_without_a_confirmed_tool_stays_an_agent_for_person_only_writes() -> None:
    assert channel_of(CHAT) is Channel.AGENT
    with confirmed(CHAT):  # even a used confirmation is no way for a chat grant to become the person
        assert channel_of(CHAT) is Channel.AGENT
    marked = marked_for_confirmation(DEVICE, "POST")
    with confirmed(dataclasses.replace(DEVICE, token_id=uuid.uuid4())):  # another token's confirmation
        assert channel_of(marked) is Channel.AGENT
    with confirmed(marked):
        assert channel_of(marked) is Channel.PERSON
    assert channel_of(marked) is Channel.AGENT


def test_the_query_digest_is_the_same_for_the_same_parameters_and_differs_for_another_target() -> None:
    project = "project=prj_01jfb0q4z6x8n2m4k6h8g0f2d4"
    assert query_digest(f"{project}&team=t") == query_digest(f"team=t&{project}")
    assert query_digest(project) != query_digest("project=prj_01jfb0q4z6x8n2m4k6h8g0f2d5")
    assert query_digest("") != query_digest(project)


def test_the_body_digest_is_of_the_rfc_8785_form_and_a_body_baton_cannot_bind_has_none() -> None:
    assert canonical_body(b'{"b": 1, "a": [true, null]}')[0] == canonical_body(b'{"a":[true,null],"b":1}')[0]
    assert canonical_body(b'{"a": 1}')[0] != canonical_body(b'{"a": 2}')[0]
    assert canonical_body(b'{"capacity": 1.5}')[0] == hashlib.sha256(b'{"capacity":1.5}').digest()
    assert canonical_body(b"not json") == (None, None)


def test_one_body_with_keys_b_a_and_1_0_binds_the_confirmation_of_a_b_and_1() -> None:
    """AC-509 (R50.4): Hashed JSON is canonical: the person confirmation and the retry key read {"b": 2, "a": 1.0}
    and {"a": 1, "b": 2} as one body, the SHA-256 of its RFC 8785 form."""
    form = hashlib.sha256(b'{"a":1,"b":2}').digest()

    assert canonical_body(b'{"b": 2, "a": 1.0}') == (form, {"a": 1, "b": 2})
    assert canonical_body(b'{"a":1,"b":2}')[0] == form
    assert body_digest(b'{"b": 2, "a": 1.0}') == body_digest(b'{"a":1,"b":2}') == form


@pytest.mark.parametrize(
    "body",
    [b'{"a": {"b": 1, "b": 2}}', b'{"a": 1e400}', b'{"a": 9007199254740992}', b"[" * 100_000 + b"]" * 100_000],
    ids=["nested-duplicate", "1e400", "2-to-53", "100000-deep"],
)
def test_a_body_without_a_full_rfc_8785_form_is_not_confirmable_and_its_retry_key_is_of_its_bytes(body: bytes) -> None:
    assert canonical_body(body) == (None, None)
    assert body_digest(body) == hashlib.sha256(body).digest()


def test_the_operation_comes_from_the_route_template_and_only_confirmable_ones_have_one() -> None:
    assert confirmable_operation("PUT", ROUTE) == "setMemberWork"
    assert confirmable_operation("POST", "/v1/items/{item_id}:take") == "takeItem"
    assert confirmable_operation("GET", ROUTE) is None
    assert confirmable_operation("POST", "/v1/projects/{project_id}/grants/{member_id}:revoke") == "revokeProjectGrant"
    assert confirmable_operation("DELETE", "/v1/projects/{project_id}/grants/{member_id}") == "deleteProjectGrant"
    assert confirmable_operation("POST", "/v1/results/{result_id}:approve") == "approveResult"
    assert confirmable_operation("POST", "/v1/runs/{run_id}/steps/{step_id}:approve") == "approveStep"
    assert confirmable_operation("DELETE", "/v1/comments/{comment_id}") is None
