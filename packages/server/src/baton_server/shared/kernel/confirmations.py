"""Person confirmations of the device CLI (ADR 0047, D169): the device token is the person only with one.

An agent with a shell can run ``baton`` with the device token, so on a mutating REST request the device token
counts as the person only after a person confirmation of that exact request was used in the write's own unit:

- The authentication filter marks a device token's mutating request ``Principal.confirmation_required``; from then
  on ``channel_of`` answers ``AGENT`` for it, so every person-only check refuses it with ``person-required``.
- ``CommandGateway.send`` hands the request (``ConfirmableRequest``) to the ``PersonConfirmationGate``. Inside the
  write's unit, a request that carries ``X-Baton-Confirmation`` has the gate take the confirmation's row, check that
  it is approved, unused, unexpired and bound to this member, device, operation, method, path, query and body, and
  mark it used; only then, and only inside that unit, ``person_confirmed`` answers True (``confirmed``).
- When the write still answers ``person-required``, the unit rolls back and the gate records a pending confirmation
  in a unit of its own, and the caller gets 403 ``person-confirmation-required`` naming it (429 past five pending;
  ``person-required`` for a request baton cannot confirm).

Reads keep the device token as the person, and admin tokens and console sessions never need a confirmation.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Protocol

from baton_server.shared.kernel.errors import DomainError, PersonRequired
from baton_server.shared.kernel.principal import Principal


@dataclass(frozen=True, slots=True)
class ConfirmableRequest:
    """One mutating REST request as a confirmation binds it.

    ``operation``: the contract's operationId, or None when the operation takes no confirmation. ``path`` has no
    query; ``query`` is the query string as sent, which the summary names; ``query_sha256`` is the SHA-256 of the
    query string with its parameters sorted by name, then value (of the empty string when there is none);
    ``body_sha256`` is the SHA-256 of the RFC 8785 body, None when the body is not canonical JSON (then the request
    is not confirmable). ``body`` is the parsed body the summary names.
    ``presented`` is the ``X-Baton-Confirmation`` header as sent, None when absent.
    """

    operation: str | None
    method: str
    path: str
    query: str
    query_sha256: bytes
    body_sha256: bytes | None
    body: Any
    presented: str | None


class PersonConfirmationGate(Protocol):
    """Identity's person confirmations, as the command gateway calls them."""

    async def use(self, principal: Principal, request: ConfirmableRequest) -> bool:
        """In the write's unit: True when ``request.presented`` names an approved, unused, unexpired confirmation
        of exactly this request, which is now taken ``FOR UPDATE``, marked used and journaled
        ``person_confirmation.used``; False for anything else, which changes nothing."""
        ...

    async def refuse(self, principal: Principal, request: ConfirmableRequest, refused: PersonRequired) -> DomainError:
        """In a unit of its own, after the write's rollback: the refusal the caller gets. A pending confirmation of
        the request, recorded and journaled ``person_confirmation.requested``, as 403
        ``person-confirmation-required``; 429 ``rate-limited`` when the member has five pending; ``refused`` itself
        when the request cannot be confirmed (another operation, a body baton cannot summarize in full)."""
        ...


_confirmed: ContextVar[uuid.UUID | None] = ContextVar("baton_person_confirmed", default=None)
"""The token whose request a used confirmation covers in the open unit; None outside such a unit."""


def needs_confirmation(principal: Principal) -> bool:
    """A device token's mutating request, which counts as the person only with a used confirmation."""
    return principal.confirmation_required and principal.console_session_id is None and principal.token_id is not None


def person_confirmed(principal: Principal) -> bool:
    """Whether a confirmation of this principal's request was used in the open unit."""
    return principal.token_id is not None and _confirmed.get() == principal.token_id


@contextlib.contextmanager
def confirmed(principal: Principal) -> Iterator[None]:
    """The block of a unit in which ``principal``'s used confirmation makes it the person; reset when the block
    ends, whether the unit commits or rolls back, so it never carries into another command."""
    token = _confirmed.set(principal.token_id)
    try:
        yield
    finally:
        _confirmed.reset(token)


__all__ = [
    "ConfirmableRequest",
    "PersonConfirmationGate",
    "confirmed",
    "needs_confirmation",
    "person_confirmed",
]
