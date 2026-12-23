"""A call's beat and the session sweeper at the same moment, through the whole server on PostgreSQL 17 (ADR 0037
decision 3, ADR 0036): the sweeper turns an active session idle and journals it while a REST call of that session's
token beats. The beat decides on the session's state as it is once the sweeper's unit ends, so it journals the
session's return to active, and the call answers; it never writes the state it read before the sweeper's commit,
which the history tables refuse at the commit ("sessions changed without a journal position").

The sweeper's unit is held open on the session's row until the call's beat waits for that row, then let go.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import text

from baton_protocol.ids import encode
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def started(application: Running, org: Organization, token: str) -> uuid.UUID:  # noqa: F811 - the running server's fixture
    principal = await application.bean(Authenticator).authenticate_bearer(token, "req-touch-race")
    sessions = application.bean(SessionService)
    request = SessionStartRequest(host_kind="claude-code", host_session_id=uuid.uuid4().hex, project_id=org.project_id)
    begun = await application.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
    return begun.session.id


async def waiting_on_a_lock(baton: Any) -> None:
    """Return once a transaction of this database waits for a lock, each look one round trip."""
    async with baton.connect() as observer:
        for _ in range(5000):
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
            ):
                return
    raise AssertionError("the call's beat never waited for the session's row")


async def state_changes(baton: Any, org: Organization, session_id: uuid.UUID) -> list[tuple[str, str]]:
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT payload->>'from' AS before, payload->>'to' AS after FROM journal_entries "
            "WHERE type = 'session.state_changed' AND subject_id = $1 ORDER BY seq",
            str(session_id),
        )
    return [(row["before"], row["after"]) for row in rows]


async def test_a_call_that_beats_while_the_sweeper_idles_its_session_journals_the_return_to_active(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    device = await issue(organization)
    session_id = await started(application, organization, device)
    token = await issue(organization, kind=TokenKind.SESSION, session_id=session_id)
    sessions = application.bean(SessionService)
    swept, release = asyncio.Event(), asyncio.Event()

    async def idle_and_hold() -> int:
        async with unit_session() as session:  # the row is this unit's from here on: no other sweep takes it
            await session.execute(
                text(
                    "UPDATE baton.sessions SET last_activity_at = now() - interval '2 hours' "
                    "WHERE org_id = :org AND id = :session"
                ),
                {"org": organization.id, "session": session_id},
            )
        changed = await sessions.sweep(organization.id)
        swept.set()
        await release.wait()
        return changed

    sweeper = asyncio.create_task(application.in_unit(organization.id, None, idle_and_hold))
    await swept.wait()
    async with http(token) as client:
        call = asyncio.create_task(client.get(f"{application.url}/v1/runs"))
        await waiting_on_a_lock(baton)
        release.set()
        assert await sweeper == 1
        answer = await call

    assert answer.status_code == 200, answer.text
    assert await state_changes(baton, organization, session_id) == [("active", "idle"), ("idle", "active")]
    async with http(device) as client:
        read = await client.get(f"{application.url}/v1/sessions/{encode('ses', session_id)}")
    assert read.json()["state"] == "active"
