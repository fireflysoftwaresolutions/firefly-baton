"""``POST /v1/sessions/{id}/heartbeat`` through the whole server on PostgreSQL 17 (claims.md P4, R24.2): the beat
commits in its own unit, then each work item lock the session works on is renewed in a unit of its own inside its
``item:`` scope lock, never in one long transaction and never outside a unit.

The server is the MCP suite's running application (every bean, real tokens, the database clock), so the beat, the
execution gateway and coordination's renewal run exactly as a host's heartbeat runs them.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.runs import RunService
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.application.authentication import Authenticator
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http, path_claim

pytestmark = pytest.mark.asyncio(loop_scope="module")

NEAR_ITS_END = dt.timedelta(minutes=20)
"""A lock lease left that a heartbeat renews: less than the default eight hours of lock time less five minutes."""


async def started(application: Running, org: Organization, token: str, *, project: uuid.UUID | None) -> uuid.UUID:  # noqa: F811 - the running server's fixture
    principal = await application.bean(Authenticator).authenticate_bearer(token, "req-heartbeat-suite")
    sessions = application.bean(SessionService)
    request = SessionStartRequest(host_kind="claude-code", host_session_id=uuid.uuid4().hex, project_id=project)
    begun = await application.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
    return begun.session.id


async def new_item(database: Any, org: Organization) -> tuple[uuid.UUID, str]:
    item_id = uuid.uuid4()
    human_id = f"T-{item_id.hex[:12]}"
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO work_items (org_id, id, human_id, type, project_id, title, state) "
            "VALUES ($1, $2, $3, 'task', $4, 'Market sizing of the Nordics', 'in_progress')",
            org.id,
            item_id,
            human_id,
            org.project_id,
        )
    return item_id, human_id


async def lock_ending_soon(database: Any, org: Organization, item_id: uuid.UUID) -> uuid.UUID:
    """Ana's member-bound lock of the item (claims.md P4), its lease ending ``NEAR_ITS_END`` from now."""
    claim_id = uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_member_id, mode, "
            "state, item_id, created_via, fencing_token, granted_at, lease_end) "
            "VALUES ($1, $2, 'item', 'item:' || $3::uuid::text, "
            "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':item:' || $3::uuid::text, 0), $4, 'member', "
            "$5, 'exclusive', 'granted', $3, 'cli', nextval('baton.fencing_token_seq'), now(), now() + $6::interval)",
            org.id,
            claim_id,
            item_id,
            org.project_id,
            org.member_id,
            NEAR_ITS_END,
        )
    return claim_id


async def lease_left(database: Any, org: Organization, claim_id: uuid.UUID) -> dt.timedelta:
    async with database.transaction("baton_app", org.id) as connection:
        left = await connection.fetchval("SELECT lease_end - now() FROM claims WHERE id = $1", claim_id)
    assert isinstance(left, dt.timedelta)
    return left


async def renewals(database: Any, org: Organization, claim_id: uuid.UUID) -> list[str]:
    async with database.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT payload->>'lock_cause' AS cause FROM journal_entries "
            "WHERE type = 'claim.renewed' AND subject_id = $1 ORDER BY seq",
            str(claim_id),
        )
    return [row["cause"] for row in rows]


async def heartbeat(application: Running, token: str, session_id: uuid.UUID) -> Any:  # noqa: F811 - the running server's fixture
    async with http(token) as client:
        return await client.post(f"{application.url}/v1/sessions/{encode('ses', session_id)}/heartbeat", json={})


async def test_a_project_sessions_heartbeat_renews_the_lock_of_the_item_its_running_activity_is_in(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    token = await issue(organization)
    session_id = await started(application, organization, token, project=organization.project_id)
    item_id, human_id = await new_item(baton, organization)
    principal = await application.bean(Authenticator).authenticate_bearer(token, "req-heartbeat-suite")
    runs = application.bean(RunService)
    await application.in_unit(
        organization.id,
        organization.member_id,
        lambda: runs.start_activity(principal, item=human_id, title="Size the market", session_id=session_id),
    )
    lock = await lock_ending_soon(baton, organization, item_id)  # after the activity's start, which renews nothing

    answer = await heartbeat(application, token, session_id)

    assert answer.status_code == 200, answer.text
    assert answer.json()["state"] == "active"
    assert await lease_left(baton, organization, lock) > dt.timedelta(hours=7, minutes=55)  # the lock time again
    assert await renewals(baton, organization, lock) == ["activity"]


async def test_a_heartbeat_of_a_session_with_no_project_answers_200(
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    token = await issue(organization)
    session_id = await started(application, organization, token, project=None)

    answer = await heartbeat(application, token, session_id)

    assert answer.status_code == 200, answer.text
    assert answer.json()["state"] == "active"


async def test_a_clock_an_hour_ahead_decides_no_lease_and_its_time_is_kept_only_as_reported(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    """AC-229 (in part: the heartbeat does not store the reported time yet, B-iienbm9yosxj): Ana's laptop clock is an
    hour ahead. Her session claims ``src/a.py`` with the 10-minute lease and sends a heartbeat reporting its turn's
    start by that clock: the lease ends 10 minutes after the database time of the grant and of the heartbeat, and the
    reported time moves nothing."""
    token = await issue(organization)
    session_id = await started(application, organization, token, project=organization.project_id)
    body = path_claim(organization, "src/a.py", session=encode("ses", session_id))
    async with http(token, **{"Idempotency-Key": uuid.uuid4().hex}) as client:
        claimed = await client.post(f"{application.url}/v1/claims", json=body)
    assert claimed.status_code in (200, 201), claimed.text

    async def lease() -> Any:
        async with baton.transaction("baton_app", organization.id) as connection:
            return await connection.fetchrow(
                "SELECT s.lease_end, s.last_heartbeat_at, s.turn_started_at, c.granted_at FROM sessions s "
                "JOIN claims c ON c.org_id = s.org_id AND c.holder_session_id = s.id WHERE s.id = $1",
                session_id,
            )

    granted = await lease()
    ahead = granted["granted_at"] + dt.timedelta(hours=1)
    async with http(token) as client:
        beat = await client.post(
            f"{application.url}/v1/sessions/{encode('ses', session_id)}/heartbeat",
            json={"activity": True, "turn_started_at": ahead.isoformat()},
        )
    assert beat.status_code == 200, beat.text
    renewed = await lease()

    ten_minutes = dt.timedelta(minutes=10)
    assert granted["lease_end"] == granted["granted_at"] + ten_minutes
    assert renewed["lease_end"] == renewed["last_heartbeat_at"] + ten_minutes < ahead
