"""Running work in the integration suite as the server runs it: a started pyfly context on the suite's database (a
data slice as ``baton_app``, with the tenant customizer bean and the repositories under test), and units of work
with the transaction settings bound, as a ``@transactional`` handler with ``@retry_transient`` gets them.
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
from baton_server.shared.persistence.retryable import retry_transient
from baton_server.shared.persistence.settings import TransactionSettingsCustomizer


def config_for(database: Any, *, pool_size: int = 10, role: str = "baton_app") -> Config:
    return Config(
        {
            "pyfly": {
                "data": {
                    "relational": {
                        "enabled": True,
                        "url": database.url(role, driver="asyncpg"),
                        "pool": {"size": pool_size},
                    }
                }
            }
        }
    )


@contextlib.asynccontextmanager
async def slice_of(database: Any, *beans: type, pool_size: int = 10) -> AsyncIterator[ApplicationContext]:
    """A started context with ``beans`` and the tenant customizer, on ``database`` as ``baton_app``."""
    async with await data_slice(
        TransactionSettingsCustomizer, *beans, config=config_for(database, pool_size=pool_size)
    ) as context:
        yield context


async def in_unit[T](
    settings: TransactionSettings,
    work: Callable[[], Awaitable[T]],
    *,
    read_only: bool = False,
    snapshot: bool = False,
    retried: bool = True,
) -> T:
    """Run ``work`` in one unit with ``settings`` bound (REPEATABLE READ and read-only for a snapshot)."""

    async def attempt() -> T:
        with bind_transaction_settings(settings):
            async with TransactionTemplate().transaction(
                read_only=read_only or snapshot,
                isolation=Isolation.REPEATABLE_READ if snapshot else Isolation.READ_COMMITTED,
            ):
                return await work()

    return await (retry_transient(attempt) if retried else attempt)()
