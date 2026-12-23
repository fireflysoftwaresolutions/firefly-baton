"""Work that must be the last statements of the unit it runs in, once per key, before the commit.

The journal position and the live event writer run this way, so the global live lock is taken after every other
lock of the command (data-model.md, "Transactions per command"): :func:`before_commit` registers one pyfly
``TransactionSynchronization`` per unit, which runs the unit's callbacks in registration order, then its ``late``
ones in registration order, then the :data:`POSITION` key (``baton_commit_position()``, which takes the live lock),
then the :data:`LAST` key (the live events, under the same lock). A late callback runs after every other callback
of the unit, those registered after it included, so the locks it takes come after every chain head the unit's
entries lock. A callback may register another one; it runs in the same pass, an ordinary one before the late ones
still waiting. If the unit rolls back, nothing runs.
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
_LATE = "baton.before_commit.late"


class _BeforeCommit(TransactionSynchronizationAdapter):
    """Runs a unit's registered callbacks in registration order, then its late ones, then ``POSITION``, then
    ``LAST``."""

    def __init__(self, callbacks: dict[str, Callable[[], Awaitable[None]]], late: set[str]) -> None:
        self._callbacks = callbacks
        self._late = late

    def _next(self) -> str | None:
        """The first ordinary callback waiting, else the first late one; None when only the ordered keys wait."""
        waiting = [key for key in self._callbacks if key not in _ORDERED]
        return next((key for key in waiting if key not in self._late), waiting[0] if waiting else None)

    async def before_commit(self, read_only: bool) -> None:
        while (key := self._next()) is not None:
            self._late.discard(key)
            await self._callbacks.pop(key)()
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


def before_commit(key: str, callback: Callable[[], Awaitable[None]], *, late: bool = False) -> None:
    """Run ``callback`` once, among the last statements of the open unit; a repeated key keeps the first. A ``late``
    callback runs after every other one the unit registers, before ``POSITION`` and ``LAST``."""
    unit = open_unit()
    callbacks: dict[str, Callable[[], Awaitable[None]]] | None = unit.attributes.get(_CALLBACKS)
    late_keys: set[str] | None = unit.attributes.get(_LATE)
    if callbacks is None or late_keys is None:
        callbacks, late_keys = {}, set[str]()
        unit.attributes[_CALLBACKS], unit.attributes[_LATE] = callbacks, late_keys
        unit.register_synchronization(_BeforeCommit(callbacks, late_keys))
    if key not in callbacks:
        callbacks[key] = callback
        if late:
            late_keys.add(key)
