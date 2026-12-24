"""The command gateway: one unit per call with the idempotency check, the bus send and the stored answer; retries
from the start on transient database failures; a refusal's aftermath in its own unit after the rollback."""

import json
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

import pytest
from pyfly.context.request_context import RequestContext
from pyfly.cqrs import Command, CommandHandler
from pyfly.cqrs.command.bus import DefaultCommandBus
from pyfly.cqrs.command.registry import HandlerRegistry
from pyfly.data import transactional
from pyfly.security import SecurityContextHolder
from starlette.requests import Request

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, ValidationFailed, with_aftermath
from baton_server.shared.kernel.idempotency import IdempotencyRequest, StoredResponse
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from baton_server.shared.persistence.retryable import SerializationFailure
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import security_context_for
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager, memory_transactions

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
WHO = Principal(
    org_id=ORG,
    kind=PrincipalKind.MEMBER,
    scopes=frozenset({Scope.CLAIMS}),
    trust=TrustLevel.DEVICE_CLI,
    surface=Surface.LOCAL,
    member_id=uuid.uuid4(),
    token_id=uuid.uuid4(),
)


@dataclass(frozen=True)
class Grant(Command[dict[str, str]]):
    principal: Principal
    path: str


class GrantHandler(CommandHandler[Grant, dict[str, str]]):
    def __init__(self) -> None:
        super().__init__()
        self.runs = 0
        self.failures_left = 0
        self.refusal: Exception | None = None

    @transactional
    async def do_handle(self, command: Grant) -> dict[str, str]:
        self.runs += 1
        if self.failures_left:
            self.failures_left -= 1
            raise SerializationFailure
        if self.refusal is not None:
            raise self.refusal
        return {"id": "clm_x", "path": command.path, "secret": "btn-plain-secret"}


class MemoryGate:
    """The idempotency store's rules over a dict; a row whose answer was never stored reads as a new call, as the
    row of a rolled-back unit does in PostgreSQL."""

    def __init__(self, manager: MemoryTransactionManager) -> None:
        self._manager = manager
        self.rows: dict[tuple[object, ...], tuple[IdempotencyRequest, StoredResponse | None]] = {}

    async def begin(self, request: IdempotencyRequest) -> StoredResponse | None:
        row = self.rows.get((request.org_id, request.principal_id, request.key))
        if row is None:
            self.rows[(request.org_id, request.principal_id, request.key)] = (request, None)
            return None
        if (row[0].method, row[0].route, row[0].body_sha256) != (request.method, request.route, request.body_sha256):
            raise ValidationFailed("reused", slug=ProblemType.IDEMPOTENCY_KEY_REUSE)
        return row[1]

    async def complete(
        self, request: IdempotencyRequest, response: StoredResponse, *, secret_fields: Iterable[str] = ()
    ) -> None:
        body = {k: v for k, v in response.body.items() if k not in set(secret_fields)}
        self.rows[(request.org_id, request.principal_id, request.key)] = (
            request,
            StoredResponse(response.status_code, body, response.headers),
        )


@pytest.fixture
def manager() -> Iterator[MemoryTransactionManager]:
    RequestContext.init(request_id="req-1")
    with memory_transactions() as memory, SecurityContextHolder.using(security_context_for(WHO)):
        yield memory
    RequestContext.clear()


def request(key: str | None, body: bytes) -> Request:
    headers = [(b"idempotency-key", key.encode())] if key else []
    scope = {"type": "http", "method": "POST", "path": "/v1/claims", "headers": headers, "query_string": b""}
    sent = False

    async def receive() -> dict[str, object]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


def gateway_with(handler: GrantHandler, gate: MemoryGate) -> CommandGateway:
    registry = HandlerRegistry()
    registry.register_command_handler(handler)
    return CommandGateway(DefaultCommandBus(registry), gate)


def created(result: dict[str, str]) -> Answer:
    return Answer(result, 201)


async def test_a_replay_returns_the_first_answer_without_running_the_handler_again(
    manager: MemoryTransactionManager,
) -> None:
    handler, gate = GrantHandler(), MemoryGate(manager)
    gateway = gateway_with(handler, gate)
    first = await gateway.send(request("k1", b'{"a": 1}'), Grant(WHO, "src/a.py"), created, omit=["secret"])
    again = await gateway.send(request("k1", b'{ "a" : 1 }'), Grant(WHO, "src/a.py"), created)
    assert handler.runs == 1
    assert first.status_code == again.status_code == 201
    assert "idempotency-replayed" not in first.headers
    assert again.headers["idempotency-replayed"] == "true"
    assert json.loads(bytes(again.body)) == {"id": "clm_x", "path": "src/a.py"}
    assert manager.outcomes() == ["commit", "commit"]


async def test_the_same_key_with_another_body_is_refused(manager: MemoryTransactionManager) -> None:
    """AC-250 (in part: replay of the first answer): A retried command with another body is refused."""
    gateway = gateway_with(GrantHandler(), MemoryGate(manager))
    await gateway.send(request("k1", b'{"a": 1}'), Grant(WHO, "src/a.py"), created)
    with pytest.raises(ValidationFailed) as refused:
        await gateway.send(request("k1", b'{"a": 2}'), Grant(WHO, "src/a.py"), created)
    assert refused.value.slug is ProblemType.IDEMPOTENCY_KEY_REUSE


async def test_a_transient_failure_runs_the_whole_unit_again(manager: MemoryTransactionManager) -> None:
    handler = GrantHandler()
    handler.failures_left = 2
    gateway = gateway_with(handler, MemoryGate(manager))
    answer = await gateway.send(request("k2", b"{}"), Grant(WHO, "src/b.py"), created)
    assert answer.status_code == 201
    assert handler.runs == 3
    assert manager.outcomes() == ["rollback", "rollback", "commit"]


async def test_a_refusal_rolls_back_and_its_aftermath_commits_in_a_second_unit(
    manager: MemoryTransactionManager,
) -> None:
    """AC-477 (in part: the retry with the same idempotency key): A state change and its journal entry commit
    together."""
    recorded: list[str] = []

    async def aftermath() -> None:
        recorded.append("claim.break_refused")

    handler = GrantHandler()
    handler.refusal = with_aftermath(Forbidden("no"), aftermath)
    gateway = gateway_with(handler, MemoryGate(manager))
    with pytest.raises(Forbidden):
        await gateway.send(request(None, b"{}"), Grant(WHO, "src/c.py"), created)
    assert recorded == ["claim.break_refused"]
    assert manager.outcomes() == ["rollback", "commit"]


def mcp_call(key: str, arguments_digest: bytes) -> IdempotencyRequest:
    return IdempotencyRequest(
        org_id=ORG,
        principal_id=WHO.token_id or uuid.uuid4(),
        key=key,
        method="MCP",
        route="mcp:baton_claim",
        body_sha256=arguments_digest,
    )


async def test_run_without_a_request_replays_the_first_answer_of_the_same_call(
    manager: MemoryTransactionManager,
) -> None:
    handler, gate = GrantHandler(), MemoryGate(manager)
    gateway = gateway_with(handler, gate)
    first, first_replayed = await gateway.run(
        Grant(WHO, "src/a.py"), created, call=mcp_call("m1", b"args"), omit=["secret"]
    )
    again, again_replayed = await gateway.run(Grant(WHO, "src/a.py"), created, call=mcp_call("m1", b"args"))
    assert handler.runs == 1
    assert (first_replayed, again_replayed) == (False, True)
    assert first.body == {"id": "clm_x", "path": "src/a.py", "secret": "btn-plain-secret"}
    assert again.body == {"id": "clm_x", "path": "src/a.py"}


async def test_run_refuses_the_same_key_with_other_arguments(manager: MemoryTransactionManager) -> None:
    gateway = gateway_with(GrantHandler(), MemoryGate(manager))
    await gateway.run(Grant(WHO, "src/a.py"), created, call=mcp_call("m2", b"one"))
    with pytest.raises(ValidationFailed) as refused:
        await gateway.run(Grant(WHO, "src/a.py"), created, call=mcp_call("m2", b"two"))
    assert refused.value.slug is ProblemType.IDEMPOTENCY_KEY_REUSE
