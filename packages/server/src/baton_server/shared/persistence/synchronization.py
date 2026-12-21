"""Work that must be the last statements of the unit it runs in, once per key, before the commit.

The journal position and the live event writer run this way, so the global live lock is taken after every other
lock of the command (data-model.md, "Transactions per command"): :func:`before_commit` registers one pyfly
``TransactionSynchronization`` per unit, which runs the unit's callbacks in registration order, then the
:data:`POSITION` key (``baton_commit_position()``, which takes the live lock), then the :data:`LAST` key (the live
events, under the same lock). A callback may register another one; it runs in the same pass. If the unit rolls
back, nothing runs.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from pyfly.data.transaction import (
    IllegalTransactionStateError,
    TransactionSynchronizationAdapter,
    UnitOfWork,
    current_unit_of_work,
)

POSITION = "baton.journal-position"
"""The before-commit key that runs after every other one but :data:`LAST`: the unit's journal position."""

LAST = "baton.live-events"
"""The before-commit key that always runs after every other one: the live event writer's flush."""

_ORDERED = (POSITION, LAST)

_CALLBACKS = "baton.before_commit"


class _BeforeCommit(TransactionSynchronizationAdapter):
    """Runs a unit's registered callbacks in registration order, then ``POSITION``, then ``LAST``."""

    def __init__(self, callbacks: dict[str, Callable[[], Awaitable[None]]]) -> None:
        self._callbacks = callbacks

    async def before_commit(self, read_only: bool) -> None:
        while pending := [key for key in self._callbacks if key not in _ORDERED]:
            await self._callbacks.pop(pending[0])()
        for key in _ORDERED:
            callback = self._callbacks.pop(key, None)
            if callback is not None:
                await callback()


def open_unit() -> UnitOfWork:
    """The unit of work the calling task runs in; raises outside one."""
    unit = current_unit_of_work()
    if unit is None or unit.completed:
        raise IllegalTransactionStateError(
            "No unit of work is open: run the command inside @transactional or a TransactionTemplate block"
        )
    return unit


def before_commit(key: str, callback: Callable[[], Awaitable[None]]) -> None:
    """Run ``callback`` once, among the last statements of the open unit; a repeated key keeps the first."""
    unit = open_unit()
    callbacks: dict[str, Callable[[], Awaitable[None]]] | None = unit.attributes.get(_CALLBACKS)
    if callbacks is None:
        callbacks = {}
        unit.attributes[_CALLBACKS] = callbacks
        unit.register_synchronization(_BeforeCommit(callbacks))
    callbacks.setdefault(key, callback)
