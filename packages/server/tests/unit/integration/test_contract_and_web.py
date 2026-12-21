"""The operation table from contracts/openapi.yaml, problem details, redaction, and the idempotent command runner."""

import datetime as dt
import json
import logging
import uuid
from collections.abc import Awaitable, Callable

import pytest
from starlette.requests import Request

from baton_server.integration.rest.contract import (
    ContractError,
    Operation,
    OperationTable,
    contract_path,
    require_scopes,
)
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, DomainError, Forbidden, Unauthorized
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from baton_server.shared.web.commands import Answer, Commands
from baton_server.shared.web.problems import problem_response
from baton_server.shared.web.security import RedactingFilter, TokenBucketLimiter, redact
from packages.server.tests.unit.shared.uow import InlineUnitOfWork

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")


def principal(*scopes: Scope) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(scopes),
        trust=TrustLevel.DEVICE_CLI,
        surface=Surface.LOCAL,
        member_id=uuid.uuid4(),
        token_id=uuid.uuid4(),
    )


def test_every_contract_operation_declares_its_authorization() -> None:
    table = OperationTable.load(contract_path())
    assert len(table) >= 170
    meta = table.by_template("GET", "/v1/meta")
    assert meta is not None
    assert meta.public
    claims = table.match("POST", "/v1/claims")
    assert claims is not None
    assert claims.operation_id == "createClaim"
    release = table.match("POST", "/v1/claims/clm_01jfb0q4z6x8n2m4k6h8g0f2d4:release")
    assert release is not None
    assert release.operation_id == "releaseClaim"


def test_a_served_route_outside_the_contract_stops_the_server() -> None:
    table = OperationTable.load(contract_path())
    table.require_routes([("GET", "/v1/meta"), ("POST", "/v1/claims")])
    with pytest.raises(ContractError, match="GET /v1/secret-admin"):
        table.require_routes([("GET", "/v1/secret-admin")])


def test_scopes_are_required_and_public_operations_need_none() -> None:
    operation = Operation("createClaim", "POST", "/v1/claims", frozenset({Scope.CLAIMS}), "contributor")
    require_scopes(operation, principal(Scope.CLAIMS, Scope.READ))
    with pytest.raises(Forbidden) as missing:
        require_scopes(operation, principal(Scope.READ))
    assert missing.value.slug == "insufficient-scope"
    with pytest.raises(Unauthorized):
        require_scopes(operation, None)
    require_scopes(Operation("getMeta", "GET", "/v1/meta", frozenset(), "public"), None)


def request(headers: dict[str, str] | None = None, body: bytes = b"") -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/claims",
        "headers": [(key.lower().encode(), value.encode()) for key, value in (headers or {}).items()],
        "query_string": b"",
        "state": {},
    }
    sent = False

    async def receive() -> dict[str, object]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


def test_a_domain_error_becomes_problem_details_without_internals() -> None:
    error = Conflict(
        __import__("baton_protocol.problems", fromlist=["ProblemType"]).ProblemType.CLAIM_NO_LONGER_HELD,
        "The claim is no longer held with this token.",
        extensions={"claim_state": "expired", "successor_claim": None},
    )
    response = problem_response(error, request({"X-Request-Id": "req-42"}))
    body = json.loads(bytes(response.body))
    assert response.status_code == 409
    assert response.media_type == "application/problem+json"
    assert body["type"] == "https://baton.firefly.dev/problems/claim-no-longer-held"
    assert body["instance"] == "req-42"
    assert body["claim_state"] == "expired"
    assert "successor_claim" not in body


@pytest.mark.parametrize(
    ("line", "secret"),
    [
        ("token btn_dev_" + "A" * 43 + "_BBBBBB used", "btn_dev_" + "A" * 43),
        ("Authorization: Bearer abc.def", "abc.def"),
        ("GET /auth/callback?code=s3cr3t&state=xyz", "s3cr3t"),
        ("jwt eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJhbmEifQ.c2lnbmF0dXJl", "eyJzdWIiOiJhbmEifQ"),
    ],
)
def test_logs_never_carry_tokens_or_oauth_secrets(line: str, secret: str) -> None:
    assert secret not in redact(line)
    record = logging.LogRecord("baton", logging.INFO, __file__, 1, "%s", (line,), None)
    RedactingFilter().filter(record)
    assert secret not in record.getMessage()


async def test_the_token_bucket_refuses_past_its_limit_and_refills() -> None:
    clock = [0.0]
    limiter = TokenBucketLimiter(monotonic=lambda: clock[0])
    window = dt.timedelta(minutes=10)
    for _ in range(10):
        assert await limiter.allow("device-code:198.51.100.4", limit=10, per=window) is None
    wait = await limiter.allow("device-code:198.51.100.4", limit=10, per=window)
    assert wait is not None
    assert wait > 0
    assert await limiter.allow("device-code:198.51.100.5", limit=10, per=window) is None
    clock[0] += 60
    assert await limiter.allow("device-code:198.51.100.4", limit=10, per=window) is None


class MemoryGate:
    def __init__(self) -> None:
        self.rows: dict[tuple[object, ...], tuple[bytes, Answer | None]] = {}
        self.stored_secrets: list[object] = []

    async def begin(
        self, org_id: object, principal_id: object, key: str, method: str, route: str, body_sha256: bytes
    ) -> Answer | None:
        row = self.rows.get((org_id, principal_id, key))
        if row is None:
            self.rows[(org_id, principal_id, key)] = (body_sha256, None)
            return None
        if row[0] != body_sha256:
            from baton_protocol.problems import ProblemType
            from baton_server.shared.kernel.errors import ValidationFailed

            raise ValidationFailed("reused", slug=ProblemType.IDEMPOTENCY_KEY_REUSE)
        return row[1]

    async def complete(
        self,
        org_id: object,
        principal_id: object,
        key: str,
        method: str,
        route: str,
        body_sha256: bytes,
        answer: Answer,
        secret_fields: object,
    ) -> None:
        body = {k: v for k, v in (answer.body or {}).items() if k not in set(secret_fields)}  # type: ignore[call-overload]
        self.rows[(org_id, principal_id, key)] = (body_sha256, Answer(body, answer.status, answer.headers))


def authenticated(req: Request, who: Principal) -> Request:
    req.scope["state"]["principal"] = who
    return req


async def test_a_replayed_command_returns_the_first_answer_without_running_again() -> None:
    runs: list[int] = []

    async def work() -> Answer:
        runs.append(1)
        return Answer({"id": "clm_x", "secret": "s"}, 201)

    commands = Commands(InlineUnitOfWork(), MemoryGate())
    who = principal(Scope.CLAIMS)
    first = await commands.command(
        authenticated(request({"Idempotency-Key": "k1"}, b'{"a": 1}'), who), work, secret_fields=["secret"]
    )
    again = await commands.command(authenticated(request({"Idempotency-Key": "k1"}, b'{ "a" : 1 }'), who), work)
    assert runs == [1]
    assert first.status_code == again.status_code == 201
    assert again.headers["Idempotency-Replayed"] == "true"
    assert json.loads(bytes(again.body)) == {"id": "clm_x"}


async def test_the_same_key_with_another_body_is_refused() -> None:
    async def work() -> Answer:
        return Answer({"ok": True})

    commands = Commands(InlineUnitOfWork(), MemoryGate())
    who = principal(Scope.CLAIMS)
    await commands.command(authenticated(request({"Idempotency-Key": "k1"}, b'{"a": 1}'), who), work)
    with pytest.raises(DomainError) as refused:
        await commands.command(authenticated(request({"Idempotency-Key": "k1"}, b'{"a": 2}'), who), work)
    assert refused.value.slug == "idempotency-key-reuse"


async def test_a_refusal_records_its_aftermath_in_a_separate_unit() -> None:
    recorded: list[str] = []

    async def aftermath() -> None:
        recorded.append("access.refused")

    async def work() -> Answer:
        raise Forbidden("no").recording(aftermath)

    uow = InlineUnitOfWork()
    commands = Commands(uow, MemoryGate())
    with pytest.raises(Forbidden):
        await commands.command(authenticated(request(), principal(Scope.CLAIMS)), work)
    assert recorded == ["access.refused"]
    assert len(uow.settings) == 2


Work = Callable[[], Awaitable[Answer]]
