"""A chat session's stale timeout counts from the later of its staleness and the latest lease end of its connector
claims (claims.md P13, ADR 0040), through the running server on PostgreSQL 17: the sweeper leaves a stale chat
session live while a connector claim's own lease runs past the stale timeout, ends it once that lease is over, and
ends one that holds none.

The work is a market study: Ana's chat assistant holds the pricing chapter through the connector and went quiet."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from baton_server.execution.application.sessions import SessionService
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running

pytestmark = pytest.mark.asyncio(loop_scope="module")
port, application, organization = served.port, served.application, served.organization


async def quiet_chat_session(baton: Any, org: Organization, *, holding: str | None = None) -> uuid.UUID:
    """A chat session through the connector, stale for 25 hours (past every stale timeout, at most 24 hours), and,
    when it is ``holding`` one, a granted claim of it through the connector whose own lease ends ten minutes from
    now. One transaction writes both: the running server's own sweeper never sees the session without its claim."""
    session_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO sessions (org_id, id, agent_id, member_id, host_kind, liveness, trust, state, started_at, "
            "last_heartbeat_at, last_activity_at, lease_end, stale_since) VALUES ($1, $2, $3, $4, 'mcp:claude-ai', "
            "'calls', 'mcp_connector', 'stale', now() - interval '26 hours', now() - interval '26 hours', "
            "now() - interval '26 hours', now() - interval '25 hours', now() - interval '25 hours')",
            org.id,
            session_id,
            org.agent_id,
            org.member_id,
        )
        if holding is not None:
            await connection.execute(
                "INSERT INTO claims (org_id, id, kind, scope, scope_key, lease_class, enforcement, holder_session_id, "
                "holder_member_id, mode, state, named_key, created_via, fencing_token, granted_at, lease_end) "
                "VALUES ($1, $2, 'named', $3, hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $3, "
                "0), 'connector', 'advisory', $4, $5, 'exclusive', 'granted', $6, 'mcp', "
                "nextval('baton.fencing_token_seq'), now(), now() + interval '10 minutes')",
                org.id,
                uuid.uuid4(),
                f"named:{holding}",
                session_id,
                org.member_id,
                f"lock:{holding}",
            )
    return session_id


async def settled_state(baton: Any, org: Organization, session_id: uuid.UUID) -> str:
    """The session's state once no sweep holds its row. The running server sweeps every second and locks the rows it
    sweeps ``FOR NO KEY UPDATE SKIP LOCKED``, so the test's own sweep skips a session the server's sweep holds, and
    that sweep decides it instead: ``FOR SHARE`` waits for it to commit, then reads what it decided."""
    async with baton.transaction("baton_app", org.id) as connection:
        return await connection.fetchval(
            "SELECT state FROM baton.sessions WHERE org_id = $1 AND id = $2 FOR SHARE", org.id, session_id
        )


async def test_a_stale_chat_session_stays_live_while_its_connector_claims_lease_runs_past_the_stale_timeout(
    application: Running, organization: Organization, baton: Any
) -> None:
    holding = await quiet_chat_session(baton, organization, holding="pricing-chapter")
    empty_handed = await quiet_chat_session(baton, organization)
    sessions = application.bean(SessionService)

    await application.in_unit(organization.id, None, lambda: sessions.sweep(organization.id))

    assert await settled_state(baton, organization, holding) == "stale"
    assert await settled_state(baton, organization, empty_handed) == "ended"

    # A minute after the claim's lease ends, nothing live holds the session: the next sweep ends it. The session row
    # is held FOR SHARE while the lease changes, so a server sweep that read the old lease commits first, and every
    # sweep after it reads the new one.
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "SELECT 1 FROM baton.sessions WHERE org_id = $1 AND id = $2 FOR SHARE", organization.id, holding
        )
        await connection.execute(
            "UPDATE claims SET lease_end = now() - interval '1 minute' WHERE org_id = $1 AND holder_session_id = $2",
            organization.id,
            holding,
        )
    await application.in_unit(organization.id, None, lambda: sessions.sweep(organization.id))

    assert await settled_state(baton, organization, holding) == "ended"
