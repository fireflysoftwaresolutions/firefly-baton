"""The open unit's pending lessons asks (D506), kept in pyfly's unit of work and refreshed once among its last
statements by ``shared.persistence.synchronization``. The refresh is the unit's late before-commit callback: it runs
after every other callback the unit registers, a work item lock change's flush registered after the first ask
included, and before the journal position and the live events. A chain head is locked when its entry is recorded, so
every head the unit locks comes before the asks' locks. The refresh itself records no entry."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Final

from pyfly.container import repository

from baton_server.knowledge.application.ports import PendingAsks, UnitAsks
from baton_server.shared.persistence.synchronization import before_commit, open_unit

KEY: Final = "baton.knowledge.lessons-asks"
"""The unit attribute that holds the pending asks, and the before-commit key of their refresh."""


@repository
class PyflyUnitAsks(UnitAsks):
    def begin(self, flush: Callable[[PendingAsks], Awaitable[None]]) -> PendingAsks:
        unit = open_unit()
        found = unit.attributes.get(KEY)
        if isinstance(found, PendingAsks):
            return found
        pending = PendingAsks()
        unit.attributes[KEY] = pending

        async def flushed() -> None:
            # Taken out first: an ask a later callback of the same pass changes begins the unit's next refresh.
            unit.attributes.pop(KEY, None)
            await flush(pending)

        before_commit(KEY, flushed, late=True)
        return pending
