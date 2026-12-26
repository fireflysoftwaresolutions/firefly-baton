"""The session sweeper's due read on PostgreSQL 17 with row-level security, in the unit the sweeper runs (the
organization bound, no member): an active session is due only once its organization's idle time has passed since
its last activity, and the sessions it finds are locked FOR NO KEY UPDATE, so a claim's foreign key check on a
session the sweep holds does not wait for it. At NFR-6 scale every active session was due each second and locked FOR
UPDATE, and claims and lease renewals queued behind the sweep."""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest
from pyfly.context import ApplicationContext

from baton_server.execution.application.jobs import SWEEP_REQUEST_ID
from baton_server.execution.domain.sessions import Session, SessionState
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.test_execution_repositories import (
    REPOSITORIES,
    T0,
    session_of,
    sessions,
    settings,
)
from packages.server.tests.integration.test_execution_services import services_for
from packages.server.tests.integration.units import in_unit, slice_of

AT = T0 + dt.timedelta(hours=1)


@pytest.fixture
async def execution(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=4) as context:
        yield context


def sweeping(org: Any) -> TransactionSettings:
    return TransactionSettings.system(org.id, SWEEP_REQUEST_ID)


def active(org: Any, *, quiet: dt.timedelta) -> Session:
    """An active session with a live lease and a fresh heartbeat, its last activity ``quiet`` before ``AT``."""
    session = session_of(org)
    session.last_heartbeat_at = AT - dt.timedelta(seconds=10)
    session.last_activity_at = AT - quiet
    session.lease_end = AT + dt.timedelta(minutes=10)
    return session


async def added(org: Any, *made: Session) -> None:
    async def add() -> None:
        for session in made:
            await sessions.add(session)

    await in_unit(settings(org), add)


async def test_an_active_session_is_due_only_once_its_organizations_idle_time_has_passed(
    baton: Any, execution: Any, organization: Any
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE organizations SET idle_after_minutes = 20 WHERE id = $1", organization.id)
    working = active(organization, quiet=dt.timedelta(minutes=19))
    quiet = active(organization, quiet=dt.timedelta(minutes=20))
    await added(organization, working, quiet)

    found = await in_unit(sweeping(organization), lambda: sessions.due(organization.id, AT, 100))
    due = {session.id for session in found}

    assert quiet.id in due
    assert working.id not in due, "19 minutes without activity is not yet the organization's 20"


async def test_a_claims_foreign_key_check_does_not_wait_on_a_session_the_sweep_holds(
    baton: Any, execution: Any, organization: Any
) -> None:
    lapsed = active(organization, quiet=dt.timedelta(minutes=1))
    lapsed.lease_end = AT - dt.timedelta(seconds=1)
    await added(organization, lapsed)

    async def sweep_holding_it() -> list[Any]:
        due = await sessions.due(organization.id, AT, 100)
        assert lapsed.id in {session.id for session in due}
        async with baton.transaction("baton_app", organization.id) as other:
            return list(
                await other.fetch(
                    "SELECT id FROM baton.sessions WHERE org_id = $1 AND id = $2 FOR KEY SHARE NOWAIT",
                    organization.id,
                    lapsed.id,
                )
            )

    try:
        shared = await in_unit(sweeping(organization), sweep_holding_it)
    except asyncpg.LockNotAvailableError:
        pytest.fail("a claim's foreign key check (FOR KEY SHARE) waits on the sweep's lock of its session")
    assert [row["id"] for row in shared] == [lapsed.id]


async def test_an_organization_whose_sessions_are_only_active_and_quiet_is_swept_and_they_go_idle(
    baton: Any, execution: Any, organization: Any, other_organization: Any
) -> None:
    """A heartbeat extends the lease, so nothing else is due: only the quiet active session can list the
    organization. The other organization's session was active five minutes ago, inside the default 15."""
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE organizations SET idle_after_minutes = 20 WHERE id = $1", organization.id)
    async with baton.connect() as connection:
        now: dt.datetime = await connection.fetchval("SELECT now()")
    made: dict[Any, Session] = {}
    for org, quiet in ((organization, dt.timedelta(minutes=21)), (other_organization, dt.timedelta(minutes=5))):
        session = session_of(org, started=now - dt.timedelta(hours=1))
        session.last_heartbeat_at = now - dt.timedelta(seconds=10)
        session.last_activity_at = now - quiet
        session.lease_end = now + dt.timedelta(minutes=10)
        await added(org, session)
        made[org.id] = session

    due = await in_unit(TransactionSettings.resolver(SWEEP_REQUEST_ID), sessions.due_organizations)
    services = services_for(organization)
    changed = await in_unit(sweeping(organization), lambda: services.sessions.sweep(organization.id))
    swept = await in_unit(settings(organization), lambda: sessions.get(organization.id, made[organization.id].id))

    assert organization.id in due
    assert other_organization.id not in due
    assert changed == 1
    assert swept is not None
    assert swept.state is SessionState.IDLE
