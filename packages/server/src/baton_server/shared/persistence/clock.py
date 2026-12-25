"""The ``DatabaseClock`` of shared.kernel.clock on the open unit: ``now()`` is the transaction's start time,
``clock_timestamp()`` the moving clock a claim procedure reads once its scope locks are held.

``now()`` cannot change within a transaction, so a unit reads it once and every later ``now()`` of the unit answers
that value: a check that reads the time in two contexts sends one statement. An auto unit (one call outside a
transaction, which may run on an autocommit connection) reads it every time.
"""

from __future__ import annotations

import datetime as dt

from pyfly.container import component
from sqlalchemy import text

from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.persistence.statements import unit_session
from baton_server.shared.persistence.synchronization import open_unit

_NOW = text("SELECT now()")
_CLOCK = text("SELECT clock_timestamp()")
_UNIT_NOW = "baton.database-now"
"""The unit attribute that keeps the transaction's ``now()`` once read."""


@component
class PostgresDatabaseClock(DatabaseClock):
    """``DatabaseClock``: the database's time, never the process clock."""

    async def now(self) -> dt.datetime:
        unit = open_unit()
        remembered: dt.datetime | None = None if unit.auto else unit.attributes.get(_UNIT_NOW)
        if remembered is not None:
            return remembered
        async with unit_session() as session:
            read: dt.datetime = (await session.execute(_NOW)).scalar_one()
        if not unit.auto:
            unit.attributes[_UNIT_NOW] = read
        return read

    async def decision_time(self) -> dt.datetime:
        async with unit_session() as session:
            return (await session.execute(_CLOCK)).scalar_one()
