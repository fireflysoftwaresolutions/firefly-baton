# ruff: noqa: S608
# The SQL names tables and roles from the catalog or the test itself, never from input.
"""Rules the schema enforces by itself, whatever code writes the rows: claim pattern liveness, the claim scope key,
immutable texts and the caps on rows that exist before an organization is known.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

import asyncpg
import pytest


def sha(text: str) -> bytes:
    return hashlib.sha256(text.encode()).digest()


async def insert_claim(
    connection: asyncpg.Connection, org: Any, session: uuid.UUID, state: str, *, scope_key: str | None = None
) -> uuid.UUID:
    claim = uuid.uuid4()
    granted = state == "granted"
    await connection.execute(
        "INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id, "
        "holder_member_id, mode, state, source_id, created_via, fencing_token, granted_at, hold_until, ended_at, "
        "ended_reason) VALUES ($1, $2, 'path', 'path:' || $3::uuid::text, "
        f"{scope_key or 'hashtextextended($4, 0)'}, $5, 'session', $6, $7, 'exclusive', $8, $3::uuid, 'hook', "
        "CASE WHEN $9 THEN nextval('baton.fencing_token_seq') END, CASE WHEN $9 THEN now() END, "
        "CASE WHEN $9 THEN now() + interval '8 hours' END, CASE WHEN $9 THEN NULL ELSE now() END, "
        "CASE WHEN $9 THEN NULL ELSE 'denied' END)",
        org.id,
        claim,
        org.source_id,
        f"baton:claim-scope:{org.id}:path:{org.source_id}",
        org.project_id,
        session,
        org.member_id,
        state,
        granted,
    )
    await connection.execute(
        "INSERT INTO baton.claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, "
        "is_literal) VALUES ($1, $2, 0, $3, 'src/**', 'src/**', 'src', false)",
        org.id,
        claim,
        org.source_id,
    )
    return claim


async def live_session(connection: asyncpg.Connection, org: Any) -> uuid.UUID:
    session = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, "
        "liveness, trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, $7, 'claude-code', 'heartbeat', 'device_hook', "
        "now() + interval '10 minutes')",
        org.id,
        session,
        org.member_id,
        org.agent_id,
        org.device_id,
        org.project_id,
        org.source_id,
    )
    return session


async def pattern_live(connection: asyncpg.Connection, org: Any, claim: uuid.UUID) -> bool | None:
    return await connection.fetchval(
        "SELECT live FROM baton.claim_patterns WHERE org_id = $1 AND claim_id = $2", org.id, claim
    )


async def test_patterns_of_a_denied_claim_never_enter_the_candidate_index(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        session = await live_session(connection, organization)
        denied = await insert_claim(connection, organization, session, "denied")
        assert await pattern_live(connection, organization, denied) is False


async def test_patterns_leave_the_candidate_index_when_their_claim_ends(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        session = await live_session(connection, organization)
        claim = await insert_claim(connection, organization, session, "granted")
        assert await pattern_live(connection, organization, claim) is True
        await connection.execute(
            "UPDATE baton.claims SET state = 'released', ended_at = now(), ended_reason = 'released' "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            claim,
        )
        assert await pattern_live(connection, organization, claim) is False


async def test_a_claim_whose_scope_key_is_not_its_lock_key_is_refused(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        session = await live_session(connection, organization)
        with pytest.raises(asyncpg.CheckViolationError, match="claims_scope_key_ck"):
            await insert_claim(connection, organization, session, "granted", scope_key="hashtextextended($4 || 'x', 0)")


async def insert_text(connection: asyncpg.Connection, org: Any) -> uuid.UUID:
    text_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'note', $3, 'hello', $4, $5)",
        org.id,
        text_id,
        org.member_id,
        sha("salt")[:16],
        sha("commitment"),
    )
    return text_id


async def test_a_text_changes_only_by_erasure(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        text_id = await insert_text(connection, organization)
        with pytest.raises(asyncpg.CheckViolationError, match="only by erasure"):
            await connection.execute(
                "UPDATE baton.texts SET body = 'rewritten' WHERE org_id = $1 AND id = $2", organization.id, text_id
            )
    async with baton.transaction("baton_app", organization.id) as connection:
        text_id = await insert_text(connection, organization)
        await connection.execute(
            "UPDATE baton.texts SET body = NULL, salt = NULL, erased_at = now() WHERE org_id = $1 AND id = $2",
            organization.id,
            text_id,
        )
        erased = await connection.fetchrow(
            "SELECT body, commitment FROM baton.texts WHERE org_id = $1 AND id = $2", organization.id, text_id
        )
        assert (erased["body"], erased["commitment"]) == (None, sha("commitment"))
        with pytest.raises(asyncpg.CheckViolationError, match="only by erasure"):
            await connection.execute(
                "UPDATE baton.texts SET body = 'back', salt = $3, erased_at = NULL WHERE org_id = $1 AND id = $2",
                organization.id,
                text_id,
                sha("salt")[:16],
            )


async def test_the_runtime_role_cannot_rewrite_a_texts_commitment(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        text_id = await insert_text(connection, organization)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.execute(
                "UPDATE baton.texts SET commitment = $3 WHERE org_id = $1 AND id = $2",
                organization.id,
                text_id,
                sha("other"),
            )


@pytest.fixture
async def device_authorizations_at_the_cap(baton: Any) -> Any:
    marker = uuid.uuid4().hex[:6]
    async with baton.connect("baton_app") as connection:
        existing = await connection.fetchval(
            "SELECT count(*) FROM baton.device_authorizations WHERE status = 'pending' AND expires_at > now()"
        )
        await connection.execute(
            "INSERT INTO baton.device_authorizations (id, device_code_hash, user_code, client_id, requested_name, "
            "platform, expires_at) SELECT gen_random_uuid(), sha256(convert_to($1 || g, 'UTF8')), "
            "(SELECT string_agg(substr('BCDFGHJKLMNPQRSTVWXZ', 1 + ((g / (20 ^ i)::int) % 20), 1), '' ORDER BY i) "
            "   FROM generate_series(0, 3) i) || '-' || "
            "(SELECT string_agg(substr('BCDFGHJKLMNPQRSTVWXZ', 1 + ((length($1) * 7 + i) % 20), 1), '' ORDER BY i) "
            "   FROM generate_series(0, 3) i), "
            "'baton-cli', 'laptop', 'macos', now() + interval '5 minutes' FROM generate_series(1, $2) g",
            marker,
            1000 - existing,
        )
    yield marker
    async with baton.connect("baton_app") as connection:
        await connection.execute("DELETE FROM baton.device_authorizations")


async def test_no_device_authorization_past_a_thousand_pending(
    baton: Any, device_authorizations_at_the_cap: str
) -> None:
    async with baton.connect("baton_app") as connection:
        with pytest.raises(asyncpg.ProgramLimitExceededError, match="too many pending device authorizations"):
            await connection.execute(
                "INSERT INTO baton.device_authorizations (id, device_code_hash, user_code, client_id, requested_name, "
                "platform, expires_at) VALUES ($1, $2, 'ZZZZ-ZZZZ', 'baton-cli', 'one more', 'linux', "
                "now() + interval '5 minutes')",
                uuid.uuid4(),
                sha("one more"),
            )


async def test_no_console_sign_in_attempt_past_a_thousand(baton: Any) -> None:
    async with baton.connect("baton_app") as connection:
        try:
            await connection.execute(
                "INSERT INTO baton.console_login_attempts (state_hash, nonce, code_verifier) "
                "SELECT sha256(convert_to('state' || g, 'UTF8')), repeat('n', 22), repeat('v', 43) "
                "FROM generate_series(1, 1000) g"
            )
            with pytest.raises(asyncpg.ProgramLimitExceededError, match="too many console sign-in attempts"):
                await connection.execute(
                    "INSERT INTO baton.console_login_attempts (state_hash, nonce, code_verifier) "
                    "VALUES ($1, repeat('n', 22), repeat('v', 43))",
                    sha("one more"),
                )
        finally:
            await connection.execute("DELETE FROM baton.console_login_attempts")
