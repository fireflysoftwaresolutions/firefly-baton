"""The session of the open unit for statements no entity owns: advisory locks, the database clock, NOTIFY.

Repositories run their SQL through ``self._require_session()``, and pyfly translates what fails there. The few
statements that belong to no table run through :func:`unit_session`: pyfly's ``infrastructure_unit()`` joined to
the open unit (never a unit of its own: a lock or a notification outside the command's transaction would be
released or sent at once), with failures translated the same way, so ``40001``, ``40P01`` and ``55P03`` reach
``retry_transient`` as its exception classes.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator

from pyfly.data.exception_translation import translate_exception
from pyfly.data.transaction import infrastructure_unit
from sqlalchemy.ext.asyncio import AsyncSession

from baton_server.shared.persistence import retryable as _retryable  # noqa: F401 - registers the translator
from baton_server.shared.persistence.synchronization import open_unit


@contextlib.asynccontextmanager
async def unit_session() -> AsyncIterator[AsyncSession]:
    """The open unit's session; raises outside a unit."""
    unit = open_unit()
    async with infrastructure_unit(unit.manager) as session:
        if not isinstance(session, AsyncSession):
            raise TypeError(f"the open unit of work is not relational ({type(session).__name__})")
        try:
            yield session
        except Exception as error:
            translated = translate_exception(error)
            if translated is error:
                raise
            raise translated from error
