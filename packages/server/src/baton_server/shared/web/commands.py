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
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, cast

from pyfly.container import component
from pyfly.cqrs import Command, CommandBus
from pyfly.cqrs.exceptions import CommandProcessingException
from pyfly.data.transaction import Isolation, TransactionTemplate
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_server.shared.kernel.confirmations import (
    ConfirmableRequest,
    PersonConfirmationGate,
    confirmed,
    needs_confirmation,
)
from baton_server.shared.kernel.errors import PersonRequired, aftermath_of
from baton_server.shared.kernel.idempotency import IdempotencyGate, IdempotencyRequest, StoredResponse
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.persistence.retryable import retry_transient
from baton_server.shared.web.principal import optional_principal
from baton_server.shared.web.problems import unwrap
from baton_server.shared.web.security import canonical_body, confirmable_request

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


def body_digest(body: bytes, form: tuple[bytes | None, Any] | None = None) -> bytes:
    """SHA-256 of the request body's full RFC 8785 form (ADR 0055); of the bytes as sent for a body without one.
    ``form`` is the body's ``canonical_body`` when the caller has worked it out already."""
    digest, _ = form if form is not None else canonical_body(body)
    return digest if digest is not None else hashlib.sha256(body).digest()


class _BodyForm:
    """A request's body and its ``canonical_body``, worked out once, when the first gate reads it: the retry key's
    digest and a person confirmation's binding read the same form."""

    __slots__ = ("_form", "_request")

    def __init__(self, request: Request) -> None:
        self._request = request
        self._form: tuple[bytes | None, Any] | None = None

    async def read(self) -> tuple[bytes, tuple[bytes | None, Any]]:
        body = await self._request.body()
        if self._form is None:
            self._form = canonical_body(body)
        return body, self._form


def to_response(answer: Answer, *, replayed: bool = False) -> Response:
    headers = dict(answer.headers)
    headers.setdefault("Cache-Control", "no-store")
    if replayed:
        headers[REPLAYED] = "true"
    if answer.body is None:
        return Response(status_code=204 if answer.status == 200 else answer.status, headers=headers)
    return JSONResponse(answer.body, status_code=answer.status, headers=headers)


@dataclass(slots=True)
class _Confirming:
    """A device token's mutating request on its way through the unit: whether an attempt used its confirmation."""

    principal: Principal
    request: ConfirmableRequest
    used: bool = False


@component
class CommandGateway:
    def __init__(
        self,
        commands: CommandBus,
        idempotency: IdempotencyGate,
        confirmations: PersonConfirmationGate | None = None,
    ) -> None:
        self._commands = commands
        self._idempotency = idempotency
        self._confirmations = confirmations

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
        operation revokes the token issued under the key and issues a new one).

        A device token's mutating request (ADR 0047) uses its ``X-Baton-Confirmation`` inside the unit, before the
        command; a ``person-required`` refusal of it becomes the gate's answer, recorded in a unit of its own after
        the rollback, so nothing is stored under the idempotency key and the confirmed retry runs the write once."""
        body = _BodyForm(request)
        call = await self._idempotent_call(request, body)
        confirming = await self._confirming(request, body)
        try:
            answer, replayed = await self._run(
                command, render, call=call, omit=omit, on_replay=on_replay, confirming=confirming
            )
        except PersonRequired as refused:
            if confirming is None or confirming.used or self._confirmations is None:
                raise
            gate, principal, binding, person_required = (
                self._confirmations,
                confirming.principal,
                confirming.request,
                refused,
            )

            async def refusal() -> Exception:
                return await gate.refuse(principal, binding, person_required)

            raise await TransactionTemplate(isolation=Isolation.READ_COMMITTED).execute(refusal) from refused
        return to_response(answer, replayed=replayed)

    async def _confirming(self, request: Request, body: _BodyForm) -> _Confirming | None:
        principal = optional_principal()
        if self._confirmations is None or principal is None or not needs_confirmation(principal):
            return None
        _, form = await body.read()
        return _Confirming(principal, await confirmable_request(request, route_template(request), body=form))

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
        return await self._run(command, render, call=call, omit=omit, on_replay=on_replay, confirming=None)

    async def _run[R](
        self,
        command: Command[R],
        render: Callable[[R], Answer],
        *,
        call: IdempotencyRequest | None,
        omit: Iterable[str],
        on_replay: Callable[[Answer], Awaitable[Answer]] | None,
        confirming: _Confirming | None,
    ) -> tuple[Answer, bool]:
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
            if confirming is not None:
                confirming.used = False
                if confirming.request.presented is not None and self._confirmations is not None:
                    confirming.used = await self._confirmations.use(confirming.principal, confirming.request)
                if confirming.used:
                    with confirmed(confirming.principal):
                        return await finish()
            return await finish()

        async def finish() -> Answer:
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

    async def _idempotent_call(self, request: Request, body: _BodyForm) -> IdempotencyRequest | None:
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
            body_sha256=body_digest(*await body.read()),
        )
