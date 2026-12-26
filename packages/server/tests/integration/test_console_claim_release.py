"""A claim of Ana's laptop session, released and renewed from her console and refused to a delegated token acting
for her, through the whole served application on PostgreSQL 17 (claims.md P3 and P4, ``releaseClaim`` and
``renewClaim``: the holder or its member).

The console's principal always names the console's own sign-in session, which holds no claim, so the console
reaches its member's laptop claims as the member, as the device CLI does from outside any session. A service
account's delegated token for Ana reaches only the claims its own account holds: its release answers 404 like an
unknown claim, and the claim stays granted with nothing journaled.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from baton_protocol.ids import encode
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.execution.application.sessions import SessionService
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.application.ports import ConsoleSessionStore
from baton_server.identity.domain.console import ConsoleSession
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_delegated_session import delegated_token, laptop_session
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def laptop_claim(served: Running, org: Organization, device: str, laptop: uuid.UUID) -> tuple[uuid.UUID, int]:
    """Ana's claim on the quarterly report's drafts, held by her laptop session: its id and fencing token."""
    principal = await served.bean(Authenticator).authenticate_bearer(device, "req-laptop-claim")
    spec = ClaimSpec(
        kind=ResourceKind.PATH, source_id=org.source_id, patterns=("reports/quarterly/**",), session_id=laptop
    )
    claims = served.bean(ClaimService)
    result = await served.in_unit(org.id, org.member_id, lambda: claims.request(principal, spec))
    assert result.claim.holder.session_id == laptop
    assert result.claim.fencing_token is not None
    return result.claim.id, result.claim.fencing_token


async def console_headers(served: Running, org: Organization) -> dict[str, str]:
    """The cookie and CSRF headers of Ana's console sign-in, on the execution session the sign-in starts, so the
    server builds the console's principal itself."""
    sessions, store, clock = served.bean(SessionService), served.bean(ConsoleSessionStore), served.bean(DatabaseClock)
    secrets: dict[str, str] = {}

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
        secrets.update(cookie=cookie, csrf=csrf)

    await served.in_unit(org.id, org.member_id, sign_in)
    return {
        "Cookie": f"baton_session={secrets['cookie']}; baton_csrf={secrets['csrf']}",
        "X-Baton-CSRF": secrets["csrf"],
    }


async def post(served: Running, path: str, body: dict[str, Any], headers: dict[str, str]) -> httpx.Response:
    async with httpx.AsyncClient(base_url=served.url) as client:
        return await client.post(path, json=body, headers={**headers, "Idempotency-Key": uuid.uuid4().hex})


async def claim_state(baton: Any, org: Organization, claim_id: uuid.UUID) -> tuple[str, list[str]]:
    """The claim's state and the types journaled for it, oldest first."""
    async with baton.transaction("baton_app", org.id) as connection:
        state = await connection.fetchval("SELECT state FROM claims WHERE org_id = $1 AND id = $2", org.id, claim_id)
        rows = await connection.fetch(
            "SELECT type FROM journal_entries WHERE org_id = $1 AND subject_type = 'claim' AND subject_id = $2 "
            "ORDER BY recorded_at, seq",
            org.id,
            str(claim_id),
        )
    return str(state), [row["type"] for row in rows]


async def test_the_console_releases_a_claim_its_members_laptop_session_holds(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    device = await issue(organization)
    claim_id, token = await laptop_claim(
        application, organization, device, await laptop_session(application, device, organization)
    )
    headers = await console_headers(application, organization)

    answer = await post(application, f"/v1/claims/{encode('clm', claim_id)}:release", {"fencing_token": token}, headers)

    assert answer.status_code == 200, answer.text
    assert answer.json()["state"] == "released"
    assert await claim_state(baton, organization, claim_id) == ("released", ["claim.granted", "claim.released"])


async def test_a_release_from_the_console_is_attributed_to_the_member_directly_from_the_web_console(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-2: Ana, signed in to the console, releases her claim; its journal entry names member Ana, agent direct (no
    agent acts: the entry's session is her console's session, whose host kind is direct), device web console and her
    console session."""
    device = await issue(organization)
    claim_id, token = await laptop_claim(
        application, organization, device, await laptop_session(application, device, organization)
    )
    headers = await console_headers(application, organization)

    answer = await post(application, f"/v1/claims/{encode('clm', claim_id)}:release", {"fencing_token": token}, headers)

    assert answer.status_code == 200, answer.text
    async with baton.transaction("baton_app", organization.id) as connection:
        entry = await connection.fetchrow(
            "SELECT e.member_id, e.agent_id, s.host_kind, e.device_id, e.device_label, e.session_id, e.trust "
            "FROM journal_entries e JOIN sessions s ON s.org_id = e.org_id AND s.id = e.session_id "
            "WHERE e.org_id = $1 AND e.type = 'claim.released' AND e.subject_id = $2",
            organization.id,
            str(claim_id),
        )
        console_session = await connection.fetchval(
            "SELECT baton_session_id FROM console_sessions WHERE org_id = $1 AND member_id = $2 AND ended_at IS NULL",
            organization.id,
            organization.member_id,
        )
    assert entry is not None
    assert dict(entry) == {
        "member_id": organization.member_id,
        "agent_id": None,
        "host_kind": "direct",
        "device_id": None,
        "device_label": "web_console",
        "session_id": console_session,
        "trust": "console",
    }


async def test_the_console_renews_a_claim_its_members_laptop_session_holds(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    device = await issue(organization)
    claim_id, token = await laptop_claim(
        application, organization, device, await laptop_session(application, device, organization)
    )
    headers = await console_headers(application, organization)

    answer = await post(application, f"/v1/claims/{encode('clm', claim_id)}:renew", {"fencing_token": token}, headers)

    assert answer.status_code == 200, answer.text
    assert answer.json()["state"] == "granted"
    assert await claim_state(baton, organization, claim_id) == ("granted", ["claim.granted", "claim.renewed"])


@pytest.mark.parametrize("operation", ["release", "renew"])
async def test_a_delegated_token_for_the_member_cannot_touch_the_laptop_sessions_claim(
    operation: str,
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    device = await issue(organization)
    claim_id, token = await laptop_claim(
        application, organization, device, await laptop_session(application, device, organization)
    )
    delegated = await delegated_token(application, baton, organization)

    answer = await post(
        application,
        f"/v1/claims/{encode('clm', claim_id)}:{operation}",
        {"fencing_token": token},
        {"Authorization": f"Bearer {delegated}"},
    )

    assert (answer.status_code, answer.json().get("slug"), answer.json().get("detail")) == (
        404,
        "not-found",
        "No such claim.",
    )
    assert await claim_state(baton, organization, claim_id) == ("granted", ["claim.granted"])
