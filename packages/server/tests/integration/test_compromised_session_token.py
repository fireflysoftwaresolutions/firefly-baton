"""A session token an admin reports compromised, through the whole served application on PostgreSQL 17 (R17.4,
EC-13): the token fails at once, the session that used it ends, and the journal annotates the period it was usable,
from the moment the report names to the revocation."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from baton_protocol.canonical import format_time
from baton_protocol.ids import decode, encode
from baton_server.execution.application.sessions import SessionService
from baton_server.identity.application.ports import ConsoleSessionStore
from baton_server.identity.domain.console import ConsoleSession
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

REVOCATION_SECONDS = 5.0


async def admin_console(served: Running, baton: Any, org: Organization, name: str) -> dict[str, str]:
    """The cookie and CSRF headers of a new admin's console sign-in, made just now."""
    admin = await add_member(baton, org, name)
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE members SET org_role = 'admin' WHERE org_id = $1 AND id = $2", org.id, admin.member_id
        )
    sessions, store, clock = served.bean(SessionService), served.bean(ConsoleSessionStore), served.bean(DatabaseClock)
    secrets: dict[str, str] = {}

    async def sign_in() -> None:
        baton_session = await sessions.start_console_session(org.id, admin.member_id)
        now = await clock.now()
        session, cookie, csrf = ConsoleSession.open(
            org_id=org.id,
            session_id=uuid7(),
            member_id=admin.member_id,
            baton_session_id=baton_session,
            now=now,
            auth_time=now,
        )
        await store.add(session)
        secrets.update(cookie=cookie, csrf=csrf)

    await served.in_unit(org.id, admin.member_id, sign_in)
    return {
        "Cookie": f"baton_session={secrets['cookie']}; baton_csrf={secrets['csrf']}",
        "X-Baton-CSRF": secrets["csrf"],
    }


async def call(served: Running, method: str, path: str, headers: dict[str, str], body: Any = None) -> httpx.Response:
    async with httpx.AsyncClient(base_url=served.url) as client:
        return await client.request(method, path, json=body, headers={**headers, "Idempotency-Key": uuid.uuid4().hex})


async def test_a_session_token_reported_compromised_fails_ends_its_session_and_is_annotated(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-63: Ana's session token is used from a moment on; Omar, an admin, revokes it as compromised from that
    moment. Within 5 seconds the token fails, Ana's session ends with the revocation as its reason, and the journal's
    ``token.compromise_reported`` names the period from that moment to the revocation."""
    device = {"Authorization": f"Bearer {await issue(organization)}"}
    start = {
        "host_kind": "claude-code",
        "host_session_id": uuid.uuid4().hex,
        "project": encode("prj", organization.project_id),
    }
    started = await call(application, "POST", "/v1/sessions", device, start)
    assert started.status_code == 201, started.text
    session_id = decode(started.json()["session"]["id"], "ses")
    token_id = started.json()["session_token"]["token_info"]["id"]
    agent = {"Authorization": f"Bearer {started.json()['session_token']['token']}"}
    assert (await call(application, "GET", "/v1/me", agent)).status_code == 200
    async with baton.transaction("baton_app", organization.id) as connection:
        used_from = await connection.fetchval("SELECT clock_timestamp()")
    omar = await admin_console(application, baton, organization, "Omar")

    report = {"compromised": True, "usable_from": format_time(used_from), "reason": "Its token was pasted in a chat"}
    revoked = await call(application, "POST", f"/v1/tokens/{token_id}:revoke", omar, report)

    assert revoked.status_code == 200, revoked.text
    deadline = time.monotonic() + REVOCATION_SECONDS
    while (refused := await call(application, "GET", "/v1/me", agent)).status_code != 401:
        assert time.monotonic() < deadline, f"the token still answers {refused.status_code} after 5 seconds"
    async with baton.transaction("baton_app", organization.id) as connection:
        ended = await connection.fetchrow(
            "SELECT state, end_reason FROM sessions WHERE org_id = $1 AND id = $2", organization.id, session_id
        )
        revoked_at = await connection.fetchval(
            "SELECT revoked_at FROM tokens WHERE org_id = $1 AND id = $2", organization.id, decode(token_id, "tok")
        )
        annotations = await connection.fetch(
            "SELECT payload FROM journal_entries WHERE org_id = $1 AND type = 'token.compromise_reported' "
            "AND subject_id = $2",
            organization.id,
            str(decode(token_id, "tok")),
        )
    assert (ended["state"], ended["end_reason"]) == ("ended", "token_revoked")
    (annotation,) = [json.loads(row["payload"]) for row in annotations]
    assert (annotation["usable_from"], annotation["usable_until"]) == (format_time(used_from), format_time(revoked_at))
