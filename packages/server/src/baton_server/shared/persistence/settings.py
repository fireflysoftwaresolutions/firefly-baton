"""The transaction settings every row-level security policy trusts, set right after ``BEGIN`` of every unit.

``baton.org_id``, ``baton.member_id``, ``baton.request_id`` and ``baton.txn`` (the unit's UUIDv7, which its journal
entries and history stamps name and its journal position maps, ADR 0036) are set with ``set_config(name, value,
true)``:
transaction-local, so a pooled connection keeps nothing, and with bound values, because ``SET LOCAL`` takes no
parameters and building it from strings would make the one value every policy trusts an injection point
(data-model.md, "Session settings and row-level security"; C-DB-06).

:class:`TransactionSettingsCustomizer` is a pyfly ``AfterBeginCustomizer`` bean: pyfly runs it after ``BEGIN`` in
every unit it opens on the datasource (``@transactional`` units, repository auto units, ``TransactionTemplate``
blocks), and a datasource with a customizer runs its read auto units in a transaction too, so the setting applies
to reads. It takes the settings from, in order:

1. settings bound to the task with ``shared.kernel.transactions.bind_transaction_settings`` (scheduled jobs, the
   sweeper, and the resolver calls that authenticate a caller before any organization is known);
2. the request's pyfly security context: ``baton.org_id`` and ``baton.member_id`` (UUID strings; no member for a
   service account) in ``SecurityContext.attributes``, set by the authentication filter, and the checked request
   id ``RequestContext.current().get("baton.request_id")``.

A unit with neither sets nothing, so every tenant table reads zero rows.

A boundary inside an open unit joins it without a ``BEGIN``, so it runs under the settings the unit began with,
whatever is bound by then. The customizer keeps those settings on the unit (:class:`UnitSettings`, a synchronization
pyfly registers on it), and :func:`refuse_crossing` makes ``bind_transaction_settings`` refuse settings for another
organization or caller while a unit is open: commands do not nest across organizations.
"""

from __future__ import annotations

import re
import secrets
import uuid
from typing import Any

from pyfly.container import component
from pyfly.context.request_context import RequestContext
from pyfly.data.transaction import (
    IllegalTransactionStateError,
    TransactionSynchronizationAdapter,
    current_unit_of_work,
)
from pyfly.security import SecurityContextHolder
from sqlalchemy import text

from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.transactions import (
    TransactionSettings,
    check_bindings_with,
    current_transaction_settings,
)

ORG_ATTRIBUTE = "baton.org_id"
MEMBER_ATTRIBUTE = "baton.member_id"
REQUEST_ID_ATTRIBUTE = "baton.request_id"

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

SET_SETTINGS = text(
    "SELECT set_config('baton.org_id', :org_id, true), set_config('baton.member_id', :member_id, true), "
    "set_config('baton.request_id', :request_id, true), set_config('baton.txn', :txn, true)"
)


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


def request_settings() -> TransactionSettings | None:
    """The settings of the authenticated request the task runs for, or None."""
    context = SecurityContextHolder.get_context()
    if context is None or not context.is_authenticated:
        return None
    org = context.attributes.get(ORG_ATTRIBUTE)
    if not org:
        return None
    member = context.attributes.get(MEMBER_ATTRIBUTE)
    request = RequestContext.current()
    request_id = request.get(REQUEST_ID_ATTRIBUTE) if request is not None else None
    if not isinstance(request_id, str) or not _REQUEST_ID.match(request_id):
        request_id = f"req-{secrets.token_hex(8)}"
    return TransactionSettings(uuid.UUID(org), uuid.UUID(member) if member else None, request_id)


def unit_settings() -> TransactionSettings | None:
    """What the next unit of the calling task sets: bound settings first, then the request's."""
    return current_transaction_settings() or request_settings()


class UnitSettings(TransactionSynchronizationAdapter):
    """The settings a unit set right after ``BEGIN``, kept among the unit's synchronizations; it runs no callback."""

    def __init__(self, settings: TransactionSettings) -> None:
        self.settings = settings


def refuse_crossing(settings: TransactionSettings) -> None:
    """Refuse to bind ``settings`` while the calling task's open unit runs for another organization or caller.

    A unit that began with no settings counts as none; the same organization and caller with another request id
    may be bound (the unit keeps its own request id)."""
    unit = current_unit_of_work()
    if unit is None or unit.completed:
        return
    began = next((sync.settings for sync in unit.synchronizations if isinstance(sync, UnitSettings)), None)
    if began is None or (began.org_id, began.member_id) != (settings.org_id, settings.member_id):
        raise IllegalTransactionStateError(
            "A unit of work for another organization or caller is open: commands do not nest across them"
        )


check_bindings_with(refuse_crossing)


@component
class TransactionSettingsCustomizer:
    """Sets the unit's transaction settings right after ``BEGIN`` on a PostgreSQL datasource, and keeps them on the
    unit."""

    async def after_begin(self, connection: Any, datasource: Any) -> UnitSettings | None:
        settings = unit_settings()
        if settings is None:
            return None
        if datasource.capabilities.dialect != "postgresql":
            raise RuntimeError("baton's transaction settings need PostgreSQL")
        await connection.execute(SET_SETTINGS, {**setting_values(settings), "txn": str(uuid7())})
        return UnitSettings(settings)
