"""The ``DatabaseClock`` of shared.kernel.clock on the ambient transaction: ``now()`` is the transaction's start
time, ``clock_timestamp()`` the moving clock a claim procedure reads once its scope locks are held."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import text

from baton_server.shared.persistence.session import ambient_session

_NOW = text("SELECT now()")
_CLOCK = text("SELECT clock_timestamp()")


class PostgresDatabaseClock:
    """``DatabaseClock``: the database's time, never the process clock."""

    async def now(self) -> dt.datetime:
        return (await ambient_session().execute(_NOW)).scalar_one()

    async def decision_time(self) -> dt.datetime:
        return (await ambient_session().execute(_CLOCK)).scalar_one()
