"""The idempotency store: every mutating endpoint is idempotent by key (ADR 0014; data-model.md, "Live events,
notices, idempotency keys").

Inside the mutation's transaction, :meth:`IdempotencyStore.begin` inserts the key row (``ON CONFLICT DO NOTHING``).
A conflict means a previous or concurrent call: ``SELECT … FOR UPDATE`` waits for a concurrent holder to commit,
then the request must match the stored method, route and body hash (422 ``idempotency-key-reuse`` otherwise) and
the stored answer is replayed. :meth:`IdempotencyStore.complete` writes the answer before the commit.

A stored answer never holds a secret (C-DB-05, DB-5): the caller names the fields that carry one (the token of
``startSession``, ``pollDeviceToken``, ``rotateToken``, ``exchangeToken``, ``createServiceAccountToken``) and they are
removed at every depth; only headers worth replaying are kept; and an answer that still holds a value shaped like a
baton token is refused instead of stored, because the WAL and the backups would keep it. What a replay of such a
call answers is the API's to decide. Keys older than 24 hours count as absent.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.persistence.session import ambient_session

KEY_LIFETIME_HOURS = 24

REPLAYED_HEADERS = frozenset({"location", "etag", "content-type", "content-location", "retry-after"})
"""Headers a replay repeats; anything else (Set-Cookie above all) is never stored."""

_TOKEN_SHAPE = re.compile(r"btn_(dev|ses|run|del|svc|con|adm)_[0-9A-Za-z]{43}_[0-9A-Za-z]{6}")

_INSERT = text(
    "INSERT INTO baton.idempotency_keys (org_id, principal_id, key, method, route, body_sha256) "
    "VALUES (:org_id, :principal_id, :key, :method, :route, :body_sha256) "
    "ON CONFLICT (org_id, principal_id, key) DO NOTHING RETURNING 1"
)
_LOCK = text(
    "SELECT method, route, body_sha256, status_code, response_body, response_headers, "
    "created_at < now() - make_interval(hours => :hours) AS expired "
    "FROM baton.idempotency_keys WHERE org_id = :org_id AND principal_id = :principal_id AND key = :key FOR UPDATE"
)
_RESTART = text(
    "UPDATE baton.idempotency_keys SET method = :method, route = :route, body_sha256 = :body_sha256, "
    "status_code = NULL, response_body = NULL, response_headers = NULL, created_at = now() "
    "WHERE org_id = :org_id AND principal_id = :principal_id AND key = :key"
)
_COMPLETE = text(
    "UPDATE baton.idempotency_keys SET status_code = :status_code, response_body = CAST(:body AS jsonb), "
    "response_headers = CAST(:headers AS jsonb) "
    "WHERE org_id = :org_id AND principal_id = :principal_id AND key = :key AND method = :method AND route = :route "
    "AND body_sha256 = :body_sha256 AND status_code IS NULL"
)


@dataclass(frozen=True, slots=True)
class IdempotencyRequest:
    """One mutating call: who sent it (token or console session id), its key, and what it asked for."""

    org_id: uuid.UUID
    principal_id: uuid.UUID
    key: str
    method: str
    route: str  # the route template, not the concrete path
    body_sha256: bytes

    def parameters(self) -> dict[str, Any]:
        return {
            "org_id": self.org_id,
            "principal_id": self.principal_id,
            "key": self.key,
            "method": self.method,
            "route": self.route,
            "body_sha256": self.body_sha256,
        }


@dataclass(frozen=True, slots=True)
class StoredResponse:
    status_code: int
    body: Any
    headers: Mapping[str, str] = field(default_factory=dict)


class IdempotencyStore:
    """Idempotency keys in the ambient transaction of the mutation they guard."""

    async def begin(self, request: IdempotencyRequest) -> StoredResponse | None:
        """None when the call is new (run it, then :meth:`complete`); the stored answer when it is a repeat."""
        if (
            not 1 <= len(request.key) <= 200
            or not request.key.isascii()
            or not request.key.isprintable()
            or " " in request.key
        ):
            raise ValidationFailed(
                "An idempotency key is 1 to 200 visible ASCII characters.", errors=[("/Idempotency-Key", "invalid")]
            )
        if len(request.body_sha256) != 32:
            raise ValueError("body_sha256 must be a SHA-256 digest")
        session = ambient_session()
        values = request.parameters()
        for _ in range(2):  # the row a concurrent holder rolled back is gone: insert again, once
            if (await session.execute(_INSERT, values)).first() is not None:
                return None
            stored = (await session.execute(_LOCK, {**values, "hours": KEY_LIFETIME_HOURS})).first()
            if stored is None:
                continue
            if stored.expired:
                await session.execute(_RESTART, values)
                return None
            if (stored.method, stored.route, bytes(stored.body_sha256)) != (
                request.method,
                request.route,
                request.body_sha256,
            ):
                raise ValidationFailed(
                    "This idempotency key was used for another request.",
                    errors=[("/Idempotency-Key", "reused with another request")],
                    slug=ProblemType.IDEMPOTENCY_KEY_REUSE,
                )
            if stored.status_code is None:
                raise RuntimeError("an idempotency key row committed without its answer")
            return StoredResponse(
                stored.status_code, _decoded(stored.response_body), _decoded(stored.response_headers) or {}
            )
        raise RuntimeError("the idempotency key row kept disappearing")

    async def complete(
        self, request: IdempotencyRequest, response: StoredResponse, *, secret_fields: Iterable[str] = ()
    ) -> None:
        """Store the answer of a new call, with every field named in ``secret_fields`` removed."""
        body = _without(response.body, frozenset(secret_fields))
        headers = {name: value for name, value in response.headers.items() if name.lower() in REPLAYED_HEADERS}
        encoded_body, encoded_headers = json.dumps(body, sort_keys=True), json.dumps(headers, sort_keys=True)
        if _TOKEN_SHAPE.search(encoded_body) or _TOKEN_SHAPE.search(encoded_headers):
            raise ValueError(
                "refusing to store an idempotent answer that holds a secret: name its field in secret_fields"
            )
        updated = await ambient_session().execute(
            _COMPLETE,
            {
                **request.parameters(),
                "status_code": response.status_code,
                "body": encoded_body,
                "headers": encoded_headers,
            },
        )
        if updated.rowcount != 1:  # type: ignore[attr-defined]
            raise RuntimeError("complete() needs the key row begin() inserted in this transaction")


def _without(value: Any, secret_fields: frozenset[str]) -> Any:
    if isinstance(value, Mapping):
        return {key: _without(item, secret_fields) for key, item in value.items() if key not in secret_fields}
    if isinstance(value, list | tuple):
        return [_without(item, secret_fields) for item in value]
    return value


def _decoded(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value
