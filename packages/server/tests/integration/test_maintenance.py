# ruff: noqa: E501, S608
# SQL statements, one per line.
# The SQL names tables and roles from the catalog or the test itself, never from input.
"""The scheduled maintenance: short-lived rows removed in batches per organization, and journal partitions kept
ahead and dropped when retention empties them (data-model.md, "Retention, partitions and erasure")."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from baton_server.shared.persistence.maintenance import CLEANUPS, MaintenanceJobs
from packages.server.tests.integration.test_sign_in_schema import BROKER_CODE, add_provider
from packages.server.tests.integration.units import slice_of


@contextlib.asynccontextmanager
async def jobs_slice(database: Any) -> AsyncIterator[MaintenanceJobs]:
    """The jobs bean on ``database`` as baton_app; the slice keeps pyfly's scheduler off, so only the test runs them."""
    async with slice_of(database, MaintenanceJobs, pool_size=3) as context:
        yield context.get_bean(MaintenanceJobs)


@pytest.fixture
async def jobs(baton: Any, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MaintenanceJobs]:
    monkeypatch.setattr(MaintenanceJobs, "BATCH_SIZE", 2)  # batches of two rows, so every cleanup loops
    async with jobs_slice(baton) as jobs:
        yield jobs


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


async def floor_of(baton: Any, org: Any) -> Any:
    """The organization's activity retention floor, or None before any retention applied one."""
    async with baton.transaction("baton_app", org.id) as connection:
        return await connection.fetchval("SELECT cutoff FROM baton.activity_retention_floors WHERE org_id = $1", org.id)


async def months_back(baton: Any, org: Any, months: int) -> Any:
    async with baton.transaction("baton_app", org.id) as connection:
        return await connection.fetchval("SELECT now() - make_interval(months => $1)", months)


async def test_the_active_intervals_cleanup_raises_the_retention_floor_to_its_cutoff_and_never_lowers_it(
    baton: Any, jobs: MaintenanceJobs, organization: Any
) -> None:
    """The cleanup records the cutoff it applies, now() less retention_months, as the organization's floor in the
    unit that removes; a later run under a longer retention, or under a legal hold, leaves the floor where it was, so a
    month it began removing stays refused."""
    await set_retention(baton, organization, 3)
    await short_lived_rows(baton, organization, "400 days")
    earliest = await months_back(baton, organization, 3)
    await jobs.remove_expired_rows()
    raised = await floor_of(baton, organization)
    latest = await months_back(baton, organization, 3)
    await set_retention(baton, organization, 120)
    await jobs.remove_expired_rows()
    longer = await floor_of(baton, organization)
    await set_retention(baton, organization, 120, legal_hold=True)
    await jobs.remove_expired_rows()
    held = await floor_of(baton, organization)

    assert raised is not None
    assert earliest <= raised <= latest
    assert (longer, held) == (raised, raised)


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


SUMMARY = "Remove Bea Ortiz from the team Research"
"""A confirmation's summary: baton's fixed words, with the names of the people the change concerns."""


async def confirmation(baton: Any, org: Any, expired: str) -> tuple[uuid.UUID, uuid.UUID]:
    """A person confirmation asked from Ana's laptop and its summary text, which expired ``expired`` back."""
    confirmation_id, summary = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'summary', $3, $4, $5, $6)",
            org.id,
            summary,
            org.member_id,
            SUMMARY,
            b"s" * 16,
            sha(summary),
        )
        await connection.execute(
            "INSERT INTO baton.person_confirmations (org_id, id, member_id, device_id, operation, method, path, "
            "query_sha256, body_sha256, summary_text_id, expires_at) VALUES ($1, $2, $3, $4, 'removeTeamMember', "
            "'DELETE', '/v1/teams/tm_x/members/mbr_x', $5, $5, $6, now() + interval '5 minutes')",
            org.id,
            confirmation_id,
            org.member_id,
            org.device_id,
            sha(""),
            summary,
        )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        await connection.execute(
            f"UPDATE baton.person_confirmations SET created_at = now() - interval '{expired}' - interval '5 minutes', "
            f"expires_at = now() - interval '{expired}' WHERE org_id = $1 AND id = $2",
            org.id,
            confirmation_id,
        )
    return confirmation_id, summary


async def test_a_confirmation_a_day_past_its_end_goes_with_its_summary_and_a_newer_one_keeps_both(
    baton: Any, jobs: MaintenanceJobs, organization: Any
) -> None:
    """The summary names the people the change concerns, so it goes with its confirmation, erased as a member's
    erasure erases texts: body and salt cleared, ``erased_at`` set, the commitment kept."""
    _, gone_summary = await confirmation(baton, organization, "25 hours")
    kept, kept_summary = await confirmation(baton, organization, "23 hours")
    await jobs.remove_expired_rows()
    async with baton.connect() as connection:
        rows = await connection.fetch("SELECT id FROM baton.person_confirmations WHERE org_id = $1", organization.id)
        texts = {
            row["id"]: (row["body"], row["salt"], row["erased_at"] is not None, row["commitment"])
            for row in await connection.fetch(
                "SELECT id, body, salt, erased_at, commitment FROM baton.texts WHERE org_id = $1 AND id = ANY($2::uuid[])",
                organization.id,
                [gone_summary, kept_summary],
            )
        }
    assert [row["id"] for row in rows] == [kept]
    assert texts == {
        gone_summary: (None, None, True, sha(gone_summary)),
        kept_summary: (SUMMARY, b"s" * 16, False, sha(kept_summary)),
    }


CLAIMS = '{"email": "ana@example.test", "name": "Ana Ruiz", "sub": "ana-at-the-company"}'
"""What arrived in a test sign-in: the claims of the admin who ran it, personal data."""


async def provider_tests(
    baton: Any, org: Any, *tests: tuple[str, str | None], passed: int | None = None
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """The organization's provider and a test of its live settings for each (how long ago it started, how long ago
    it passed with Ana's claims, or None: it still waits for its sign-in). The provider names test ``passed`` as its
    passed test, which lets an admin turn it on until 24 hours after the pass."""
    ids = [uuid.uuid4() for _ in tests]
    async with baton.transaction("baton_app", org.id) as connection:
        provider = await add_provider(connection, org)
        for test, (_, ended) in zip(ids, tests, strict=True):
            await connection.execute(
                "INSERT INTO baton.identity_provider_tests (org_id, id, provider_id, of_settings, provider_version, "
                "state, arrived, started_by_member_id, ended_at) VALUES ($1, $2, $3, 'live', 1, "
                "CASE WHEN $4::boolean THEN 'passed' ELSE 'waiting_for_sign_in' END, "
                "CASE WHEN $4::boolean THEN $5::jsonb END, $6, CASE WHEN $4::boolean THEN now() END)",
                org.id,
                test,
                provider,
                ended is not None,
                CLAIMS,
                org.member_id,
            )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")  # dating rows back, as a restore would
        for test, (started, ended) in zip(ids, tests, strict=True):
            await connection.execute(
                "UPDATE baton.identity_provider_tests SET started_at = now() - $3::text::interval, "
                "ended_at = now() - $4::text::interval WHERE org_id = $1 AND id = $2",
                org.id,
                test,
                started,
                ended,
            )
        if passed is not None:
            await connection.execute(
                "UPDATE baton.identity_providers p SET passed_test_id = t.id, turn_on_until = t.ended_at + interval "
                "'24 hours' FROM baton.identity_provider_tests t WHERE p.org_id = $1 AND p.id = $2 AND t.org_id = $1 "
                "AND t.id = $3",
                org.id,
                provider,
                ids[passed],
            )
    return provider, ids


async def passed_test(baton: Any, org: Any, provider: uuid.UUID) -> uuid.UUID | None:
    async with baton.connect() as connection:
        return await connection.fetchval(
            "SELECT passed_test_id FROM baton.identity_providers WHERE org_id = $1 AND id = $2", org.id, provider
        )


async def test_a_provider_test_goes_a_day_after_it_ended_with_the_admins_claims(
    baton: Any, jobs: MaintenanceJobs, organization: Any
) -> None:
    """The claims that arrived are the admin's personal data. A test that never ended (its sign-in never came back)
    goes a day after it started. One that passed less than a day ago stays though it started more than a day ago:
    its pass lets an admin turn the provider on until 24 hours after the pass."""
    provider, (never_ended, yesterday, still_counts, today) = await provider_tests(
        baton,
        organization,
        ("25 hours", None),
        ("25 hours 5 minutes", "25 hours"),
        ("24 hours 8 minutes", "23 hours 59 minutes"),
        ("1 hour", "55 minutes"),
        passed=2,
    )
    await jobs.remove_expired_rows()
    remaining = await kept(baton, organization, "identity_provider_tests")
    assert {never_ended, yesterday} & remaining == set()
    assert remaining == {still_counts, today}
    assert await passed_test(baton, organization, provider) == still_counts


async def test_the_provider_lets_go_of_the_passed_test_that_goes(
    baton: Any, jobs: MaintenanceJobs, organization: Any
) -> None:
    """Its foreign key sets ``passed_test_id`` to null: the 24 hours to turn the provider on ended with it."""
    provider, _ = await provider_tests(baton, organization, ("25 hours 5 minutes", "25 hours"), passed=0)
    await jobs.remove_expired_rows()
    assert await kept(baton, organization, "identity_provider_tests") == set()
    assert await passed_test(baton, organization, provider) is None


async def test_an_expired_broker_code_goes_and_a_live_one_stays(
    baton: Any, jobs: MaintenanceJobs, organization: Any
) -> None:
    """A code lives 60 seconds and is redeemed once; one nobody redeemed goes with the sign-in attempts. The live one
    is deleted at the end: every live code of the deployment counts against its cap of 1,000."""
    expired, live = sha(f"expired {organization.id}"), sha(f"live {organization.id}")
    second, minute = dt.timedelta(seconds=-1), dt.timedelta(seconds=60)
    async with baton.connect("baton_app") as connection:  # no organization: Keycloak redeems it before one is known
        try:
            for code in (expired, live):
                await connection.execute(BROKER_CODE, code, organization.id, organization.member_id, second, minute)
            async with baton.connect() as dating, dating.transaction():
                await dating.execute("SET LOCAL session_replication_role = replica")
                await dating.execute(
                    "UPDATE baton.broker_codes SET created_at = now() - interval '2 minutes', auth_time = now() - "
                    "interval '2 minutes', expires_at = now() - interval '1 minute' WHERE code_hash = $1",
                    expired,
                )
            await jobs.remove_expired_rows()
            rows = await connection.fetch(
                "SELECT code_hash FROM baton.broker_codes WHERE code_hash = ANY($1::bytea[])", [expired, live]
            )
        finally:
            await connection.execute("DELETE FROM baton.broker_codes WHERE org_id = $1", organization.id)
    assert [bytes(row["code_hash"]) for row in rows] == [live]


async def console_sessions(baton: Any, org: Any, *ends: str | None) -> list[uuid.UUID]:
    """A console session of Ana for each end, ``ends`` back (None: still live): one logged out, the others expired."""
    web, ids = uuid.uuid4(), [uuid.uuid4() for _ in ends]
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, host_kind, liveness, trust, lease_end) "
            "VALUES ($1, $2, $3, $4, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes')",
            org.id,
            web,
            org.member_id,
            org.agent_id,
        )
        for console in ids:
            await connection.execute(
                "INSERT INTO baton.console_sessions (org_id, id, session_hash, csrf_hash, member_id, baton_session_id, "
                "expires_at, idle_expires_at, auth_time) VALUES ($1, $2, $3, $4, $5, $6, now() + interval '12 hours', "
                "now() + interval '8 hours', now())",
                org.id,
                console,
                sha(console),
                sha(f"csrf {console}"),
                org.member_id,
                web,
            )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        for number, (console, ended) in enumerate(zip(ids, ends, strict=True)):
            if ended is None:
                continue
            # the first logged out half an hour after it began; the others expired after 8 idle hours
            await connection.execute(
                "UPDATE baton.console_sessions SET created_at = now() - $3::text::interval - interval '8 hours', "
                "last_seen_at = now() - $3::text::interval - interval '8 hours', auth_time = now() - $3::text::interval - "
                "interval '8 hours', idle_expires_at = now() - $3::text::interval, expires_at = now() - $3::text::interval + "
                "interval '4 hours', ended_at = CASE WHEN $4 THEN now() - $3::text::interval - interval '7 hours 30 minutes' "
                "END WHERE org_id = $1 AND id = $2",
                org.id,
                console,
                ended,
                number == 0,
            )
    return ids


async def kept(baton: Any, org: Any, table: str) -> set[uuid.UUID]:
    async with baton.connect() as connection:
        return {row["id"] for row in await connection.fetch(f"SELECT id FROM baton.{table} WHERE org_id = $1", org.id)}


async def test_a_console_session_goes_30_days_after_it_ended(
    baton: Any, jobs: MaintenanceJobs, organization: Any
) -> None:
    """Ended sessions add up to a sign-in timeline (DPIA R1): a session goes 30 days after its 12 hours, so at least
    30 days after it ended, logged out or expired."""
    logged_out, expired, recent, live = await console_sessions(
        baton, organization, "31 days", "31 days", "29 days", None
    )
    await jobs.remove_expired_rows()
    remaining = await kept(baton, organization, "console_sessions")
    assert {logged_out, expired} & remaining == set()
    assert remaining == {recent, live}


async def invitations(baton: Any, org: Any, *expired: tuple[str, bool]) -> list[uuid.UUID]:
    """An invitation for each (how long ago it expired, whether Ana accepted it)."""
    ids = [uuid.uuid4() for _ in expired]
    async with baton.transaction("baton_app", org.id) as connection:
        for invitation, (_, accepted) in zip(ids, expired, strict=True):
            await connection.execute(
                "INSERT INTO baton.invitations (org_id, id, email, invited_by, expires_at, accepted_at, member_id) "
                "VALUES ($1, $2, $3, $4, now() + interval '7 days', CASE WHEN $5 THEN now() END, "
                "CASE WHEN $5 THEN $4::uuid END)",
                org.id,
                invitation,
                f"guest-{invitation.hex[:8]}@example.test",
                org.member_id,
                accepted,
            )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        for invitation, (ago, _) in zip(ids, expired, strict=True):
            await connection.execute(
                "UPDATE baton.invitations SET created_at = now() - $3::text::interval - interval '7 days', "
                "expires_at = now() - $3::text::interval, accepted_at = accepted_at - $3::text::interval - interval '1 day' "
                "WHERE org_id = $1 AND id = $2",
                org.id,
                invitation,
                ago,
            )
    return ids


async def test_an_invitation_nobody_accepted_goes_30_days_after_it_expired(
    baton: Any, jobs: MaintenanceJobs, organization: Any
) -> None:
    """It holds the email of someone who never joined; an accepted one stays, as its member's (erased with them)."""
    old, recent, accepted = await invitations(
        baton, organization, ("31 days", False), ("29 days", False), ("400 days", True)
    )
    await jobs.remove_expired_rows()
    remaining = await kept(baton, organization, "invitations")
    assert old not in remaining
    assert remaining == {recent, accepted}


async def colleague(baton: Any, org: Any) -> uuid.UUID:
    """A second member of ``org``, so a cleanup that walks members has more than one to walk."""
    member = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Bea', $3)",
            org.id,
            member,
            f"bea-{member.hex[:8]}@example.test",
        )
    return member


async def inbox_items(
    baton: Any, org: Any, *items: tuple[uuid.UUID, str, bool], ref: tuple[str, str] = ("claim", "clm_x")
) -> list[uuid.UUID]:
    """An inbox item of ``org`` for each (member, age, done), created and (when done) marked done ``age`` back: a
    notice about ``ref`` (its ref type and id)."""
    ids = [uuid.uuid4() for _ in items]
    async with baton.transaction("baton_app", org.id) as connection:
        for item, (member, _, done) in zip(ids, items, strict=True):
            await connection.execute(
                "INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, summary, done_at) "
                "VALUES ($1, $2, $3, 'notice', $5, $6, 'A notice', CASE WHEN $4::boolean THEN now() END)",
                org.id,
                item,
                member,
                done,
                *ref,
            )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        for item, (_, age, _) in zip(ids, items, strict=True):
            await connection.execute(
                f"UPDATE baton.inbox_items SET created_at = now() - interval '{age}', "
                f"done_at = done_at - interval '{age}' WHERE org_id = $1 AND id = $2",
                org.id,
                item,
            )
    return ids


async def kept_inbox_items(baton: Any, org: Any) -> set[uuid.UUID]:
    async with baton.connect() as connection:
        rows = await connection.fetch("SELECT id FROM baton.inbox_items WHERE org_id = $1", org.id)
    return {row["id"] for row in rows}


async def set_retention(baton: Any, org: Any, months: int, *, legal_hold: bool = False) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.organizations SET retention_months = $2, legal_hold = $3 WHERE id = $1",
            org.id,
            months,
            legal_hold,
        )


async def test_inbox_items_past_their_organization_s_journal_retention_go_and_newer_ones_stay(
    baton: Any, jobs: MaintenanceJobs, organization: Any, other_organization: Any
) -> None:
    await set_retention(baton, organization, 3)
    bea = await colleague(baton, organization)
    *_, recent = await inbox_items(
        baton,
        organization,
        (organization.member_id, "4 months", True),
        (organization.member_id, "4 months", False),  # still open: it goes too, as the journal's entries do
        (bea, "4 months", False),
        (organization.member_id, "2 months", True),
    )
    kept = await inbox_items(baton, other_organization, (other_organization.member_id, "4 months", True))
    await jobs.remove_expired_rows()
    assert await kept_inbox_items(baton, organization) == {recent}
    assert await kept_inbox_items(baton, other_organization) == set(kept)  # inside the default 13 months


async def test_a_legal_hold_keeps_inbox_items_past_retention(
    baton: Any, jobs: MaintenanceJobs, organization: Any, other_organization: Any
) -> None:
    await set_retention(baton, organization, 3, legal_hold=True)
    await set_retention(baton, other_organization, 3)
    held = await inbox_items(baton, organization, (organization.member_id, "4 months", True))
    await inbox_items(baton, other_organization, (other_organization.member_id, "4 months", True))
    await jobs.remove_expired_rows()
    assert await kept_inbox_items(baton, organization) == set(held)
    assert await kept_inbox_items(baton, other_organization) == set()


async def test_an_open_standing_ask_past_retention_stays_and_a_closed_one_goes(
    baton: Any, jobs: MaintenanceJobs, organization: Any
) -> None:
    """A standing ask (D493) is current state, not history: lessons that still wait for a project's contributors, a
    placeholder that still waits to be merged, dated when the wait began; once it closes it ages out like any item
    (D560)."""
    await set_retention(baton, organization, 3)
    lessons = ("lessons", "lessons:prj_01jfb0q4z6x8n2m4k6h8g0f2d4")
    placeholder = ("placeholder", "placeholder:mbr_01jfb0q4z6x8n2m4k6h8g0f2d4")
    waiting = [
        *await inbox_items(baton, organization, (organization.member_id, "5 months", False), ref=lessons),
        *await inbox_items(baton, organization, (organization.member_id, "5 months", False), ref=placeholder),
    ]
    await inbox_items(baton, organization, (organization.member_id, "5 months", True), ref=lessons)
    await inbox_items(baton, organization, (organization.member_id, "5 months", True), ref=placeholder)
    await jobs.remove_expired_rows()
    assert await kept_inbox_items(baton, organization) == set(waiting)


async def a_cleanup_waits(baton: Any, cleaning: asyncio.Future[Any]) -> None:
    """Until the cleanup waits for a lock, or has ended."""
    deadline = asyncio.get_running_loop().time() + 60
    async with baton.connect() as observer:
        while not cleaning.done() and asyncio.get_running_loop().time() < deadline:
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_app' "
                "AND wait_event_type = 'Lock'"
            ):
                return


async def test_a_legal_hold_an_admin_sets_while_a_batch_reads_the_cutoff_keeps_the_batch(
    baton: Any, jobs: MaintenanceJobs, organization: Any
) -> None:
    """The batch reads the organization ``FOR SHARE`` in its own unit: a hold that commits between that read and the
    batch's delete would otherwise lose the batch."""
    await set_retention(baton, organization, 3)
    held = await inbox_items(baton, organization, (organization.member_id, "4 months", True))
    async with baton.transaction("baton_app", organization.id) as admin:
        await admin.execute("UPDATE baton.organizations SET legal_hold = true WHERE id = $1", organization.id)
        cleaning = asyncio.ensure_future(jobs.remove_expired_rows())
        await a_cleanup_waits(baton, cleaning)
    await asyncio.wait_for(cleaning, timeout=60)
    assert await kept_inbox_items(baton, organization) == set(held)


INDEX_KEYS = (
    "SELECT array_agg(a.attname ORDER BY k.n) AS keys FROM pg_index i "
    "CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k (attnum, n) "
    "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum "
    "WHERE i.indrelid = $1::regclass AND (i.indpred IS NULL OR pg_get_expr(i.indpred, i.indrelid) = $2) "
    "GROUP BY i.indexrelid"
)


async def test_every_cleanup_has_an_index_that_bounds_its_age_column(baton: Any) -> None:
    """An index whose keys start with the age column, or, for a cleanup that walks each member's rows, with the
    organization, the member and the age column, or, for one that runs per organization, with the organization and the
    age column: each reads only the rows below the cutoff. It is whole, or, for a cleanup that removes ``only`` some
    rows, partial on that same condition, so the rows it never removes stay out of it. The plans themselves are
    checked on the NFR-6 data set (test_maintenance_nfr6.py), where the statistics are real."""
    async with baton.connect() as connection:
        for cleanup in CLEANUPS:
            if cleanup.per_member:
                bounds = [["org_id", "member_id", cleanup.age_column]]
            elif cleanup.per_organization:
                bounds = [[cleanup.age_column], ["org_id", cleanup.age_column]]
            else:
                bounds = [[cleanup.age_column]]
            predicate = f"({cleanup.only.removeprefix('x.')})" if cleanup.only else None
            keys = [
                list(row["keys"]) for row in await connection.fetch(INDEX_KEYS, f"baton.{cleanup.table}", predicate)
            ]
            assert any(key[: len(leading)] == leading for key in keys for leading in bounds), (
                f"{cleanup.table} has no index on {' or '.join(', '.join(leading) for leading in bounds)} to clean up by "
                f"(its indexes: {keys})"
            )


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
