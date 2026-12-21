"""The idempotency store: every mutating endpoint is idempotent by key (ADR 0014; data-model.md, "Live events,
notices, idempotency keys"), as a pyfly ``@repository`` implementing the kernel's ``IdempotencyGate``.

Inside the mutation's unit, :meth:`IdempotencyKeyRepository.begin` inserts the key row with pyfly's
``insert_if_absent`` (``ON CONFLICT DO NOTHING``, or a replacement of a key older than 24 hours, which counts as
absent). A conflict means a previous or concurrent call: the row is read ``FOR UPDATE``, which waits for a
concurrent holder to commit, then the request must match the stored method, route and body hash (422
``idempotency-key-reuse`` otherwise) and the stored answer is replayed. :meth:`IdempotencyKeyRepository.complete`
writes the answer before the commit.

A stored answer never holds a secret (C-DB-05, DB-5): the caller names the fields that carry one (the token of
``startSession``, ``pollDeviceToken``, ``rotateToken``, ``exchangeToken``, ``createServiceAccountToken``) and they are
removed at every depth; only headers worth replaying are kept; and an answer that still holds a value shaped like a
baton token is refused instead of stored, because the WAL and the backups would keep it.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable, Mapping
from typing import Any, cast

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from pyfly.data.relational.upsert import insert_if_absent
from sqlalchemy import Table, func, select, update

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.idempotency import IdempotencyGate, IdempotencyRequest, StoredResponse
from baton_server.shared.persistence.models import IdempotencyKeyModel

KEY_LIFETIME_HOURS = 24

REPLAYED_HEADERS = frozenset({"location", "etag", "content-type", "content-location", "retry-after"})
"""Headers a replay repeats; anything else (Set-Cookie above all) is never stored."""

_TOKEN_SHAPE = re.compile(r"btn_(dev|ses|run|del|svc|con|adm)_[0-9A-Za-z]{43}_[0-9A-Za-z]{6}")

_KEY = ("org_id", "principal_id", "key")
_TABLE = cast(Table, IdempotencyKeyModel.__table__)


def _expired() -> Any:
    return IdempotencyKeyModel.created_at < func.now() - func.make_interval(0, 0, 0, 0, KEY_LIFETIME_HOURS)


def _checked(request: IdempotencyRequest) -> None:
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


@repository
class IdempotencyKeyRepository(Repository[IdempotencyKeyModel, tuple[uuid.UUID, uuid.UUID, str]], IdempotencyGate):
    """Idempotency keys in the unit of the mutation they guard."""

    async def begin(self, request: IdempotencyRequest) -> StoredResponse | None:
        """None when the call is new (run it, then :meth:`complete`); the stored answer when it is a repeat."""
        _checked(request)
        session = self._require_session()
        values = {
            **request.parameters(),
            "status_code": None,
            "response_body": None,
            "response_headers": None,
            "created_at": func.now(),
        }
        for _ in range(2):  # the row a concurrent holder rolled back is gone: insert again, once
            if await insert_if_absent(session, _TABLE, values, key=_KEY, replace_where=_expired()):
                return None
            stored = await session.scalar(
                select(IdempotencyKeyModel)
                .where(*(getattr(IdempotencyKeyModel, name) == getattr(request, name) for name in _KEY))
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if stored is None:
                continue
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
        if _TOKEN_SHAPE.search(json.dumps(body)) or _TOKEN_SHAPE.search(json.dumps(headers)):
            raise ValueError(
                "refusing to store an idempotent answer that holds a secret: name its field in secret_fields"
            )
        updated = await self._require_session().execute(
            update(IdempotencyKeyModel)
            .where(
                *(getattr(IdempotencyKeyModel, name) == value for name, value in request.parameters().items()),
                IdempotencyKeyModel.status_code.is_(None),
            )
            .values(status_code=response.status_code, response_body=body, response_headers=headers)
            .execution_options(synchronize_session=False)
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
