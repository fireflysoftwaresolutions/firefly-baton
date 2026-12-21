"""The unit of work of shared.kernel.transactions on pyfly transactions.

``run`` binds the command's transaction settings, opens one pyfly transaction (READ COMMITTED; read-only and
REPEATABLE READ when a report or a verification asks for a snapshot), runs the command in it and commits; the
retry policy wraps the whole attempt, outside the transaction, so a retried command starts from a rolled-back
state. A ``run`` inside an open unit joins it (same organization only) and never retries on its own: only the
outermost boundary can start over.

``before_commit`` registers work that must be the last statements of the transaction, once per key: the live
event writer uses it, so the global live lock is taken last (data-model.md, "Transactions per command").
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from pyfly.data.transaction import (
    IllegalTransactionStateError,
    Isolation,
    TransactionSynchronizationAdapter,
    TransactionTemplate,
    current_unit_of_work,
    register_synchronization,
)

from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.retry import RetryPolicy
from baton_server.shared.persistence.session import ambient_session
from baton_server.shared.persistence.settings import bind_transaction_settings, current_transaction_settings

LAST = "baton.live-events"
"""The before-commit key that always runs after every other one: the live event writer's flush."""

_CALLBACKS = "baton.before_commit"


class _BeforeCommit(TransactionSynchronizationAdapter):
    """Runs a unit's registered callbacks in registration order, the ``LAST`` one at the end."""

    def __init__(self, callbacks: dict[str, Callable[[], Awaitable[None]]]) -> None:
        self._callbacks = callbacks

    async def before_commit(self, read_only: bool) -> None:
        while pending := [key for key in self._callbacks if key != LAST]:  # a callback may register another one
            await self._callbacks.pop(pending[0])()
        last = self._callbacks.pop(LAST, None)
        if last is not None:
            await last()


class PostgresUnitOfWork:
    """``UnitOfWork`` of shared.kernel.transactions."""

    def __init__(self, template: TransactionTemplate | None = None, *, retry: RetryPolicy | None = None) -> None:
        self._template = template if template is not None else TransactionTemplate()
        self._retry = retry if retry is not None else RetryPolicy()

    async def run[T](
        self,
        settings: TransactionSettings,
        work: Callable[[], Awaitable[T]],
        *,
        read_only: bool = False,
        snapshot: bool = False,
        time_limit: float | None = None,
    ) -> T:
        """Run ``work`` in one transaction with ``settings``.

        ``snapshot`` runs it REPEATABLE READ (one snapshot for a multi-query report, a verification or an export);
        ``time_limit`` (seconds) bounds the transaction and raises the statement timeout of a long job for this
        transaction only.
        """
        open_unit = current_unit_of_work()
        if open_unit is not None and not open_unit.completed:
            bound = current_transaction_settings()
            if bound is None or (bound.org_id, bound.member_id) != (settings.org_id, settings.member_id):
                raise IllegalTransactionStateError(
                    "A unit of work for another organization or caller is open: commands do not nest across them"
                )
            return await work()

        options: dict[str, Any] = {
            "read_only": read_only,
            "isolation": Isolation.REPEATABLE_READ if snapshot else Isolation.READ_COMMITTED,
        }
        if time_limit is not None:
            options["timeout"] = time_limit

        async def attempt() -> T:
            with bind_transaction_settings(settings):
                async with self._template.transaction(**options):
                    return await work()

        return await self._retry.run(attempt)

    def before_commit(self, key: str, callback: Callable[[], Awaitable[None]]) -> None:
        """Run ``callback`` once, as the last statements of the open transaction; a repeated key keeps the first."""
        session = ambient_session()
        unit = current_unit_of_work()
        registered: tuple[object, dict[str, Callable[[], Awaitable[None]]]] | None = session.info.get(_CALLBACKS)
        if registered is None or registered[0] is not unit:  # callbacks belong to the unit that registered them
            registered = (unit, {})
            session.info[_CALLBACKS] = registered
            register_synchronization(_BeforeCommit(registered[1]))
        registered[1].setdefault(key, callback)
