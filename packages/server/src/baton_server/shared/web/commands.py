"""Sending a mutating request's command in one unit of work, with its idempotency key in the same transaction
(ADR 0014, ADR 0028).

Controllers, the MCP tools and the hook endpoints send every mutating command through ``CommandGateway.send``. It
opens one ``READ COMMITTED`` unit with pyfly's ``TransactionTemplate``; inside it, ``Idempotency-Key`` is checked
first (a replay returns the stored answer with ``Idempotency-Replayed: true``; the same key with another request
answers 422), then the command goes on pyfly's ``CommandBus`` (the handler's ``@transactional`` joins the unit), the
answer is rendered and stored without its secret fields, and the unit commits. pyfly's ``@retry`` runs the whole
unit again on a serialization failure, a deadlock or a lock timeout. The bus wraps a handler's error in
``CommandProcessingException``; the gateway raises the error inside, so the retry, the problem advice and the
caller see the refusal itself. A refusal that records something anyway (a
refused break, a rejected fencing token) carries an aftermath, run in a unit of its own after the rollback.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, cast

from pyfly.container import component
from pyfly.cqrs import Command, CommandBus
from pyfly.cqrs.exceptions import CommandProcessingException
from pyfly.data.transaction import Isolation, TransactionTemplate
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_server.shared.kernel.errors import aftermath_of
from baton_server.shared.kernel.idempotency import IdempotencyGate, IdempotencyRequest, StoredResponse
from baton_server.shared.persistence.retryable import retry_transient
from baton_server.shared.web.principal import optional_principal
from baton_server.shared.web.problems import unwrap

REPLAYED = "Idempotency-Replayed"


@dataclass(frozen=True, slots=True)
class Answer:
    """What an operation answers: a JSON body (or none), a status and headers."""

    body: Any
    status: int = 200
    headers: Mapping[str, str] = field(default_factory=dict[str, str])

    def stored(self) -> StoredResponse:
        return StoredResponse(self.status, self.body, dict(self.headers))

    @classmethod
    def of(cls, stored: StoredResponse) -> Answer:
        return cls(stored.body, stored.status_code, dict(stored.headers))


def route_template(request: Request) -> str:
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return str(path) if path else request.url.path


def body_digest(body: bytes) -> bytes:
    """SHA-256 of the canonical request body (JSON re-encoded with sorted keys; other bodies as sent)."""
    try:
        parsed = json.loads(body) if body else None
    except ValueError:
        return hashlib.sha256(body).digest()
    return hashlib.sha256(
        json.dumps(parsed, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).digest()


def to_response(answer: Answer, *, replayed: bool = False) -> Response:
    headers = dict(answer.headers)
    headers.setdefault("Cache-Control", "no-store")
    if replayed:
        headers[REPLAYED] = "true"
    if answer.body is None:
        return Response(status_code=204 if answer.status == 200 else answer.status, headers=headers)
    return JSONResponse(answer.body, status_code=answer.status, headers=headers)


@component
class CommandGateway:
    def __init__(self, commands: CommandBus, idempotency: IdempotencyGate) -> None:
        self._commands = commands
        self._idempotency = idempotency

    async def send[R](
        self,
        request: Request,
        command: Command[R],
        render: Callable[[R], Answer],
        *,
        omit: Iterable[str] = (),
        on_replay: Callable[[Answer], Awaitable[Answer]] | None = None,
    ) -> Response:
        """Run ``command`` once per idempotency key. ``omit`` names the answer fields never stored (token secrets);
        ``on_replay`` turns a stored answer into the replay's answer inside the same unit (a token-issuing
        operation revokes the token issued under the key and issues a new one)."""
        call = await self._idempotent_call(request)
        answer, replayed = await self.run(command, render, call=call, omit=omit, on_replay=on_replay)
        return to_response(answer, replayed=replayed)

    async def run[R](
        self,
        command: Command[R],
        render: Callable[[R], Answer],
        *,
        call: IdempotencyRequest | None,
        omit: Iterable[str] = (),
        on_replay: Callable[[Answer], Awaitable[Answer]] | None = None,
    ) -> tuple[Answer, bool]:
        """``send`` without a request, for callers that name the idempotent call themselves (the MCP tools: method
        ``MCP``, route ``mcp:<tool>``); answers the rendered answer and whether it was a replay."""
        replayed = False

        async def unit() -> Answer:
            nonlocal replayed
            replayed = False
            if call is not None:
                stored = await self._idempotency.begin(call)
                if stored is not None:
                    replayed = True
                    first = Answer.of(stored)
                    return await on_replay(first) if on_replay is not None else first
            try:
                result = await self._commands.send(command)
            except CommandProcessingException as wrapped:
                raise unwrap(wrapped) from wrapped
            answer = render(cast("R", result))
            if call is not None:
                await self._idempotency.complete(call, answer.stored(), secret_fields=omit)
            return answer

        @retry_transient
        async def attempt() -> Answer:
            return await TransactionTemplate(isolation=Isolation.READ_COMMITTED).execute(unit)

        try:
            answer = await attempt()
        except Exception as error:
            aftermath = aftermath_of(error)
            if aftermath is not None:
                await TransactionTemplate(isolation=Isolation.READ_COMMITTED).execute(aftermath)
            raise
        return answer, replayed

    async def _idempotent_call(self, request: Request) -> IdempotencyRequest | None:
        key = request.headers.get("idempotency-key")
        principal = optional_principal()
        if key is None or principal is None:
            return None
        principal_id = principal.token_id or principal.console_session_id or principal.member_id
        if principal_id is None:
            return None
        return IdempotencyRequest(
            org_id=principal.org_id,
            principal_id=principal_id,
            key=key,
            method=request.method,
            route=route_template(request),
            body_sha256=body_digest(await request.body()),
        )
