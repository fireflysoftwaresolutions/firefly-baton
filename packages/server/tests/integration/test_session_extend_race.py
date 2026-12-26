"""A claim granted to a session that a revocation ends at the same moment, through the whole server on PostgreSQL 17
(claims.md P1 step 7, D514).

A grant extends its session's lease in its own unit, after its scope lock. Here another unit ends the session the
way a revocation does (its row locked, ``state`` set to ended) and commits while the grant waits for that row. The
lease extension checks in the same statement that the session is live, so the grant fails as ``session-ended``
and rolls back: no granted claim of the ended session, and no lease past its end.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.application.authentication import Authenticator
from baton_server.shared.kernel.errors import Conflict
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_revocation_session_end_race import lock_waiters
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def test_a_grant_to_a_session_ended_while_it_waits_fails_as_session_ended(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    token = await issue(organization)
    principal = await application.bean(Authenticator).authenticate_bearer(token, "req-extend-race")
    sessions = application.bean(SessionService)
    request = SessionStartRequest(
        host_kind="claude-code", host_session_id=uuid.uuid4().hex, remote=f"github.com/{organization.slug}/repo"
    )
    begun = await application.in_unit(organization.id, principal.member_id, lambda: sessions.start(principal, request))
    session_id = begun.session.id

    claims = application.bean(ClaimService)
    spec = ClaimSpec(
        kind=ResourceKind.PATH, source_id=organization.source_id, patterns=("minutes/2026/**",), session_id=session_id
    )

    async def grant() -> Any:
        return await application.in_unit(organization.id, principal.member_id, lambda: claims.request(principal, spec))

    async with baton.transaction("baton_app", organization.id) as revocation:
        await revocation.execute(
            "SELECT id FROM baton.sessions WHERE org_id = $1 AND id = $2 FOR UPDATE", organization.id, session_id
        )
        granting = asyncio.create_task(grant())
        await lock_waiters(baton, 1)  # the grant read the session live, holds its scope and waits to extend its lease
        await revocation.execute(
            "UPDATE baton.sessions SET state = 'ended', ended_at = now(), lease_end = now(), "
            "end_reason = 'token_revoked' WHERE org_id = $1 AND id = $2",
            organization.id,
            session_id,
        )
    with pytest.raises(Conflict) as refused:
        await granting

    assert refused.value.slug == "session-ended"
    async with baton.connect() as connection:
        held = await connection.fetchval(
            "SELECT count(*) FROM baton.claims WHERE org_id = $1 AND holder_session_id = $2 AND state = 'granted'",
            organization.id,
            session_id,
        )
        row = await connection.fetchrow(
            "SELECT lease_end, ended_at FROM baton.sessions WHERE org_id = $1 AND id = $2", organization.id, session_id
        )
    assert held == 0
    assert row is not None
    assert row["lease_end"] <= row["ended_at"], "no lease past the session's end"
