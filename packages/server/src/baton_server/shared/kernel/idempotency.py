"""The idempotency port (ADR 0014, R15.4): one row per (organization, principal, key), written in the transaction of
the mutation it guards, so a replay returns the first answer and the same key with another request answers 422
``idempotency-key-reuse``. The persistence layer implements ``IdempotencyGate`` as a ``@repository``; the command
gateway calls it inside the command's unit.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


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
    headers: Mapping[str, str] = field(default_factory=dict[str, str])


@runtime_checkable
class IdempotencyGate(Protocol):
    async def begin(self, request: IdempotencyRequest) -> StoredResponse | None:
        """None when the call is new (run it, then ``complete``); the stored answer when it is a repeat. Raises
        ``ValidationFailed`` with ``idempotency-key-reuse`` for the same key with another request."""
        ...

    async def complete(
        self, request: IdempotencyRequest, response: StoredResponse, *, secret_fields: Iterable[str] = ()
    ) -> None:
        """Store the answer of a new call, with every field named in ``secret_fields`` removed."""
        ...
