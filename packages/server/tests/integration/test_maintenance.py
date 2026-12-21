# ruff: noqa: E501, S608
# SQL statements, one per line.
# The SQL names tables and roles from the catalog or the test itself, never from input.
"""The scheduled maintenance: short-lived rows removed in batches per organization, and journal partitions kept
ahead and dropped when retention empties them (data-model.md, "Retention, partitions and erasure")."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from baton_server.shared.persistence.maintenance import CLEANUPS, MaintenanceJobs
from packages.server.tests.integration.units import slice_of


@pytest.fixture
async def jobs(baton: Any, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MaintenanceJobs]:
    monkeypatch.setattr(MaintenanceJobs, "BATCH_SIZE", 2)  # batches of two rows, so every cleanup loops
    async with slice_of(baton, MaintenanceJobs, pool_size=3) as context:
        yield context.get_bean(MaintenanceJobs)


def sha(value: object) -> bytes:
    return hashlib.sha256(str(value).encode()).digest()


async def short_lived_rows(baton: Any, org: Any, age: str) -> uuid.UUID:
    """One row of each organization table a cleanup covers, then dated ``age`` back by the superuser."""
    session = uuid.uuid4()
    environment = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, host_kind, liveness, trust, lease_end) "
            "VALUES ($1, $2, $3, $4, $5, 'claude-code', 'heartbeat', 'device_hook', now())",
            org.id,
            session,
            org.member_id,
            org.agent_id,
            org.device_id,
        )
        for n in range(3):
            claim = uuid.uuid4()
            await connection.execute(
                "INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, lease_class, holder_session_id, mode, state, "
                "named_key, created_via, ended_at, ended_reason) VALUES ($1, $2, 'named', 'named:x:' || $3::text, "
                "hashtextextended('baton:claim-scope:' || $5::text || ':named:x:' || $3::text, 0), 'session', $4, "
                "'exclusive', 'released', 'x:' || $3::text, 'api', now(), 'released')",
                org.id,
                claim,
                f"{n}-{age.replace(' ', '')}",
                session,
                str(org.id),
            )
            await connection.execute(
                "INSERT INTO baton.claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, "
                "is_literal) VALUES ($1, $2, 0, $3, 'a', 'a', '', true)",
                org.id,
                claim,
                org.source_id,
            )
        await connection.execute(
            "INSERT INTO baton.live_events (id, org_id, audience, type, event) VALUES (nextval('baton.live_event_seq'), $1, 'org:', 't', '{}')",
            org.id,
        )
        await connection.execute(
            "INSERT INTO baton.session_notices (org_id, id, session_id, kind, payload) VALUES ($1, $2, $3, 'message', '{}')",
            org.id,
            uuid.uuid4(),
            session,
        )
        await connection.execute(
            "INSERT INTO baton.idempotency_keys (org_id, principal_id, key, method, route, body_sha256) "
            "VALUES ($1, $2, 'k', 'POST', '/v1/x', $3)",
            org.id,
            uuid.uuid4(),
            sha(session),
        )
        await connection.execute(
            "INSERT INTO baton.client_events (org_id, session_id, client_seq, kind) VALUES ($1, $2, 1, 'edit.done')",
            org.id,
            session,
        )
        await connection.execute(
            "INSERT INTO baton.watch_client_events (org_id, device_id, client_seq) "
            "VALUES ($1, $2, (SELECT coalesce(max(client_seq), 0) + 1 FROM baton.watch_client_events "
            "WHERE org_id = $1 AND device_id = $2))",
            org.id,
            org.device_id,
        )
        await connection.execute(
            "INSERT INTO baton.runner_environments (org_id, id, platform, name, issuer, audience, jwks_uri, "
            "environment_claim, environment_value, created_by_member_id) VALUES ($1, $2, 'codex-cloud', 'env', "
            "'https://i.test', 'baton', 'https://i.test/jwks', 'env', $3, $4)",
            org.id,
            environment,
            str(environment),
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO baton.runner_token_uses (org_id, environment_id, jti_hash, used_until) VALUES ($1, $2, $3, now())",
            org.id,
            environment,
            sha(environment),
        )
        await connection.execute(
            "INSERT INTO baton.active_intervals (org_id, id, session_id, agent_id, period, last_event_at) "
            "VALUES ($1, $2, $3, $4, tstzrange(now() - interval '1 minute', now()), now())",
            org.id,
            uuid.uuid4(),
            session,
            org.agent_id,
        )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")  # dating rows back, as a restore would
        interval = f"interval '{age}'"
        await connection.execute(
            f"UPDATE baton.claims SET ended_at = now() - {interval} WHERE holder_session_id = $1", session
        )
        for table, column in (
            ("live_events", "created_at"),
            ("session_notices", "created_at"),
            ("idempotency_keys", "created_at"),
            ("client_events", "received_at"),
            ("watch_client_events", "received_at"),
            ("runner_token_uses", "used_until"),
            ("active_intervals", "last_event_at"),
        ):
            await connection.execute(
                f"UPDATE baton.{table} SET {column} = {column} - {interval} WHERE org_id = $1", org.id
            )
    return session


async def counts(baton: Any, org: Any) -> dict[str, int]:
    tables = [
        "claims",
        "claim_patterns",
        "live_events",
        "session_notices",
        "idempotency_keys",
        "client_events",
        "watch_client_events",
        "runner_token_uses",
        "active_intervals",
    ]
    async with baton.connect() as connection:
        return {
            table: await connection.fetchval(f"SELECT count(*) FROM baton.{table} WHERE org_id = $1", org.id)
            for table in tables
        }


async def test_rows_past_their_retention_are_removed_in_every_organization(
    baton: Any, jobs: MaintenanceJobs, organization: Any, other_organization: Any
) -> None:
    for org in (organization, other_organization):
        await short_lived_rows(baton, org, "400 days")
    await jobs.remove_expired_rows()
    for org in (organization, other_organization):
        assert await counts(baton, org) == {
            # ended claims are tracked state: their cleanup is journaled by the coordination context (ADR 0036)
            "claims": 3,
            "claim_patterns": 3,
            **dict.fromkeys(
                [
                    "live_events",
                    "session_notices",
                    "idempotency_keys",
                    "client_events",
                    "watch_client_events",
                    "runner_token_uses",
                    "active_intervals",
                ],
                0,
            ),
        }


async def test_rows_inside_their_retention_are_kept(baton: Any, jobs: MaintenanceJobs, organization: Any) -> None:
    await short_lived_rows(baton, organization, "1 minute")
    await jobs.remove_expired_rows()
    remaining = await counts(baton, organization)
    assert remaining == {
        "claims": 3,
        "claim_patterns": 3,
        "live_events": 1,
        "session_notices": 1,
        "idempotency_keys": 1,
        "client_events": 1,
        "watch_client_events": 1,
        "runner_token_uses": 0,
        "active_intervals": 1,
    }  # a runner token use is kept only until its token expires


async def test_a_legal_hold_keeps_active_intervals_like_the_journal(
    baton: Any, jobs: MaintenanceJobs, organization: Any
) -> None:
    await short_lived_rows(baton, organization, "400 days")
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE baton.organizations SET legal_hold = true WHERE id = $1", organization.id)
    await jobs.remove_expired_rows()
    remaining = await counts(baton, organization)
    assert remaining["active_intervals"] == 1
    assert remaining["live_events"] == 0


async def test_rows_that_precede_an_organization_expire_too(baton: Any, jobs: MaintenanceJobs) -> None:
    marker = uuid.uuid4().hex[:8]
    async with baton.connect("baton_app") as connection:
        await connection.execute(
            "INSERT INTO baton.device_authorizations (id, device_code_hash, user_code, client_id, requested_name, "
            "platform, status, expires_at) VALUES ($1, $2, 'BCDF-GHJK', 'baton-cli', $3, 'macos', 'expired', now())",
            uuid.uuid4(),
            sha(marker),
            marker,
        )
        await connection.execute(
            "INSERT INTO baton.console_login_attempts (state_hash, nonce, code_verifier) VALUES ($1, repeat('n', 22), repeat('v', 43))",
            sha(marker),
        )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        await connection.execute(
            "UPDATE baton.device_authorizations SET created_at = now() - interval '2 days', expires_at = now() - "
            "interval '2 days' + interval '10 minutes' WHERE requested_name = $1",
            marker,
        )
        await connection.execute(
            "UPDATE baton.console_login_attempts SET created_at = now() - interval '11 minutes' WHERE state_hash = $1",
            sha(marker),
        )
    await jobs.remove_expired_rows()
    async with baton.connect() as connection:
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM baton.device_authorizations WHERE requested_name = $1", marker
            )
            == 0
        )
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM baton.console_login_attempts WHERE state_hash = $1", sha(marker)
            )
            == 0
        )


async def test_every_cleanup_reads_through_an_index_on_its_age_column(baton: Any) -> None:
    async with baton.connect() as connection:
        for cleanup in CLEANUPS:
            indexed = await connection.fetchval(
                "SELECT count(*) FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0] "
                "WHERE i.indrelid = $1::regclass AND a.attname = $2",
                f"baton.{cleanup.table}",
                cleanup.age_column,
            )
            assert indexed >= 1, f"{cleanup.table}.{cleanup.age_column} has no index to clean up by"


async def test_partition_maintenance_keeps_months_ahead_and_reports_what_it_did(
    baton: Any, jobs: MaintenanceJobs
) -> None:
    created, dropped = await jobs.maintain_journal_partitions(months_ahead=6)
    again, _ = await jobs.maintain_journal_partitions(months_ahead=6)
    async with baton.connect() as connection:
        ahead = await connection.fetchval(
            "SELECT count(*) FROM pg_inherits WHERE inhparent = 'baton.journal_entries'::regclass"
        )
    assert created >= 0
    assert dropped >= 0
    assert again == 0
    assert ahead >= 7
