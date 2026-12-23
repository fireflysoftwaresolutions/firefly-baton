"""State verification's units against the runtime role's idle timeout (deploy/postgres/install.sql): PostgreSQL ends a
``baton_app`` session that waits more than ``idle_in_transaction_session_timeout`` inside a transaction, and a walk
over a large organization takes longer than that. The walk runs in a ``REPEATABLE READ READ ONLY`` unit of its own,
so no other unit may wait idle for it past the timeout: the nightly job opens none around it, and the unit of the
request that sends it (the idempotency key's) lifts its own idle timeout for the walk.

On a database of its own whose ``baton_app`` has a one-second idle timeout (10 seconds in a deployment), with a fold
whose first page waits in the database longer than that, as a page of a large organization takes; before the change
the record ran on the connection PostgreSQL had closed."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from pyfly.context import ApplicationContext
from sqlalchemy import text

from baton_protocol.ids import decode
from baton_server.journal.adapters.persistence import JournalRepository, SqlPositions, SqlStateFold, SqlVerifiedState
from baton_server.journal.application.api import Journal
from baton_server.journal.application.commands import VerifyState
from baton_server.journal.application.handlers import VerifyStateHandler
from baton_server.journal.application.state_verification import StateVerifier
from baton_server.journal.domain.state import Family
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization
from packages.server.tests.integration.test_nightly_verification import REPOSITORIES, job, journaled
from packages.server.tests.integration.test_state_verification import Projects, auditor, settings, worked
from packages.server.tests.integration.units import in_unit, slice_of

IDLE_TIMEOUT = "1s"
WALK_SECONDS = 2.5
"""How long the fold's first page takes: past the idle timeout, well within the walk's 20-second budget."""
FAMILIES = [family.value for family in Family]


@pytest.fixture(scope="module")
def own_database(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    database = database_factory("baton_verify_units")

    async def lower() -> None:
        async with database.connect() as connection:
            await connection.execute(
                f'ALTER ROLE baton_app IN DATABASE "{database.name}" '
                f"SET idle_in_transaction_session_timeout = '{IDLE_TIMEOUT}'"
            )

    database.run(lower())
    return database


@pytest.fixture
async def context(own_database: BatonDatabase) -> AsyncIterator[ApplicationContext]:
    async with slice_of(own_database, *REPOSITORIES, pool_size=6) as started:
        yield started


@pytest.fixture
async def org(own_database: BatonDatabase, context: ApplicationContext) -> Organization:
    return await create_organization(own_database)


class SlowFirstPage(SqlStateFold):
    """The fold, whose first page waits ``WALK_SECONDS`` in the database first: the walk's own unit runs a statement
    all along, while a unit that waits for the walk sits idle."""

    def __init__(self) -> None:
        super().__init__()
        self.waited = False

    async def folded(self, *args: Any, **kwargs: Any) -> Any:
        if not self.waited:
            self.waited = True
            await self._require_session().execute(text("SELECT pg_sleep(:seconds)"), {"seconds": WALK_SECONDS})
        return await super().folded(*args, **kwargs)


def slow_verifier(fold: SlowFirstPage, *projects: uuid.UUID) -> StateVerifier:
    journal = Journal(JournalRepository(), PostgresDatabaseClock())
    return StateVerifier(fold, SqlVerifiedState(), SqlPositions(), journal, readers=Projects(*projects))


async def test_a_request_whose_walk_outlasts_the_idle_timeout_is_answered_and_journaled(
    context: ApplicationContext, own_database: BatonDatabase, org: Organization
) -> None:
    await worked(own_database, org)
    fold = SlowFirstPage()
    handler = VerifyStateHandler(slow_verifier(fold, org.project_id))
    command = VerifyState(auditor(org), families=("claims",))

    # the request's unit, as the command gateway opens it around the command for its idempotency key
    answer = await in_unit(settings(org), lambda: handler.do_handle(command), journal=False, retried=False)

    assert fold.waited
    assert (answer["agree"], answer["checked"]["claims"] >= 3) == (True, True)
    async with own_database.connect() as connection:
        recorded = await connection.fetchval(
            "SELECT type FROM baton.journal_entries WHERE org_id = $1 AND id = $2",
            org.id,
            decode(answer["entry"], "jre"),
        )
    assert recorded == "journal.state_verified"


async def test_the_nightly_job_records_a_walk_that_outlasts_the_idle_timeout(
    context: ApplicationContext, own_database: BatonDatabase, org: Organization
) -> None:
    await worked(own_database, org)
    fold = SlowFirstPage()
    async with own_database.connect() as connection:
        organizations = [row["id"] for row in await connection.fetch("SELECT id FROM baton.organizations")]

    checks = await job(slow_verifier(fold)).verify_state()

    assert fold.waited  # the first walk, of whichever organization comes first, outlasted the idle timeout
    for org_id in organizations:  # each one's every family verified and recorded, that walk's included
        verified = [(check.family.value, check.project_id, check.agree) for check in checks if check.org_id == org_id]
        assert verified == [(family, None, True) for family in FAMILIES], org_id
    assert [(entry["families"], entry["agree"]) for entry in await journaled(own_database, org)] == [
        ([family], True) for family in FAMILIES
    ]
