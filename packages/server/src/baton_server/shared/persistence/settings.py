"""The transaction settings every row-level security policy trusts, set at the start of every transaction.

``baton.org_id``, ``baton.member_id`` and ``baton.request_id`` are set with ``set_config(name, value, true)``:
transaction-local, so a pooled connection keeps nothing, and with bound values, because ``SET LOCAL`` takes no
parameters and building it from strings would make the one value every policy trusts an injection point
(data-model.md, "Session settings and row-level security"; C-DB-06).

The settings of the running command are bound to its task with :func:`bind_transaction_settings`; the
:class:`TransactionSettingsCustomizer` (a pyfly after-begin customizer) applies them right after ``BEGIN`` in every
unit pyfly opens on the datasource, ``@transactional`` units included. A unit opened with nothing bound sets
nothing, so every tenant table reads zero rows.
"""

from __future__ import annotations

import contextlib
import re
import uuid
from collections.abc import Iterator
from contextvars import ContextVar
from typing import Any

from pyfly.container import component
from sqlalchemy import text

from baton_server.shared.kernel.transactions import TransactionSettings

_bound: ContextVar[TransactionSettings | None] = ContextVar("baton_transaction_settings", default=None)

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

SET_SETTINGS = text(
    "SELECT set_config('baton.org_id', :org_id, true), set_config('baton.member_id', :member_id, true), "
    "set_config('baton.request_id', :request_id, true)"
)


@contextlib.contextmanager
def bind_transaction_settings(settings: TransactionSettings) -> Iterator[None]:
    """Bind ``settings`` to the calling task (and the tasks it starts) for the block."""
    setting_values(settings)  # refuse a malformed value before any unit starts
    token = _bound.set(settings)
    try:
        yield
    finally:
        _bound.reset(token)


def current_transaction_settings() -> TransactionSettings | None:
    """The settings bound to the calling task, or None."""
    return _bound.get()


def setting_values(settings: TransactionSettings) -> dict[str, str]:
    """The three values as text, validated: the ids must be ``uuid.UUID`` objects, the request id a correlation id.

    A resolver transaction (no organization) sets ``baton.org_id`` to the empty string, which every policy reads
    as no organization.
    """
    if settings.org_id is not None and not isinstance(settings.org_id, uuid.UUID):
        raise TypeError("baton.org_id must be a UUID object")
    if settings.member_id is not None and not isinstance(settings.member_id, uuid.UUID):
        raise TypeError("baton.member_id must be a UUID object")
    if not isinstance(settings.request_id, str) or not _REQUEST_ID.match(settings.request_id):
        raise ValueError("baton.request_id must be 1 to 64 letters, digits, '.', '_' or '-'")
    return {
        "org_id": "" if settings.org_id is None else str(settings.org_id),
        "member_id": "" if settings.member_id is None else str(settings.member_id),
        "request_id": settings.request_id,
    }


@component
class TransactionSettingsCustomizer:
    """Sets the bound transaction settings right after ``BEGIN`` of every unit on a PostgreSQL datasource."""

    async def after_begin(self, connection: Any, datasource: Any) -> None:
        settings = _bound.get()
        if settings is None:
            return
        if datasource.capabilities.dialect != "postgresql":
            raise RuntimeError("baton's transaction settings need PostgreSQL")
        await connection.execute(SET_SETTINGS, setting_values(settings))
