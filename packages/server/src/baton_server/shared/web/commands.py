"""Running a request's use case in one unit of work, with its idempotency key in the same transaction (ADR 0014).

``command`` opens the unit of work for the caller's organization, checks ``Idempotency-Key`` first (a replay returns
the stored answer with ``Idempotency-Replayed: true``; the same key with another body answers 422), runs the work,
stores the answer (secret fields removed) and commits. When the work raises a refusal that records something
anyway (a refused break, a rejected fencing token), that record is written in a separate unit after the rollback.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_server.shared.kernel.errors import DomainError
from baton_server.shared.kernel.transactions import TransactionSettings, UnitOfWork
from baton_server.shared.web.context import current_principal, request_id

REPLAYED = "Idempotency-Replayed"


@dataclass(frozen=True, slots=True)
class Answer:
    """What a use case answers: a JSON body (or none), a status and headers."""

    body: Any
    status: int = 200
    headers: Mapping[str, str] | None = None


class IdempotencyGate(Protocol):
    """``shared.persistence.idempotency.IdempotencyStore`` behind a small interface."""

    async def begin(
        self, org_id: Any, principal_id: Any, key: str, method: str, route: str, body_sha256: bytes
    ) -> Answer | None: ...
    async def complete(
        self,
        org_id: Any,
        principal_id: Any,
        key: str,
        method: str,
        route: str,
        body_sha256: bytes,
        answer: Answer,
        secret_fields: Iterable[str],
    ) -> None: ...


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
    headers = dict(answer.headers or {})
    headers.setdefault("Cache-Control", "no-store")
    if replayed:
        headers[REPLAYED] = "true"
    if answer.body is None:
        return Response(status_code=answer.status if answer.status != 200 else 204, headers=headers)
    return JSONResponse(answer.body, status_code=answer.status, headers=headers)


class Commands:
    def __init__(self, uow: UnitOfWork, idempotency: IdempotencyGate) -> None:
        self._uow = uow
        self._idempotency = idempotency

    async def command(
        self,
        request: Request,
        work: Callable[[], Awaitable[Answer]],
        *,
        secret_fields: Iterable[str] = (),
        on_replay: Callable[[Answer], Awaitable[Answer]] | None = None,
    ) -> Response:
        principal = current_principal(request)
        settings = TransactionSettings.for_principal(principal, request_id(request))
        key = request.headers.get("idempotency-key")
        principal_id = principal.token_id or principal.console_session_id or principal.member_id
        body = await request.body()
        digest = body_digest(body)
        method, route = request.method, route_template(request)
        replayed = False

        async def run() -> Answer:
            nonlocal replayed
            if key is not None and principal_id is not None:
                stored = await self._idempotency.begin(principal.org_id, principal_id, key, method, route, digest)
                if stored is not None:
                    replayed = True
                    return await on_replay(stored) if on_replay is not None else stored
            answer = await work()
            if key is not None and principal_id is not None:
                await self._idempotency.complete(
                    principal.org_id, principal_id, key, method, route, digest, answer, secret_fields
                )
            return answer

        try:
            answer = await self._uow.run(settings, run)
        except DomainError as error:
            if error.aftermath is not None:
                await self._uow.run(settings, error.aftermath)
            raise
        return to_response(answer, replayed=replayed)

    async def query(
        self, request: Request, work: Callable[[], Awaitable[Answer]], *, snapshot: bool = False
    ) -> Response:
        principal = current_principal(request)
        settings = TransactionSettings.for_principal(principal, request_id(request))
        answer = await self._uow.run(settings, work, read_only=True)
        return to_response(answer)
