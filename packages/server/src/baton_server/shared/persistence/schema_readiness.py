"""Readiness while the database's migrations are behind the code (ADR 0037 decision 1, R52.1).

The code knows the schema it was built for: :data:`SCHEMA_REVISION`, the head revision of
``packages/server/migrations``, which a test keeps equal to the migrations' own head. Revision ids are four-digit
numbers in one line (``0001``, ``0002`` and on), so a database whose ``baton.alembic_version`` is a smaller number is
behind the code, and readiness fails until ``alembic upgrade head`` has run. A database ahead of the code (a newer
release's expand step during a rolling deploy) leaves an older replica ready, as expand, migrate, contract needs.

pyfly runs the health checks one after another and gives none a timeout, so the read of the revision has its own:
past :data:`READ_TIMEOUT` the probe answers DOWN instead of holding its pool connection, and the probes behind it,
until a database that stopped answering does.
"""

from __future__ import annotations

import asyncio
from typing import Final

from pyfly.actuator import HealthStatus, ProbeGroup
from pyfly.container import component
from pyfly.data.transaction import TransactionTemplate
from sqlalchemy import text

from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.statements import unit_session

SCHEMA_REVISION: Final = "0086"
"""The head revision of ``packages/server/migrations`` this code was built with."""

READ_TIMEOUT: Final = 1.0
"""Seconds the probe waits for the database's revision before it answers DOWN."""


def behind(database: str | None, code: str = SCHEMA_REVISION) -> bool:
    """Whether a database at revision ``database`` (None: never migrated) is behind ``code``."""
    if database is None:
        return True
    if database.isdigit() and code.isdigit():
        return int(database) < int(code)
    return database != code


@component
class SchemaReadiness:
    probe_groups = frozenset({ProbeGroup.READINESS})

    async def revision(self) -> str | None:
        """The database's revision (``baton.alembic_version``), or None when it has none."""
        with bind_transaction_settings(TransactionSettings.resolver("schema-readiness")):
            async with TransactionTemplate().transaction(read_only=True), unit_session() as session:
                found = await session.scalar(text("SELECT version_num FROM baton.alembic_version"))
        return str(found) if found is not None else None

    async def health(self) -> HealthStatus:
        try:
            async with asyncio.timeout(READ_TIMEOUT):
                database = await self.revision()
        except TimeoutError:
            return HealthStatus(
                "DOWN", {"reason": f"the database did not answer within {READ_TIMEOUT:g} s", "code": SCHEMA_REVISION}
            )
        if behind(database):
            return HealthStatus(
                "DOWN",
                {
                    "reason": "the database's migrations are behind the code",
                    "database": database,
                    "code": SCHEMA_REVISION,
                },
            )
        return HealthStatus("UP", {"database": database, "code": SCHEMA_REVISION})
