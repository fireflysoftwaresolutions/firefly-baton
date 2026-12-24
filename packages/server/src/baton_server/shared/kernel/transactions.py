"""The unit of work port: one transaction per command, with the organization and caller set for row-level security.

The persistence layer implements ``UnitOfWork`` (``SET LOCAL``-style ``set_config(..., true)`` of ``baton.org_id``,
``baton.member_id`` and ``baton.request_id`` at the start of every transaction, the retry policy for serialization
failures, deadlocks and lock timeouts outside the transaction). Repositories use the ambient transaction of the open
unit, so ports take no session argument.
"""

from __future__ import annotations

import contextlib
import re
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol

from baton_server.shared.kernel.principal import Principal

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@dataclass(frozen=True, slots=True)
class TransactionSettings:
    """``org_id`` None is a resolver transaction: ``baton.org_id`` is empty, so only the security-definer resolvers
    (a presented token, a console cookie, a device code, a slug) answer, and every tenant table reads zero rows."""

    org_id: uuid.UUID | None
    member_id: uuid.UUID | None
    request_id: str

    def __post_init__(self) -> None:
        if not _REQUEST_ID.match(self.request_id):
            raise ValueError("a request id is 1 to 64 letters, digits, '.', '_' or '-'")

    @classmethod
    def for_principal(cls, principal: Principal, request_id: str) -> TransactionSettings:
        return cls(principal.org_id, principal.member_id, request_id)

    @classmethod
    def system(cls, org_id: uuid.UUID, request_id: str) -> TransactionSettings:
        return cls(org_id, None, request_id)

    @classmethod
    def resolver(cls, request_id: str) -> TransactionSettings:
        return cls(None, None, request_id)


_bound: ContextVar[TransactionSettings | None] = ContextVar("baton_transaction_settings", default=None)

_binding_checks: list[Callable[[TransactionSettings], None]] = []


def check_bindings_with(check: Callable[[TransactionSettings], None]) -> None:
    """Have ``check`` judge the settings of every later :func:`bind_transaction_settings` before they are bound; it
    raises to refuse them. The persistence layer registers the one that refuses settings for another organization
    or caller while a unit of work is open: a boundary inside that unit joins it and keeps the unit's settings."""
    if check not in _binding_checks:
        _binding_checks.append(check)


@contextlib.contextmanager
def bind_transaction_settings(settings: TransactionSettings) -> Iterator[None]:
    """Bind ``settings`` to the calling task (and the tasks it starts) for the block: every unit pyfly opens inside
    sets them after ``BEGIN``. For work with no authenticated request (jobs, the sweeper, the resolver calls that
    authenticate a caller); an authenticated request's units take the caller from its security context. Inside an
    open unit only the unit's own organization and caller may be bound (commands do not nest across them)."""
    for check in _binding_checks:
        check(settings)
    token = _bound.set(settings)
    try:
        yield
    finally:
        _bound.reset(token)


def current_transaction_settings() -> TransactionSettings | None:
    """The settings bound to the calling task, or None."""
    return _bound.get()


class UnitOfWork(Protocol):
    async def run[T](
        self, settings: TransactionSettings, work: Callable[[], Awaitable[T]], *, read_only: bool = False
    ) -> T:
        """Run ``work`` in one READ COMMITTED transaction (REPEATABLE READ when ``read_only`` asks for a snapshot)."""
        ...

    def before_commit(self, key: str, callback: Callable[[], Awaitable[None]]) -> None:
        """Run ``callback`` once, as the last statements of the open transaction (the live-event lock goes last).

        Registering the same ``key`` twice in one transaction keeps the first callback.
        """
        ...
