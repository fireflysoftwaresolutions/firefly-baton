"""A member's data export against the runtime role's transaction timeout (deploy/postgres/install.sql): PostgreSQL
ends a ``baton_app`` transaction that runs longer than ``transaction_timeout`` (30 seconds in a deployment), and the
export's snapshot of a large member takes longer than that. The snapshot raises its own unit's limit to the export's
(``EXPORT_SNAPSHOT_LIMIT``, which the job's lease outlasts).

On PostgreSQL 17 a new ``transaction_timeout`` arms the timer only when none runs, so a transaction that raises it
keeps the deadline its role's default armed at its start; the snapshot sets it to ``'0'`` first, which stops that
timer, and then to the export's limit, which arms a new one from that moment.

On a database of its own whose ``baton_app`` has a one-second transaction timeout, with a devices category whose read
waits in the database longer than that, as the reads of a large member do. A snapshot that fails counts as one try
under the export's lease: the job never runs it again inside that lease.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import pytest
import pytest_asyncio
from pyfly.core import PyFlyApplication
from sqlalchemy import text

from baton_server.app import BatonApplication, configuration_path, create_application
from baton_server.privacy.adapters.persistence import sources
from baton_server.privacy.adapters.persistence.sources import DeviceRecords
from baton_server.shared.persistence.retryable import SerializationFailure
from packages.server.tests.integration.conftest import BatonDatabase
from packages.server.tests.integration.test_data_requests_flow import (  # noqa: F401 - the flow's fixtures
    Acme,
    acme,
    asked_export,
    client,
    lease_of,
    run_jobs,
)
from packages.server.tests.mcp.conftest import Running, environment
from packages.server.tests.mcp.support import free_port, serving

# ruff: noqa: F811  (each test takes the imported ``acme`` and ``client`` fixtures as its arguments)

ROLE_TRANSACTION_TIMEOUT = "1s"
READ_SECONDS = 2.0
"""How long the slow devices read waits in the database: past the role's transaction timeout."""

pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest.fixture(scope="module")
def own_database(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    database = database_factory("baton_export_timeouts")

    async def lower() -> None:
        async with database.connect() as connection:
            await connection.execute(
                f'ALTER ROLE baton_app IN DATABASE "{database.name}" '
                f"SET transaction_timeout = '{ROLE_TRANSACTION_TIMEOUT}'"
            )

    database.run(lower())
    return database


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def application(own_database: BatonDatabase, tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[Running]:
    """The whole server on the database of its own, its scheduler off: only the test runs the job's passes."""
    port = free_port()
    values = {
        "PYFLY_PROFILES_ACTIVE": "test",
        "PYFLY_SCHEDULING_ENABLED": "false",
        "PYFLY_DATA_RELATIONAL_URL": own_database.url("baton_app", driver="asyncpg"),
        "PYFLY_BATON_PUBLIC_URL": f"http://127.0.0.1:{port}",
        "PYFLY_BATON_CHECKPOINT_SINK_KIND": "directory",
        "PYFLY_BATON_CHECKPOINT_SINK_DIRECTORY": str(tmp_path_factory.mktemp("checkpoints")),
    }
    with environment(values):
        pyfly = PyFlyApplication(BatonApplication, config_path=configuration_path())
        served = serving(create_application(pyfly), port)
        url = await served.__aenter__()
    try:
        yield Running(url, pyfly)
    finally:
        await served.__aexit__(None, None, None)


@dataclass
class DevicesRead:
    """The devices category of one organization's exports: how many times the job read it, and what each read does
    first (``wait`` seconds in the database, or ``fail`` with an exception)."""

    reads: int = 0
    wait: float = 0.0
    fail: BaseException | None = None


def devices_of(application: Running, monkeypatch: pytest.MonkeyPatch, org_id: uuid.UUID) -> DevicesRead:
    devices = application.bean(DeviceRecords)
    read_devices = devices.records
    read = DevicesRead()

    async def observed(of_org: uuid.UUID, member_id: uuid.UUID) -> list[dict[str, Any]]:
        if of_org == org_id:
            read.reads += 1
            if read.fail is not None:
                raise read.fail
            if read.wait:
                await devices._require_session().execute(text("SELECT pg_sleep(:seconds)"), {"seconds": read.wait})
        return await read_devices(of_org, member_id)

    monkeypatch.setattr(devices, "records", observed)
    return read


async def test_an_export_whose_read_outlasts_the_roles_transaction_timeout_completes(
    own_database: BatonDatabase, application: Running, acme: Acme, client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await asked_export(own_database, acme, client)
    devices = devices_of(application, monkeypatch, acme.org_id)
    devices.wait = READ_SECONDS

    await run_jobs(application)

    done = await lease_of(own_database, acme.org_id)
    assert (done["state"], done["attempts"], done["lease_left"], devices.reads) == ("completed", 1, None, 1)


async def test_the_exports_own_limit_ends_a_read_that_runs_past_it_as_one_failed_try(
    own_database: BatonDatabase, application: Running, acme: Acme, client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await asked_export(own_database, acme, client)
    monkeypatch.setattr(sources, "EXPORT_TRANSACTION_TIMEOUT", "1500ms")
    devices = devices_of(application, monkeypatch, acme.org_id)
    devices.wait = READ_SECONDS

    await run_jobs(application)

    ended = await lease_of(own_database, acme.org_id)
    assert (ended["state"], ended["attempts"], ended["lease_left"], devices.reads) == ("requested", 1, None, 1)
    devices.wait = 0.0
    await run_jobs(application)  # the connection PostgreSQL closed is not the next pass's
    done = await lease_of(own_database, acme.org_id)
    assert (done["state"], done["attempts"], done["lease_left"]) == ("completed", 2, None)


async def test_a_snapshot_that_loses_a_race_is_one_failed_try_never_run_again_inside_its_lease(
    own_database: BatonDatabase, application: Running, acme: Acme, client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await asked_export(own_database, acme, client)
    devices = devices_of(application, monkeypatch, acme.org_id)
    devices.fail = SerializationFailure()

    await run_jobs(application)

    failed = await lease_of(own_database, acme.org_id)
    assert (failed["state"], failed["attempts"], failed["lease_left"], devices.reads) == ("requested", 1, None, 1)
