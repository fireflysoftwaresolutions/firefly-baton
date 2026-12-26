"""Running work in the integration suite as the server runs it: a started pyfly context on the suite's database (a
data slice as ``baton_app``, with the tenant customizer bean and the repositories under test), and units of work
with the transaction settings bound, as a ``@transactional`` handler with ``@retry_transient`` gets them.

A unit that writes state through repositories alone ends as a command ends: :func:`in_unit` appends one fixture
entry to the organization's chain and makes ``baton_commit_position()`` its last statement, unless the unit
journaled already (ADR 0036; otherwise the commit fails with BT004).
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from pyfly.context import ApplicationContext
from pyfly.core.config import Config
from pyfly.data.transaction import Isolation, TransactionTemplate
from pyfly.testing import data_slice

from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.positions import journaled, will_commit_position
from baton_server.shared.persistence.retryable import retry_transient
from baton_server.shared.persistence.settings import TransactionSettingsCustomizer
from baton_server.shared.persistence.statements import unit_session
from baton_server.shared.persistence.synchronization import before_commit
from packages.server.tests.integration.conftest import fixture_entry

FIXTURE_KEY = "tests.fixture-journal"


def config_for(database: Any, *, pool_size: int = 10, role: str = "baton_app", scheduling: bool = False) -> Config:
    return Config(
        {
            "pyfly": {
                "data": {
                    "relational": {
                        "enabled": True,
                        "url": database.url(role, driver="asyncpg"),
                        "pool": {"size": pool_size},
                    }
                },
                "scheduling": {"enabled": scheduling},
            }
        }
    )


@contextlib.asynccontextmanager
async def slice_of(
    database: Any, *beans: type, pool_size: int = 10, scheduling: bool = False
) -> AsyncIterator[ApplicationContext]:
    """A started context with ``beans`` and the tenant customizer, on ``database`` as ``baton_app``.

    pyfly's scheduler stays off unless ``scheduling``: it would run the ``@scheduled`` jobs of the sliced beans at
    once and on their schedules, beside the test's own calls of them (``pyfly.scheduling.enabled`` is true unless
    set)."""
    async with await data_slice(
        TransactionSettingsCustomizer,
        *beans,
        config=config_for(database, pool_size=pool_size, scheduling=scheduling),
    ) as context:
        yield context


async def _fixture_entry(org_id: Any) -> None:
    """The fixture journal entry of a unit that wrote state without one (see the module documentation)."""
    if will_commit_position():
        return
    async with unit_session() as session:
        raw = await (await session.connection()).get_raw_connection()
        if await fixture_entry(raw.driver_connection, org_id):
            journaled(session)


async def in_unit[T](
    settings: TransactionSettings,
    work: Callable[[], Awaitable[T]],
    *,
    read_only: bool = False,
    snapshot: bool = False,
    retried: bool = True,
    journal: bool = True,
) -> T:
    """Run ``work`` in one unit with ``settings`` bound (REPEATABLE READ and read-only for a snapshot); a writing
    unit without a journal entry gets the fixture entry unless ``journal`` is false."""

    async def attempt() -> T:
        with bind_transaction_settings(settings):
            async with TransactionTemplate().transaction(
                read_only=read_only or snapshot,
                isolation=Isolation.REPEATABLE_READ if snapshot else Isolation.READ_COMMITTED,
            ):
                result = await work()
                if journal and not (read_only or snapshot) and settings.org_id is not None:
                    org_id = settings.org_id  # after the work's own before-commit callbacks, before the position
                    before_commit(FIXTURE_KEY, lambda: _fixture_entry(org_id))
                return result

    return await (retry_transient(attempt) if retried else attempt)()
