"""getMe names the caller's own work session, through the whole served application on PostgreSQL 17.

A console sign-in opens a ``direct`` work session for its member, and that session is where a run the console starts
runs and where carryRun moves a run out of. ``Me.principal.session`` names it, as a ``SessionRef``, so the console
finds its own session's run without reading the journal (R17.8, D615). A session token names the session it acts in
the same way.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from baton_protocol.ids import encode
from baton_server.identity.adapters.persistence.sign_in import SqlMemberIdentities
from baton_server.identity.application.console_login import ConsoleLoginService, SignedIn
from baton_server.identity.domain.console import IdTokenClaims, LoginAttempt
from baton_server.shared.kernel.clock import DatabaseClock
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_sign_in_repositories import identity
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

SESSION_REF = ("id", "surface", "host_kind", "started_at", "state")
ISSUER = "https://id.baton.test/realms/baton"  # the deployment provider's, as ``identity`` links her identity


async def signed_in(served: Running, org: Organization) -> tuple[SignedIn, dict[str, str]]:
    """Ana's console sign-in through the sign-in service, as the deployment provider's callback completes it, and the
    cookie and CSRF headers it sets."""
    subject = f"sub-{uuid.uuid4().hex[:12]}"
    linked = identity(org, org.member_id, subject)
    await served.in_unit(org.id, org.member_id, lambda: SqlMemberIdentities().add(linked))
    logins, clock = served.bean(ConsoleLoginService), served.bean(DatabaseClock)

    async def sign_in() -> SignedIn:
        now = await clock.now()
        attempt = LoginAttempt.start(return_to="/", now=now)
        claims = IdTokenClaims(
            issuer=ISSUER,
            subject=subject,
            audience=("baton-console",),
            authorized_party="baton-console",
            expires_at=now + dt.timedelta(minutes=5),
            issued_at=now,
            nonce=attempt.nonce,
            auth_time=now,
            email=None,
            email_verified=False,
            name="Ana",
        )
        return await logins.sign_in(org.id, attempt, claims)

    signed = await served.in_unit(org.id, org.member_id, sign_in)
    headers = {"Cookie": f"baton_session={signed.cookie}; baton_csrf={signed.csrf}", "X-Baton-CSRF": signed.csrf}
    return signed, headers


async def me(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    answer = await client.get("/v1/me", headers=headers)
    assert answer.status_code == 200, answer.text
    return answer.json()


async def test_get_me_names_the_session_her_console_sign_in_opened(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
) -> None:
    signed, headers = await signed_in(application, organization)
    opened = encode("ses", signed.session.baton_session_id)

    async with httpx.AsyncClient(base_url=application.url) as client:
        principal = (await me(client, headers))["principal"]
        recorded = await client.get(f"/v1/sessions/{opened}", headers=headers)

    assert recorded.status_code == 200, recorded.text
    session = recorded.json()
    assert principal["kind"] == "console"
    assert principal["session"] == {key: session[key] for key in SESSION_REF}, principal
    assert (session["id"], session["host_kind"], session["surface"], session["state"]) == (
        opened,
        "direct",
        "API",
        "active",
    )


async def test_a_run_the_console_starts_runs_in_the_session_get_me_names(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
) -> None:
    _, headers = await signed_in(application, organization)
    start = {"goal": "Check the EU fee table", "project": encode("prj", organization.project_id)}

    async with httpx.AsyncClient(base_url=application.url) as client:
        session = (await me(client, headers))["principal"]["session"]
        started = await client.post("/v1/runs", json=start, headers={**headers, "Idempotency-Key": uuid.uuid4().hex})

    assert started.status_code == 201, started.text
    assert session is not None, "getMe named no session for the console"
    assert started.json()["session"] == session["id"], started.json()


async def test_get_me_with_a_session_token_names_the_session_it_acts_in(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    device = {"Authorization": f"Bearer {await issue(organization)}"}
    start = {"host_kind": "claude-agent-sdk", "project": encode("prj", organization.project_id)}

    async with httpx.AsyncClient(base_url=application.url) as client:
        started = await client.post("/v1/sessions", json=start, headers={**device, "Idempotency-Key": uuid.uuid4().hex})
        assert started.status_code == 201, started.text
        opened = started.json()
        token = {"Authorization": f"Bearer {opened['session_token']['token']}"}
        principal = (await me(client, token))["principal"]
        recorded = await client.get(f"/v1/sessions/{opened['session']['id']}", headers=token)

    assert recorded.status_code == 200, recorded.text
    session = recorded.json()
    assert principal["kind"] == "session"
    assert principal["session"] == {key: session[key] for key in SESSION_REF}, principal
    assert principal["session"]["id"] == opened["session"]["id"]
