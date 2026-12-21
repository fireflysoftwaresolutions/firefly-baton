"""The ``DatabaseClock`` of shared.kernel.clock on the open unit: ``now()`` is the transaction's start time,
``clock_timestamp()`` the moving clock a claim procedure reads once its scope locks are held."""

from __future__ import annotations

import datetime as dt

from pyfly.container import component
from sqlalchemy import text

from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.persistence.statements import unit_session

_NOW = text("SELECT now()")
_CLOCK = text("SELECT clock_timestamp()")


@component
class PostgresDatabaseClock(DatabaseClock):
    """``DatabaseClock``: the database's time, never the process clock."""

    async def now(self) -> dt.datetime:
        async with unit_session() as session:
            return (await session.execute(_NOW)).scalar_one()

    async def decision_time(self) -> dt.datetime:
        async with unit_session() as session:
            return (await session.execute(_CLOCK)).scalar_one()
