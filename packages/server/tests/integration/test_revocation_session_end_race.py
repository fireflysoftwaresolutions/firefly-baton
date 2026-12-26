"""A device revocation and a normal end of one of its sessions at the same moment, through the whole server on
PostgreSQL 17 (ADR 0052 decision 1, D461, D513).

The revocation reads the device's live sessions and their claim scopes without a lock, takes the scope locks in
order, then locks the session rows ``FOR UPDATE`` in order and ends only the sessions still live. Here the host ends
one of the two sessions while the revocation runs: the host's end holds the session's scopes and waits for its row,
which another connection holds; the revocation queues behind the host's scope locks, or, when that session holds no
claim and so no scope, behind its row. What the revocation waits on is the order itself: a scope's advisory lock
before any session row. A revocation that locked the rows first would queue for the row, and PostgreSQL would break
the deadlock and the retry reach the same end state, so only the wait tells the orders apart. Once the row is free,
the host's end commits first, so the revocation finds that session ended and leaves it alone: one end per session,
the host's reason kept, the other session ended for the lost device, and the revocation counts only what it ended.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.api import ExecutionApi
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.execution.domain.sessions import EndReason
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.domain.events import DeviceRevoked
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.persistence.retryable import retry_transient
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import MODERN, connected, path_claim, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def started(served: Running, principal: Principal, org: Organization, name: str) -> uuid.UUID:
    request = SessionStartRequest(
        host_kind="claude-code", host_session_id=name, branch="main", remote=f"github.com/{org.slug}/repo"
    )
    sessions = served.bean(SessionService)
    begun = await served.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
    return begun.session.id


async def claim(served: Running, token: str, org: Organization, session_id: uuid.UUID, pattern: str) -> None:
    async with connected(served.url, token, MODERN) as client:
        held = await client.call_tool("baton_claim", {**path_claim(org, pattern), "session": encode("ses", session_id)})
    assert not held.is_error, text_of(held)


async def lock_waiters(baton: Any, count: int) -> list[str]:
    """Once ``count`` of the server's connections wait for a lock, what each waits on, sorted: ``advisory`` (a claim
    scope), ``transactionid`` (a row another transaction holds) or ``tuple`` (a row another waiter is first in line
    for)."""
    async with baton.connect() as observer:
        for _ in range(5000):
            waits = await observer.fetch(
                "SELECT wait_event FROM pg_stat_activity WHERE datname = current_database() "
                "AND wait_event_type = 'Lock' AND usename = 'baton_app'"
            )
            if len(waits) >= count:
                return sorted(str(row["wait_event"]) for row in waits)
    raise AssertionError(f"{count} units never waited for a lock")


async def blocked_by(baton: Any, pid: int) -> None:
    """Until one of the server's connections waits for an advisory lock the connection ``pid`` holds."""
    async with baton.connect() as observer:
        for _ in range(5000):
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_app' "
                "AND wait_event = 'advisory' AND $1 = ANY(pg_blocking_pids(pid))",
                pid,
            ):
                return
    raise AssertionError(f"no unit waited for the advisory lock of connection {pid}")


async def scope_key(baton: Any, org: Organization, claim_id: uuid.UUID) -> int:
    async with baton.connect() as connection:
        return int(
            await connection.fetchval(
                "SELECT scope_key FROM baton.claims WHERE org_id = $1 AND id = $2", org.id, claim_id
            )
        )


@pytest.mark.parametrize("holds_a_claim", [True, False], ids=["with-a-claim", "without-claims"])
async def test_a_revocation_and_a_hosts_end_of_the_same_session_end_it_once(
    holds_a_claim: bool,
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    token = await issue(organization)
    principal = await application.bean(Authenticator).authenticate_bearer(token, "req-revocation-race")
    ending = await started(application, principal, organization, "host-ends-it")
    other = await started(application, principal, organization, "revocation-ends-it")
    if holds_a_claim:  # the scope locks order the two ends; without a claim only the session rows do
        await claim(application, token, organization, ending, "chapters/one/**")
    await claim(application, token, organization, other, "chapters/two/**")
    sessions, execution = application.bean(SessionService), application.bean(ExecutionApi)
    revoked = DeviceRevoked(organization.id, organization.device_id, lost=True)

    async def host_end() -> None:
        await application.in_unit(
            organization.id,
            principal.member_id,
            lambda: sessions.end(principal, ending, reason=EndReason.HOST_END),
        )

    async def revocation() -> None:
        await application.in_unit(organization.id, None, lambda: execution.on_device_revoked(revoked))

    async with baton.connect() as holder, holder.transaction():
        await holder.execute(
            "SELECT id FROM baton.sessions WHERE org_id = $1 AND id = $2 FOR UPDATE", organization.id, ending
        )
        host = asyncio.create_task(host_end())
        await lock_waiters(baton, 1)  # the host's end holds the session's scopes, if any, and waits for its row
        revoking = asyncio.create_task(revocation())
        waits = await lock_waiters(baton, 2)  # the revocation waits behind it, on the scopes or on the row
    await host
    await revoking

    # D513: with a claim, the revocation queues for the scope the host's end holds, before it locks any session row;
    # without one, the host holds no scope and the revocation, its scopes locked, queues for the row behind the host
    assert waits == (["advisory", "transactionid"] if holds_a_claim else ["transactionid", "tuple"])

    async with baton.connect() as connection:
        rows = await connection.fetch(
            "SELECT s.id, s.state, s.end_reason, "
            "(SELECT count(*) FROM baton.journal_entries e WHERE e.org_id = s.org_id AND e.type = 'session.ended' "
            "AND e.subject_id = s.id::text) AS ends "
            "FROM baton.sessions s WHERE s.org_id = $1 AND s.id = ANY($2::uuid[])",
            organization.id,
            [ending, other],
        )
        held = await connection.fetchval(
            "SELECT count(*) FROM baton.claims WHERE org_id = $1 AND holder_session_id = ANY($2::uuid[]) "
            "AND state = 'granted'",
            organization.id,
            [ending, other],
        )
    found = {row["id"]: (row["state"], row["end_reason"], row["ends"]) for row in rows}
    assert found == {ending: ("ended", "host_end", 1), other: ("ended", "device_lost", 1)}
    assert held == 0
    assert (revoked.ended.sessions_ended, revoked.ended.claims_released) == (1, 1), "only what the revocation ended"


async def test_a_scope_a_session_gains_while_its_revocation_waits_is_locked_before_the_session_row(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    """D513: the revocation reads its session's scopes, then waits for one of them; meanwhile the session claims a
    dataset, in a scope the revocation never locked, and another unit takes that scope and then needs the session's
    row, as a grant that extends the session's lease does. The revocation reads the scopes again under its row lock,
    starts again and locks the new scope before the row, so the other unit gets the row at once: no deadlock for
    PostgreSQL to break, and the revocation releases both claims."""
    token = await issue(organization)
    principal = await application.bean(Authenticator).authenticate_bearer(token, "req-revocation-gained-scope")
    session = await started(application, principal, organization, "revoked-while-claiming")
    await claim(application, token, organization, session, "chapters/one/**")
    async with baton.connect() as connection:
        first_claim = await connection.fetchval(
            "SELECT id FROM baton.claims WHERE org_id = $1 AND holder_session_id = $2", organization.id, session
        )
    execution = application.bean(ExecutionApi)
    facts: list[DeviceRevoked] = []

    @retry_transient
    async def revocation() -> None:  # one fact per attempt, as each run of the revoking command publishes its own
        fact = DeviceRevoked(organization.id, organization.device_id, lost=True)
        facts.append(fact)
        await application.in_unit(organization.id, None, lambda: execution.on_device_revoked(fact))

    async with baton.connect() as first, baton.connect() as second:
        async with first.transaction():
            await first.execute("SELECT pg_advisory_xact_lock($1)", await scope_key(baton, organization, first_claim))
            revoking = asyncio.create_task(revocation())
            await blocked_by(baton, await first.fetchval("SELECT pg_backend_pid()"))  # its scopes read, it waits
            async with connected(application.url, token, MODERN) as client:
                gained = await client.call_tool(
                    "baton_claim",
                    {
                        "resource": {"kind": "dataset", "dataset": {"namespace": "warehouse://dw", "name": "sales"}},
                        "mode": "exclusive",
                        "session": encode("ses", session),
                    },
                )
            assert not gained.is_error, text_of(gained)
            async with baton.connect() as connection:
                second_claim = await connection.fetchval(
                    "SELECT id FROM baton.claims WHERE org_id = $1 AND holder_session_id = $2 AND kind = 'dataset'",
                    organization.id,
                    session,
                )
            holding = second.transaction()
            await holding.start()
            await second.execute("SELECT pg_advisory_xact_lock($1)", await scope_key(baton, organization, second_claim))
        await blocked_by(baton, await second.fetchval("SELECT pg_backend_pid()"))  # the revocation waits for it
        try:
            await second.execute(
                "SELECT id FROM baton.sessions WHERE org_id = $1 AND id = $2 FOR NO KEY UPDATE NOWAIT",
                organization.id,
                session,
            )
            row_free = True
        except asyncpg.exceptions.LockNotAvailableError:
            row_free = False
        await holding.rollback()
    await revoking

    async with baton.connect() as connection:
        ended = await connection.fetchrow(
            "SELECT state, end_reason FROM baton.sessions WHERE org_id = $1 AND id = $2", organization.id, session
        )
        claims = await connection.fetch(
            "SELECT id, state, ended_reason FROM baton.claims WHERE org_id = $1 AND holder_session_id = $2",
            organization.id,
            session,
        )
    assert row_free, "the revocation held the session's row while it waited for a scope"
    assert (ended["state"], ended["end_reason"]) == ("ended", "device_lost")
    assert {row["id"]: (row["state"], row["ended_reason"]) for row in claims} == {
        first_claim: ("released", "device_lost"),
        second_claim: ("released", "device_lost"),
    }
    assert (facts[-1].ended.sessions_ended, facts[-1].ended.claims_released) == (1, 2)
