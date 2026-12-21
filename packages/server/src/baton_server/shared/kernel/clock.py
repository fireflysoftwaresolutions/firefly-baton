"""The database clock: the only clock for leases, expiry, ordering and journal time.

Clients never compare clocks, and no lease decision reads the process clock. Inside a claim procedure the
decision time is ``clock_timestamp()`` read once after the scope locks are held (claims.md); elsewhere the
transaction's ``now()``. Unit tests use a fixed clock that implements this port.
"""

from __future__ import annotations

import datetime as dt
from typing import Protocol


class DatabaseClock(Protocol):
    async def now(self) -> dt.datetime:
        """The database's ``now()`` of the current transaction (timezone aware, UTC)."""
        ...

    async def decision_time(self) -> dt.datetime:
        """The database's ``clock_timestamp()``, read after the locks a procedure needs are held."""
        ...
