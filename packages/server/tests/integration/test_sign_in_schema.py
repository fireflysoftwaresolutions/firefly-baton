"""Organization sign-in's tables, columns and lookups (ADR 0049), on the migrated database.

Every new tenant table and its history hides every row from a transaction without ``baton.org_id``; a verified
domain belongs to one organization of the deployment; an identity is the provider, the issuer and the subject
together (the deployment provider is null, and ``NULLS NOT DISTINCT`` makes it one value); broker codes and sign-in
attempts hold only what their checks allow; the columns a sign-in or a cleanup changes without a journal entry
begin no version; the two lookups answer before the organization is known, to ``baton_app`` only; erasure
reaches the identities' history once the identities no longer name the person; and the revision runs beside the
running version's transactions without a deadlock.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import os
import secrets
import sys
import uuid
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import SERVER_PACKAGE, BatonDatabase, Organization, create_organization

TENANT_TABLES = (
    "identity_providers",
    "identity_provider_tests",
    "identity_group_mappings",
    "verified_domains",
    "member_identities",
    "identity_links",
    "break_glass_admins",
)
TRACKED_TABLES = tuple(table for table in TENANT_TABLES if table != "identity_provider_tests")


def subject_hash(issuer: str, subject: str) -> bytes:
    return hashlib.sha256(issuer.encode() + b"\x00" + subject.encode()).digest()


def issuer_of_this_test() -> str:
    return f"https://idp-{secrets.token_hex(4)}.test/realm"


async def add_member(connection: Any, org: Organization, name: str, *, status: str = "active") -> uuid.UUID:
    member_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.members (org_id, id, kind, status, display_name, email) "
        "VALUES ($1, $2, 'person', $3, $4, $5)",
        org.id,
        member_id,
        status,
        name,
        f"{name.lower()}-{secrets.token_hex(3)}@{org.slug}.test",
    )
    return member_id


async def add_provider(connection: Any, org: Organization, *, status: str = "off") -> uuid.UUID:
    provider_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.identity_providers (org_id, id, kind, name, status, issuer, client_id, secret_ciphertext, "
        "secret_nonce, secret_key_id, secret_last4, secret_ends_on, secret_set_at, groups_from, turned_on_at, "
        "created_by_member_id) VALUES ($1, $2, 'oidc', 'Company sign-in', $3::text, $4, 'baton-console', $5, $6, "
        "'k1', 'wxyz', current_date + 365, now(), 'none', CASE WHEN $3::text = 'on' THEN now() END, $7)",
        org.id,
        provider_id,
        status,
        f"https://login.{org.slug}.test/oidc",
        b"ciphertext",
        b"n" * 12,
        org.member_id,
    )
    return provider_id


async def add_identity(
    connection: Any,
    org: Organization,
    member_id: uuid.UUID,
    issuer: str,
    subject: str,
    *,
    provider_id: uuid.UUID | None = None,
) -> uuid.UUID:
    identity_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, "
        "linked_via) VALUES ($1, $2, $3, $4, $5, $6, $7, 'sign_in')",
        org.id,
        identity_id,
        member_id,
        provider_id,
        issuer,
        subject,
        subject_hash(issuer, subject),
    )
    return identity_id


async def add_domain(connection: Any, org: Organization, domain: str, *, status: str = "pending") -> uuid.UUID:
    domain_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.verified_domains (org_id, id, domain, status, challenge, verified_at, failing_since) "
        "VALUES ($1, $2, $3, $4::text, repeat('c', 43), CASE WHEN $4::text IN ('verified', 'failing') THEN now() END, "
        "CASE WHEN $4::text = 'failing' THEN now() END)",
        org.id,
        domain_id,
        domain,
        status,
    )
    return domain_id


async def add_text(connection: Any, org: Organization, body: str) -> uuid.UUID:
    text_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'reason', $3, $4, $5, $6)",
        org.id,
        text_id,
        org.member_id,
        body,
        b"s" * 16,
        hashlib.sha256(b"s" * 16 + body.encode()).digest(),
    )
    return text_id


async def seed_every_table(database: BatonDatabase, org: Organization) -> None:
    """A row in each new tenant table, then a change to each tracked one, so its first version is in history."""
    async with database.transaction("baton_app", org.id) as connection:
        other = await add_member(connection, org, "Ben")
        provider = await add_provider(connection, org)
        await connection.execute(
            "INSERT INTO baton.identity_provider_tests (org_id, id, provider_id, of_settings, provider_version, "
            "started_by_member_id) VALUES ($1, $2, $3, 'live', 1, $4)",
            org.id,
            uuid.uuid4(),
            provider,
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO baton.identity_group_mappings (org_id, id, provider_id, group_value, team_id, "
            "team_role) VALUES ($1, $2, $3, 'research', $4, 'member')",
            org.id,
            uuid.uuid4(),
            provider,
            org.team_id,
        )
        await add_domain(connection, org, f"d{secrets.token_hex(4)}.example")
        await add_identity(connection, org, org.member_id, issuer_of_this_test(), "subject-1")
        await connection.execute(
            "INSERT INTO baton.identity_links (org_id, id, member_id, provider_id, created_by_member_id, "
            "reason_text_id, expires_at) VALUES ($1, $2, $3, $4, $3, $5, now() + interval '7 days')",
            org.id,
            uuid.uuid4(),
            org.member_id,
            provider,
            await add_text(connection, org, "Move to the company sign-in"),
        )
        await connection.execute(
            "INSERT INTO baton.break_glass_admins (org_id, member_id) VALUES ($1, $2), ($1, $3)",
            org.id,
            org.member_id,
            other,
        )
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE baton.identity_providers SET name = 'Renamed' WHERE org_id = $1", org.id)
        await connection.execute(
            "UPDATE baton.identity_group_mappings SET group_name = 'Research' WHERE org_id = $1", org.id
        )
        await connection.execute(
            "UPDATE baton.verified_domains SET join_on_verified_email = true WHERE org_id = $1", org.id
        )
        await connection.execute("UPDATE baton.member_identities SET pairwise_sub = 'p-1' WHERE org_id = $1", org.id)
        await connection.execute("UPDATE baton.identity_links SET state = 'revoked' WHERE org_id = $1", org.id)
        await connection.execute(
            "DELETE FROM baton.break_glass_admins WHERE org_id = $1 AND member_id = $2", org.id, other
        )


@pytest.fixture(scope="module")
def seeded(baton: BatonDatabase) -> Organization:
    async def seed() -> Organization:
        org = await create_organization(baton)
        await seed_every_table(baton, org)
        return org

    return baton.run(seed())


async def test_the_seed_reaches_every_new_table_and_history(baton: BatonDatabase, seeded: Organization) -> None:
    async with baton.connect() as connection:  # the superuser bypasses the policy
        for table in (*TENANT_TABLES, *(f"{table}_history" for table in TRACKED_TABLES)):
            assert await connection.fetchval(f"SELECT count(*) FROM baton.{table} WHERE org_id = $1", seeded.id), table  # noqa: S608
            forced = await connection.fetchval(
                "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid = $1::regclass",
                f"baton.{table}",
            )
            assert forced, f"{table}: row-level security is not forced"


@pytest.mark.parametrize("role", ["baton_app", "baton_readonly"])
@pytest.mark.parametrize("setting", [None, ""])
async def test_no_row_is_visible_without_an_organization(
    baton: BatonDatabase, seeded: Organization, role: str, setting: str | None
) -> None:
    async with baton.connect(role) as connection, connection.transaction():
        if setting is not None:
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", setting)
        for table in (*TENANT_TABLES, *(f"{table}_history" for table in TRACKED_TABLES)):
            assert await connection.fetchval(f"SELECT count(*) FROM baton.{table}") == 0, table  # noqa: S608


async def test_a_verified_domain_belongs_to_one_organization_of_the_deployment(
    baton: BatonDatabase, organization: Organization, other_organization: Organization
) -> None:
    domain = f"d{secrets.token_hex(4)}.example"
    verify = (
        "UPDATE baton.verified_domains SET status = 'verified', verified_at = now() WHERE org_id = $1 AND domain = $2"
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        await add_domain(connection, organization, domain, status="verified")
    async with baton.transaction("baton_app", other_organization.id) as connection:
        await add_domain(connection, other_organization, domain)  # another organization may start to verify it
    with pytest.raises(asyncpg.UniqueViolationError, match="verified_domains_deployment_uq"):
        async with baton.transaction("baton_app", other_organization.id) as connection:
            await connection.execute(verify, other_organization.id, domain)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.verified_domains SET removed_at = now() WHERE org_id = $1 AND domain = $2",
            organization.id,
            domain,
        )
    async with baton.transaction("baton_app", other_organization.id) as connection:
        assert await connection.execute(verify, other_organization.id, domain) == "UPDATE 1"  # once the first let go


async def test_an_identity_links_one_member_per_provider_issuer_and_subject(
    baton: BatonDatabase, organization: Organization, other_organization: Organization
) -> None:
    issuer, subject = issuer_of_this_test(), "oid-0001"
    async with baton.transaction("baton_app", organization.id) as connection:
        ben = await add_member(connection, organization, "Ben")
        provider = await add_provider(connection, organization)
        deployment = await add_identity(connection, organization, organization.member_id, issuer, subject)
        # the same subject at another provider and at another issuer are other identities
        await add_identity(connection, organization, organization.member_id, issuer, subject, provider_id=provider)
        await add_identity(connection, organization, organization.member_id, issuer + "/other", subject)
    async with baton.transaction("baton_app", other_organization.id) as connection:
        await add_identity(connection, other_organization, other_organization.member_id, issuer, subject)
    for provider_id in (None, provider):  # null is the deployment provider, one value for the key
        with pytest.raises(asyncpg.UniqueViolationError, match="member_identities_uq"):
            async with baton.transaction("baton_app", organization.id) as connection:
                await add_identity(connection, organization, ben, issuer, subject, provider_id=provider_id)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.member_identities SET unlinked_at = now(), unlinked_reason = 'admin' "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            deployment,
        )
        await add_identity(connection, organization, ben, issuer, subject)  # unlinked, it may link again


BROKER_CODE = (
    "INSERT INTO baton.broker_codes (code_hash, org_id, member_id, nonce, code_challenge, redirect_uri, auth_time, "
    "expires_at) VALUES ($1, $2, $3, 'nonce-0001', repeat('c', 43), 'https://auth.test/broker/callback', "
    "now() + $4::interval, now() + $5::interval)"
)


async def test_a_broker_code_rests_on_a_sign_in_before_it_and_lives_a_minute(
    baton: BatonDatabase, organization: Organization, other_organization: Organization
) -> None:
    second, minute = dt.timedelta(seconds=1), dt.timedelta(seconds=60)
    async with baton.connect("baton_app") as connection:  # no organization: Keycloak redeems it before one is known
        try:
            code = secrets.token_bytes(32)
            await connection.execute(BROKER_CODE, code, organization.id, organization.member_id, -second, minute)
            with pytest.raises(asyncpg.CheckViolationError, match="broker_codes_auth_time_ck"):
                await connection.execute(
                    BROKER_CODE,
                    secrets.token_bytes(32),
                    organization.id,
                    organization.member_id,
                    dt.timedelta(milliseconds=1),
                    minute,
                )
            with pytest.raises(asyncpg.CheckViolationError, match="broker_codes_expiry_ck"):
                await connection.execute(
                    BROKER_CODE,
                    secrets.token_bytes(32),
                    organization.id,
                    organization.member_id,
                    -second,
                    minute + second,
                )
            with pytest.raises(asyncpg.ForeignKeyViolationError):  # a member of another organization
                await connection.execute(
                    BROKER_CODE, secrets.token_bytes(32), organization.id, other_organization.member_id, -second, minute
                )
            assert (
                await connection.fetchval("DELETE FROM baton.broker_codes WHERE code_hash = $1 RETURNING org_id", code)
                == organization.id
            )
        finally:
            await connection.execute("DELETE FROM baton.broker_codes WHERE org_id = $1", organization.id)


async def test_no_broker_code_past_a_thousand_live_ones(baton: BatonDatabase, organization: Organization) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:  # 5 codes each, a member's most
        members = [await add_member(connection, organization, f"Member{n}") for n in range(201)]
    async with baton.connect("baton_app") as connection:
        try:
            await connection.execute(
                "INSERT INTO baton.broker_codes (code_hash, org_id, member_id, nonce, code_challenge, redirect_uri, "
                "auth_time, expires_at) SELECT sha256(convert_to(m.id::text || g, 'UTF8')), $1, m.id, 'nonce-0001', "
                "repeat('c', 43), 'https://auth.test/cb', now(), now() + interval '60 seconds' "
                "FROM unnest($2::uuid[]) m (id), generate_series(1, 5) g",
                organization.id,
                members[:200],
            )
            with pytest.raises(asyncpg.ProgramLimitExceededError, match="too many broker codes waiting"):
                await connection.execute(
                    BROKER_CODE,
                    secrets.token_bytes(32),
                    organization.id,
                    members[200],
                    dt.timedelta(0),
                    dt.timedelta(seconds=60),
                )
        finally:
            await connection.execute("DELETE FROM baton.broker_codes WHERE org_id = $1", organization.id)


ATTEMPT = (
    "INSERT INTO baton.console_login_attempts (state_hash, nonce, code_verifier, purpose, org_id, member_id, "
    "target_id, login_hint, broker_request) VALUES ($1, repeat('n', 22), repeat('v', 43), $2, $3, $4, $5, $6, $7)"
)


async def test_a_sign_in_attempt_carries_what_its_purpose_needs(
    baton: BatonDatabase, organization: Organization, other_organization: Organization
) -> None:
    org, member, target = organization.id, organization.member_id, uuid.uuid4()
    hint = "a" * 241 + "@example.test"  # 254 characters, the longest address
    accepted = [
        ("sign_in", None, None, None, hint, None),
        ("link", org, member, target, None, None),
        ("broker", None, None, None, None, '{"state": "s", "nonce": "n", "code_challenge": "c"}'),
    ]
    refused = [
        (("sign_in", None, None, None, hint + "x", None), "console_login_attempts_login_hint_check"),
        (("test", None, None, target, None, None), "console_login_attempts_purpose_ck"),  # no admin or organization
        (("broker", None, None, None, None, None), "console_login_attempts_purpose_ck"),
        (("sign_in", None, None, None, None, '{"state": "s"}'), "console_login_attempts_purpose_ck"),
        (("broker", None, None, None, None, '["state"]'), "console_login_attempts_broker_request_check"),
    ]
    hashes: list[bytes] = []
    async with baton.connect("baton_app") as connection:
        try:
            for values in accepted:
                hashes.append(secrets.token_bytes(32))
                await connection.execute(ATTEMPT, hashes[-1], *values)
            for values, constraint in refused:
                with pytest.raises(asyncpg.CheckViolationError, match=constraint):
                    await connection.execute(ATTEMPT, secrets.token_bytes(32), *values)
            with pytest.raises(asyncpg.ForeignKeyViolationError, match="console_login_attempts_member_fk"):
                await connection.execute(
                    ATTEMPT, secrets.token_bytes(32), "link", org, other_organization.member_id, target, None, None
                )
        finally:
            await connection.execute("DELETE FROM baton.console_login_attempts WHERE state_hash = ANY($1)", hashes)


async def test_a_break_glass_or_link_only_session_lasts_at_most_an_hour(
    baton: BatonDatabase, organization: Organization
) -> None:
    session = (
        "INSERT INTO baton.console_sessions (org_id, id, session_hash, csrf_hash, member_id, baton_session_id, "
        "expires_at, idle_expires_at, auth_time, purpose) VALUES ($1, $2, $3, $4, $5, $6, now() + $7::interval, "
        "now() + $7::interval, now(), $8)"
    )
    web_session = uuid.uuid4()  # the execution session a console session carries
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id) "
            "VALUES ($1, $2, $3, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', $4)",
            organization.id,
            web_session,
            organization.agent_id,
            organization.member_id,
        )

    async def open_session(purpose: str, lasts: dt.timedelta) -> None:
        async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
            await connection.execute(
                session,
                organization.id,
                uuid.uuid4(),
                secrets.token_bytes(32),
                secrets.token_bytes(32),
                organization.member_id,
                web_session,
                lasts,
                purpose,
            )

    hour = dt.timedelta(hours=1)
    await open_session("break_glass", hour)
    await open_session("full", 12 * hour)
    for purpose in ("break_glass", "link_only"):
        with pytest.raises(asyncpg.CheckViolationError, match="console_sessions_short_ck"):
            await open_session(purpose, hour + dt.timedelta(seconds=1))


async def test_a_staged_secret_keeps_its_ciphertext_nonce_and_key_together(
    baton: BatonDatabase, organization: Organization
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        provider = await add_provider(connection, organization)
    stage = (
        "UPDATE baton.identity_providers SET staged_secret_ciphertext = $3, staged_secret_nonce = $4, "
        "staged_secret_key_id = $5 WHERE org_id = $1 AND id = $2"
    )
    for nonce, key in ((b"n" * 12, None), (None, "k2")):
        with pytest.raises(asyncpg.CheckViolationError, match="identity_providers_check"):
            async with baton.transaction("baton_app", organization.id) as connection:
                await connection.execute(stage, organization.id, provider, b"staged", nonce, key)
    async with baton.transaction("baton_app", organization.id) as connection:
        assert await connection.execute(stage, organization.id, provider, b"staged", b"n" * 12, "k2") == "UPDATE 1"


async def test_requiring_the_provider_records_since_when_and_only_while_required(
    baton: BatonDatabase, organization: Organization
) -> None:
    """The suspension window counts from the later of the last accepted sign-in and the start of the requirement
    (ADR 0051, D328), so the start is kept exactly while the organization requires its provider."""
    policy = (
        "UPDATE baton.organizations SET sign_in_required = $2, "
        "sign_in_required_since = CASE WHEN $3::boolean THEN now() END WHERE id = $1"
    )
    for required, since in ((True, False), (False, True)):
        with pytest.raises(asyncpg.CheckViolationError, match="organizations_required_since_ck"):
            async with baton.transaction("baton_app", organization.id) as connection:
                await connection.execute(policy, organization.id, required, since)
    for required in (True, False):
        async with baton.transaction("baton_app", organization.id) as connection:
            assert await connection.execute(policy, organization.id, required, required) == "UPDATE 1"


async def versions(database: BatonDatabase, table: str, org: Organization, row_id: uuid.UUID) -> tuple[Any, Any]:
    """The version a row is at, and how many of its versions ended."""
    async with database.connect() as connection:
        current = await connection.fetchval(
            f"SELECT sys_from_txn FROM baton.{table} WHERE org_id = $1 AND id = $2",  # noqa: S608
            org.id,
            row_id,
        )
        ended = await connection.fetchval(
            f"SELECT count(*) FROM baton.{table}_history WHERE org_id = $1 AND id = $2",  # noqa: S608
            org.id,
            row_id,
        )
    return current, ended


async def test_a_sign_in_time_and_a_domain_check_begin_no_version(
    baton: BatonDatabase, organization: Organization
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        identity = await add_identity(connection, organization, organization.member_id, issuer_of_this_test(), "s-1")
        domain = await add_domain(connection, organization, f"d{secrets.token_hex(4)}.example")
    before = (
        await versions(baton, "member_identities", organization, identity),
        await versions(baton, "verified_domains", organization, domain),
    )
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:  # no journal entry
        await connection.execute(
            "UPDATE baton.member_identities SET last_sign_in_at = now() WHERE org_id = $1 AND id = $2",
            organization.id,
            identity,
        )
        await connection.execute(
            "UPDATE baton.verified_domains SET last_checked_at = now() WHERE org_id = $1 AND id = $2",
            organization.id,
            domain,
        )
    after = (
        await versions(baton, "member_identities", organization, identity),
        await versions(baton, "verified_domains", organization, domain),
    )
    assert after == before
    assert before[0][1] == 0
    with pytest.raises(asyncpg.PostgresError) as refused:  # a tracked column still needs its journal position
        async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
            await connection.execute(
                "UPDATE baton.member_identities SET pairwise_sub = 'p-2' WHERE org_id = $1 AND id = $2",
                organization.id,
                identity,
            )
    assert getattr(refused.value, "sqlstate", None) == "BT004"


async def test_the_cleanup_of_a_passed_test_leaves_the_providers_version(
    baton: BatonDatabase, organization: Organization
) -> None:
    test_id = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        provider = await add_provider(connection, organization)
        await connection.execute(
            "INSERT INTO baton.identity_provider_tests (org_id, id, provider_id, of_settings, provider_version, state, "
            "started_by_member_id, ended_at) VALUES ($1, $2, $3, 'live', 1, 'passed', $4, now())",
            organization.id,
            test_id,
            provider,
            organization.member_id,
        )
        await connection.execute(
            "UPDATE baton.identity_providers SET passed_test_id = $3, turn_on_until = now() + interval '24 hours' "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            provider,
            test_id,
        )
    before = await versions(baton, "identity_providers", organization, provider)
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:  # the 24-hour cleanup
        await connection.execute(
            "DELETE FROM baton.identity_provider_tests WHERE org_id = $1 AND id = $2", organization.id, test_id
        )
    async with baton.connect() as connection:
        passed = await connection.fetchval(
            "SELECT passed_test_id FROM baton.identity_providers WHERE org_id = $1 AND id = $2",
            organization.id,
            provider,
        )
    assert passed is None
    assert await versions(baton, "identity_providers", organization, provider) == before


async def test_a_deleted_group_mapping_leaves_its_memberships_to_the_next_sign_in(
    baton: BatonDatabase, organization: Organization
) -> None:
    mapping = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        provider = await add_provider(connection, organization)
        ben = await add_member(connection, organization, "Ben")
        await connection.execute(
            "INSERT INTO baton.identity_group_mappings (org_id, id, provider_id, group_value, team_id, "
            "team_role) VALUES ($1, $2, $3, 'core', $4, 'member')",
            organization.id,
            mapping,
            provider,
            organization.team_id,
        )
        await connection.execute(
            "INSERT INTO baton.team_members (org_id, team_id, member_id, role, source, mapping_id) "
            "VALUES ($1, $2, $3, 'member', 'mapping', $4)",
            organization.id,
            organization.team_id,
            ben,
            mapping,
        )
    with pytest.raises(asyncpg.CheckViolationError, match="team_members_source_ck"):
        async with baton.transaction("baton_app", organization.id) as connection:
            await connection.execute(
                "UPDATE baton.team_members SET source = 'manual' WHERE org_id = $1 AND member_id = $2",
                organization.id,
                ben,
            )
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "DELETE FROM baton.identity_group_mappings WHERE org_id = $1 AND id = $2", organization.id, mapping
        )
    async with baton.connect() as connection:
        row = await connection.fetchrow(
            "SELECT source, mapping_id FROM baton.team_members WHERE org_id = $1 AND member_id = $2",
            organization.id,
            ben,
        )
    assert row is not None
    assert (row["source"], row["mapping_id"]) == ("mapping", None)


@pytest.fixture
def lookups(baton: BatonDatabase) -> Callable[..., Any]:
    """Call a lookup as baton_app with no organization set, as /auth/login and the chooser do."""

    async def call(sql: str, *arguments: Any) -> list[tuple[Any, ...]]:
        async with baton.connect("baton_app") as connection:
            return [tuple(row) for row in await connection.fetch(sql, *arguments)]

    return call


async def test_a_verified_domain_routes_to_its_organizations_provider_while_it_is_on(
    baton: BatonDatabase, lookups: Callable[..., Any], make_organization: Callable[..., Any]
) -> None:
    on, off = await make_organization(baton), await make_organization(baton)
    tag = secrets.token_hex(4)
    async with baton.transaction("baton_app", on.id) as connection:
        provider = await add_provider(connection, on, status="on")
        await add_domain(connection, on, f"verified-{tag}.example", status="verified")
        await add_domain(connection, on, f"failing-{tag}.example", status="failing")
        await add_domain(connection, on, f"pending-{tag}.example")
        removed = await add_domain(connection, on, f"removed-{tag}.example", status="verified")
        await connection.execute(
            "UPDATE baton.verified_domains SET removed_at = now() WHERE org_id = $1 AND id = $2", on.id, removed
        )
    async with baton.transaction("baton_app", off.id) as connection:
        await add_provider(connection, off)
        await add_domain(connection, off, f"off-{tag}.example", status="verified")
    route = "SELECT org_id, slug, provider_id FROM baton.baton_sign_in_route($1)"
    assert await lookups(route, f"verified-{tag}.example") == [(on.id, on.slug, provider)]
    assert await lookups(route, f"failing-{tag}.example") == [(on.id, on.slug, provider)]  # still the organization's
    for domain in (f"pending-{tag}.example", f"removed-{tag}.example", f"off-{tag}.example", f"VERIFIED-{tag}.example"):
        assert await lookups(route, domain) == [], domain


async def test_an_identity_lists_its_active_memberships_with_each_providers_state(
    baton: BatonDatabase, lookups: Callable[..., Any], make_organization: Callable[..., Any]
) -> None:
    first, second, third = [await make_organization(baton) for _ in range(3)]
    issuer, subject = issuer_of_this_test(), "deployment-subject"
    async with baton.transaction("baton_app", first.id) as connection:
        await connection.execute("UPDATE baton.organizations SET name = 'Beta' WHERE id = $1", first.id)
        await add_provider(connection, first)  # off: the deployment provider signs its people in
        await add_identity(connection, first, first.member_id, issuer, subject)
    async with baton.transaction("baton_app", second.id) as connection:
        await connection.execute("UPDATE baton.organizations SET name = 'Alpha' WHERE id = $1", second.id)
        provider = await add_provider(connection, second, status="on")
        await add_identity(connection, second, second.member_id, issuer, subject)
    async with baton.transaction("baton_app", third.id) as connection:
        gone = await add_member(connection, third, "Gone", status="deactivated")
        await add_identity(connection, third, gone, issuer, subject)  # not an active member
        unlinked = await add_identity(connection, third, third.member_id, issuer + "/old", subject)
        await connection.execute(
            "UPDATE baton.member_identities SET unlinked_at = now(), unlinked_reason = 'admin' WHERE org_id = $1 "
            "AND id = $2",
            third.id,
            unlinked,
        )
        own = await add_provider(connection, third, status="on")
        # an identity at the organization's own provider never reaches the chooser
        await add_identity(connection, third, third.member_id, issuer, "own-subject", provider_id=own)
    memberships = "SELECT org_id, member_id, slug, name, provider_id FROM baton.baton_memberships_for_identity($1, $2)"
    assert await lookups(memberships, issuer, subject) == [
        (second.id, second.member_id, second.slug, "Alpha", provider),
        (first.id, first.member_id, first.slug, "Beta", None),
    ]
    assert await lookups(memberships, issuer + "/old", subject) == []
    assert await lookups(memberships, issuer, "own-subject") == []


@pytest.mark.parametrize(
    "call",
    [
        "SELECT * FROM baton.baton_sign_in_route('acme.example')",
        "SELECT * FROM baton.baton_memberships_for_identity('i', 's')",
    ],
)
async def test_the_read_only_role_cannot_call_the_sign_in_lookups(baton: BatonDatabase, call: str) -> None:
    async with baton.connect("baton_readonly") as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.fetch(call)


async def erase(connection: Any, org: Organization, member: uuid.UUID) -> int:
    await connection.execute(
        "UPDATE baton.members SET display_name = 'former member 7', email = NULL, status = 'erased', "
        "erased_at = now(), pseudonym_no = 7 WHERE org_id = $1 AND id = $2",
        org.id,
        member,
    )
    return await connection.fetchval("SELECT baton.baton_erase_member_history($1)", member)


async def test_erasure_waits_for_the_identities_then_clears_them_from_history(
    baton: BatonDatabase, organization: Organization
) -> None:
    issuer = issuer_of_this_test()
    async with baton.transaction("baton_app", organization.id) as connection:
        member = await add_member(connection, organization, "Eve")
        identity = await add_identity(connection, organization, member, issuer, "eve-subject")
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.member_identities SET pairwise_sub = 'eve-pairwise' WHERE org_id = $1 AND id = $2",
            organization.id,
            identity,
        )
    with pytest.raises(asyncpg.ObjectNotInPrerequisiteStateError, match="identities"):
        async with baton.transaction("baton_app", organization.id) as connection:
            await erase(connection, organization, member)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.member_identities SET issuer = NULL, subject = NULL, pairwise_sub = NULL, "
            "unlinked_at = now(), unlinked_reason = 'erased' WHERE org_id = $1 AND id = $2",
            organization.id,
            identity,
        )
        rewritten = await erase(connection, organization, member)
    async with baton.connect() as connection:
        history = await connection.fetch(
            "SELECT issuer, subject, pairwise_sub, subject_hash FROM baton.member_identities_history "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            identity,
        )
    assert len(history) == 2  # the first version and the one with the pairwise subject
    assert rewritten == 3  # the member's one older version and the identity's two
    assert {(row["issuer"], row["subject"], row["pairwise_sub"]) for row in history} == {(None, None, None)}
    hashes = [bytes(row["subject_hash"]) for row in history]
    assert subject_hash(issuer, "eve-subject") not in hashes  # D382: random once erased, never recomputed
    assert len(set(hashes)) == 2  # drawn per version
    assert {len(value) for value in hashes} == {32}


# -- the revision beside the running version ----------------------------------------------------------------------
async def revision_waits(database: BatonDatabase, deadline: float) -> None:
    """Until the revision's transaction is waiting, for a lock or between its attempts at the locks."""
    loop = asyncio.get_running_loop()
    async with database.connect() as observer:
        while loop.time() < deadline:
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_owner' "
                "AND state = 'active' AND wait_event_type IN ('Lock', 'Timeout')"
            ):
                return
    raise AssertionError("revision 0046 never waited for the running version's transaction")


async def write_while_the_revision_runs(database: BatonDatabase) -> tuple[int | None, str, Any, int]:
    """A transaction of the running version reads its organization; the revision starts and waits; the transaction
    then writes a member and commits; the revision ends."""
    org = await create_organization(database)
    member = uuid.uuid4()
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.fetchval("SELECT name FROM baton.organizations WHERE id = $1", org.id)
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0046",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, display_name) "
            "VALUES ($1, $2, 'person', 'active', 'Ben')",
            org.id,
            member,
        )
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
        written = await connection.fetchval(
            "SELECT count(*) FROM baton.members WHERE org_id = $1 AND id = $2", org.id, member
        )
    return revision.returncode, output.decode(errors="replace")[-2000:], version, int(written or 0)


def test_a_transaction_that_read_its_organization_while_the_revision_runs_still_writes_and_commits(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_sign_in_locks", "0045")

    returncode, output, version, written = database.run(write_while_the_revision_runs(database))

    assert returncode == 0, output
    assert (version, written) == ("0046", 1)


async def read_after_writing_while_the_revision_runs(database: BatonDatabase) -> tuple[int | None, str, Any, Any]:
    """The other order: a transaction of the running version changes a member first (no foreign key check, so it
    touches no organization), the revision starts and waits, and the transaction then reads its organization and
    commits. A revision that held ``organizations`` while it waited for ``members`` would deadlock with it."""
    org = await create_organization(database)
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET display_name = display_name WHERE org_id = $1 AND id = $2", org.id, org.member_id
        )
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0046",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        name = await connection.fetchval("SELECT name FROM baton.organizations WHERE id = $1", org.id)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
    return revision.returncode, output.decode(errors="replace")[-2000:], version, name


def test_a_transaction_that_changed_a_member_before_reading_its_organization_still_commits_beside_the_revision(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_sign_in_lock_order", "0045")

    returncode, output, version, name = database.run(read_after_writing_while_the_revision_runs(database))

    assert returncode == 0, output
    assert (version, name) == ("0046", "Test organization")
