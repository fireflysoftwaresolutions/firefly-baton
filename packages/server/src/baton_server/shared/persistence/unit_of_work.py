"""The ``UnitOfWork`` port of shared.kernel.transactions, for the callers that have not moved to ``@transactional``.

New code runs its commands as ``@retry_transient`` over ``@transactional`` (shared.persistence.retryable) and lets
the tenant customizer set the organization from the request or from ``bind_transaction_settings``. This adapter is
the same thing written as a call: ``run`` binds the settings, opens one pyfly ``TransactionTemplate`` unit (READ
COMMITTED; read-only and REPEATABLE READ for a snapshot), and retries the whole attempt with ``retry_transient``,
outside the transaction. A ``run`` inside an open unit joins it (same organization and caller only) and never
retries on its own: only the outermost boundary can start over.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from pyfly.data.exception_translation import translate_exception
from pyfly.data.transaction import IllegalTransactionStateError, Isolation, TransactionTemplate, current_unit_of_work

from baton_server.shared.kernel.transactions import (
    TransactionSettings,
    bind_transaction_settings,
    current_transaction_settings,
)
from baton_server.shared.persistence.retryable import retry_transient
from baton_server.shared.persistence.synchronization import before_commit


class PostgresUnitOfWork:
    """``UnitOfWork`` of shared.kernel.transactions on pyfly transactions."""

    def __init__(self, template: TransactionTemplate | None = None) -> None:
        self._template = template if template is not None else TransactionTemplate()

    async def run[T](
        self,
        settings: TransactionSettings,
        work: Callable[[], Awaitable[T]],
        *,
        read_only: bool = False,
        snapshot: bool = False,
        time_limit: float | None = None,
    ) -> T:
        """Run ``work`` in one transaction with ``settings`` (``time_limit`` in seconds bounds it)."""
        open_unit = current_unit_of_work()
        if open_unit is not None and not open_unit.completed:
            bound = current_transaction_settings()
            if bound is None or (bound.org_id, bound.member_id) != (settings.org_id, settings.member_id):
                raise IllegalTransactionStateError(
                    "A unit of work for another organization or caller is open: commands do not nest across them"
                )
            return await work()

        options: dict[str, Any] = {
            "read_only": read_only or snapshot,
            "isolation": Isolation.REPEATABLE_READ if snapshot else Isolation.READ_COMMITTED,
        }
        if time_limit is not None:
            options["timeout"] = time_limit

        @retry_transient
        async def attempt() -> T:
            with bind_transaction_settings(settings):
                try:
                    async with self._template.transaction(**options):
                        return await work()
                except Exception as error:
                    translated = translate_exception(error)
                    if translated is error:
                        raise
                    raise translated from error

        return await attempt()

    def before_commit(self, key: str, callback: Callable[[], Awaitable[None]]) -> None:
        """Run ``callback`` once, as the last statements of the open transaction; a repeated key keeps the first."""
        before_commit(key, callback)
