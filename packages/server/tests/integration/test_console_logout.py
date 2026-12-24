"""Signing out of the console ends the work session its sign-in opened (ADR 0017 decision 4, ``consoleLogout``),
through the whole served application on PostgreSQL 17.

A console sign-in opens a ``direct`` work session for its member; signing out ends it at once, with end reason
``console_logout``, rather than leaving it live until its stale timeout. Her other sessions, such as her laptop's,
are hers to end and stay live.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from baton_server.execution.application.sessions import SessionService
from baton_server.identity.application.ports import ConsoleSessionStore
from baton_server.identity.domain.console import ConsoleSession
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_delegated_session import laptop_session
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def console_sign_in(served: Running, org: Organization) -> tuple[uuid.UUID, dict[str, str]]:
    """Ana's console sign-in: the work session it opens, and the cookie and CSRF headers of the sign-in."""
    sessions, store, clock = served.bean(SessionService), served.bean(ConsoleSessionStore), served.bean(DatabaseClock)
    opened: dict[str, Any] = {}

    async def sign_in() -> None:
        baton_session = await sessions.start_console_session(org.id, org.member_id)
        now = await clock.now()
        session, cookie, csrf = ConsoleSession.open(
            org_id=org.id,
            session_id=uuid7(),
            member_id=org.member_id,
            baton_session_id=baton_session,
            now=now,
            auth_time=now,
        )
        await store.add(session)
        opened.update(session=baton_session, cookie=cookie, csrf=csrf)

    await served.in_unit(org.id, org.member_id, sign_in)
    headers = {
        "Cookie": f"baton_session={opened['cookie']}; baton_csrf={opened['csrf']}",
        "X-Baton-CSRF": opened["csrf"],
    }
    return opened["session"], headers


async def session_end(baton: Any, org: Organization, session_id: uuid.UUID) -> tuple[str, str | None, list[str]]:
    """The work session's state and end reason, and the reasons of the ``session.ended`` entries journaled for it."""
    async with baton.transaction("baton_app", org.id) as connection:
        row = await connection.fetchrow(
            "SELECT state, end_reason FROM sessions WHERE org_id = $1 AND id = $2", org.id, session_id
        )
        entries = await connection.fetch(
            "SELECT payload->>'reason' AS reason FROM journal_entries "
            "WHERE org_id = $1 AND type = 'session.ended' AND subject_id = $2 ORDER BY recorded_at, seq",
            org.id,
            str(session_id),
        )
    return str(row["state"]), row["end_reason"], [entry["reason"] for entry in entries]


async def test_signing_out_ends_the_sign_ins_work_session_and_leaves_her_laptop_session_live(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    device = await issue(organization)
    laptop = await laptop_session(application, device, organization)
    direct, headers = await console_sign_in(application, organization)
    assert (await session_end(baton, organization, direct))[1] is None

    async with httpx.AsyncClient(base_url=application.url) as client:
        answer = await client.post("/auth/logout", headers={**headers, "Idempotency-Key": uuid.uuid4().hex})

    assert answer.status_code == 204, answer.text
    assert await session_end(baton, organization, direct) == ("ended", "console_logout", ["console_logout"])
    state, reason, ended = await session_end(baton, organization, laptop)
    assert (reason, ended) == (None, [])
    assert state != "ended"
