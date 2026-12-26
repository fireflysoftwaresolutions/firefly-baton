"""The open unit's work item lock changes (ADR 0051 decision 5), kept in pyfly's unit of work and flushed among its
last statements, before the journal position, by ``shared.persistence.synchronization``."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Final

from pyfly.container import repository
from pyfly.data.transaction import current_unit_of_work

from baton_server.shared.persistence.synchronization import before_commit, open_unit
from baton_server.work.application.ports import LockChanges, UnitLockChanges

KEY: Final = "baton.work.lock-changes"
"""The unit attribute that holds the changes, and the before-commit key of their flush."""


@repository
class PyflyUnitLockChanges(UnitLockChanges):
    def current(self) -> LockChanges | None:
        unit = current_unit_of_work()
        if unit is None or unit.completed:
            return None
        found = unit.attributes.get(KEY)
        return found if isinstance(found, LockChanges) else None

    def begin(self, flush: Callable[[LockChanges], Awaitable[None]]) -> LockChanges:
        unit = open_unit()
        found = unit.attributes.get(KEY)
        if isinstance(found, LockChanges):
            return found
        changes = LockChanges()
        unit.attributes[KEY] = changes

        async def flushed() -> None:
            # Taken out first: a lock that ends while the flush journals begins the unit's next changes.
            unit.attributes.pop(KEY, None)
            await flush(changes)

        before_commit(KEY, flushed)
        return changes
