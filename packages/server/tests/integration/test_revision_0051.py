"""Revision 0051 on a database that holds organization sign-in rows (ADR 0049, D381, D382).

A database at 0050 holds providers whose secret changed, was staged and applied, or was removed, so the providers'
history already carries ciphertexts; broker codes, live and expired; and identities. After the upgrade:

1. ``sign_in_refusal_counts`` counts the refusals of a whole hour by reason word and provider (the deployment
   provider is null, one value), under the tenant policy.
2. No version of a provider in history holds a ciphertext or a nonce, the live or the staged one: those history
   already held are cleared, and no ended version brings one in, so a removal wipes the secret everywhere.
3. ``baton_readonly`` reads every column of a provider test but ``arrived``, the administrator's claims.
4. ``baton_resolver`` reads only a provider's organization, id and status, and both sign-in lookups still answer.
5. A member holds at most 5 live broker codes and the deployment at most 1,000, so one member cannot use up the
   codes everyone's MCP sign-in needs.
6. Erasure gives every history version of the member's identities a random subject hash (D382).

The revision takes its locks before anything else, without waiting while it holds one, so a transaction of the
running version that writes a provider while it runs commits; and the reads of the new indexes stay index probes.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import os
import secrets
import sys
import uuid
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import (
    SERVER_PACKAGE,
    BatonDatabase,
    Organization,
    create_organization,
    migrate,
)

BEFORE = "0050"
CIPHERTEXTS = ("secret_ciphertext", "secret_nonce", "staged_secret_ciphertext", "staged_secret_nonce")
ANY_CIPHERTEXT = " OR ".join(f"{column} IS NOT NULL" for column in CIPHERTEXTS)


def nonce() -> bytes:
    return secrets.token_bytes(12)


def subject_hash(issuer: str, subject: str) -> bytes:
    return hashlib.sha256(issuer.encode() + b"\x00" + subject.encode()).digest()


async def add_member(connection: Any, org: Organization, name: str) -> uuid.UUID:
    member_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.members (org_id, id, kind, status, display_name, email) "
        "VALUES ($1, $2, 'person', 'active', $3, $4)",
        org.id,
        member_id,
        name,
        f"{name.lower()}-{secrets.token_hex(3)}@{org.slug}.test",
    )
    return member_id


async def add_provider(database: BatonDatabase, org: Organization, *, status: str = "off") -> uuid.UUID:
    provider_id = uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.identity_providers (org_id, id, kind, name, status, issuer, client_id, "
            "secret_ciphertext, secret_nonce, secret_key_id, secret_last4, secret_ends_on, secret_set_at, groups_from, "
            "turned_on_at, created_by_member_id) VALUES ($1, $2, 'oidc', 'Company sign-in', $3::text, $4, "
            "'baton-console', $5, $6, 'k1', 'wxyz', current_date + 365, now(), 'none', "
            "CASE WHEN $3::text = 'on' THEN now() END, $7)",
            org.id,
            provider_id,
            status,
            f"https://login.{org.slug}.test/oidc",
            secrets.token_bytes(40),
            nonce(),
            org.member_id,
        )
    return provider_id


async def change_secret(database: BatonDatabase, org: Organization) -> None:
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.identity_providers SET secret_ciphertext = $2, secret_nonce = $3, secret_key_id = 'k2', "
            "secret_last4 = 'abcd', secret_set_at = now(), version = version + 1 WHERE org_id = $1",
            org.id,
            secrets.token_bytes(40),
            nonce(),
        )


async def stage_secret(database: BatonDatabase, org: Organization) -> None:
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            'UPDATE baton.identity_providers SET staged = \'{"client_id": "baton-console-2"}\'::jsonb, '
            "staged_at = now(), staged_version = version, staged_secret_ciphertext = $2, staged_secret_nonce = $3, "
            "staged_secret_key_id = 'k3', version = version + 1 WHERE org_id = $1",
            org.id,
            secrets.token_bytes(40),
            nonce(),
        )


async def apply_staged(database: BatonDatabase, org: Organization) -> None:
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.identity_providers SET client_id = 'baton-console-2', "
            "secret_ciphertext = staged_secret_ciphertext, secret_nonce = staged_secret_nonce, "
            "secret_key_id = staged_secret_key_id, secret_set_at = now(), staged = NULL, staged_at = NULL, "
            "staged_version = NULL, staged_secret_ciphertext = NULL, staged_secret_nonce = NULL, "
            "staged_secret_key_id = NULL, version = version + 1 WHERE org_id = $1",
            org.id,
        )


async def remove_provider(database: BatonDatabase, org: Organization) -> None:
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.identity_providers SET status = 'removed', removed_at = now(), secret_ciphertext = NULL, "
            "secret_nonce = NULL, staged = NULL, staged_at = NULL, staged_version = NULL, "
            "staged_secret_ciphertext = NULL, staged_secret_nonce = NULL, staged_secret_key_id = NULL, "
            "version = version + 1 WHERE org_id = $1",
            org.id,
        )


async def provider_history(database: BatonDatabase, org: Organization) -> list[asyncpg.Record]:
    async with database.connect() as connection:  # the superuser reads history past the tenant policy
        return await connection.fetch(
            f"SELECT version, secret_key_id, secret_last4, {', '.join(CIPHERTEXTS)} "  # noqa: S608
            "FROM baton.identity_providers_history WHERE org_id = $1 ORDER BY version",
            org.id,
        )


BROKER_CODE = (
    "INSERT INTO baton.broker_codes (code_hash, org_id, member_id, nonce, code_challenge, redirect_uri, auth_time, "
    "created_at, expires_at) VALUES ($1, $2, $3, 'nonce-0001', repeat('c', 43), 'https://auth.test/broker/callback', "
    "now() - $4::interval, now() - $4::interval, now() - $4::interval + interval '60 seconds')"
)
LIVE, EXPIRED = dt.timedelta(0), dt.timedelta(minutes=5)


async def broker_code(connection: Any, org: Organization, member: uuid.UUID, age: dt.timedelta = LIVE) -> None:
    await connection.execute(BROKER_CODE, secrets.token_bytes(32), org.id, member, age)


type Upgraded = tuple[BatonDatabase, Organization, Organization]
"""The upgraded database, the organization whose provider's secret changed, and the one whose provider was removed."""


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> Upgraded:
    """A database at 0050 whose providers' history holds ciphertexts, with broker codes, upgraded to 0051."""
    database = database_factory("baton_revision_0051", BEFORE)

    async def seed() -> tuple[Organization, Organization, int]:
        changed = await create_organization(database)
        await add_provider(database, changed)
        await change_secret(database, changed)  # the first secret's version ends
        await stage_secret(database, changed)  # the second secret's version ends
        await apply_staged(database, changed)  # the version with the staged secret ends
        removed = await create_organization(database)
        await add_provider(database, removed)
        await remove_provider(database, removed)  # the version with the secret ends
        async with database.connect("baton_app") as connection:
            await broker_code(connection, changed, changed.member_id)
            await broker_code(connection, changed, changed.member_id, EXPIRED)
        async with database.connect() as connection:
            holding = await connection.fetchval(
                f"SELECT count(*) FROM baton.identity_providers_history WHERE {ANY_CIPHERTEXT}"  # noqa: S608
            )
        assert holding is not None
        return changed, removed, int(holding)

    changed, removed, holding = database.run(seed())
    assert holding == 4  # the seed put ciphertexts in history, as the running version does
    migrate(database, "0051")
    return database, changed, removed


# -- 2. no ciphertext in the providers' history ----------------------------------------------------------------------
async def test_0051_clears_the_ciphertexts_that_the_providers_history_already_holds(
    upgraded: Upgraded,
) -> None:
    database, changed_org, removed_org = upgraded

    changed = await provider_history(database, changed_org)
    removed = await provider_history(database, removed_org)

    assert [row["version"] for row in changed] == [1, 2, 3]
    assert [row["version"] for row in removed] == [1]
    assert {tuple(row[column] for column in CIPHERTEXTS) for row in (*changed, *removed)} == {(None,) * 4}
    # what tells an administrator which secret a version had stays: its key id and last 4 characters
    assert [(row["secret_key_id"], row["secret_last4"]) for row in changed] == [
        ("k1", "wxyz"),
        ("k2", "abcd"),
        ("k2", "abcd"),
    ]


async def test_a_provider_version_that_ends_brings_no_ciphertext_into_history(
    upgraded: Upgraded,
) -> None:
    database, _, _ = upgraded
    org = await create_organization(database)
    await add_provider(database, org)
    await change_secret(database, org)
    await stage_secret(database, org)
    await apply_staged(database, org)
    async with database.transaction("baton_app", org.id) as connection:
        live = await connection.fetchrow(
            "SELECT secret_ciphertext, secret_nonce FROM baton.identity_providers WHERE org_id = $1", org.id
        )
    await remove_provider(database, org)

    history = await provider_history(database, org)
    async with database.connect() as connection:
        state = await connection.fetchrow(
            "SELECT secret_ciphertext, staged_secret_ciphertext FROM baton.identity_providers WHERE org_id = $1",
            org.id,
        )

    assert live is not None
    assert state is not None
    assert live["secret_ciphertext"] is not None  # the current version keeps its secret until it ends
    assert [row["version"] for row in history] == [1, 2, 3, 4]
    assert {tuple(row[column] for column in CIPHERTEXTS) for row in history} == {(None,) * 4}
    assert tuple(state) == (None, None)  # removed: the secret is nowhere in the database


# -- 1. refusal counts ------------------------------------------------------------------------------------------------
COUNT = (
    "INSERT INTO baton.sign_in_refusal_counts AS c (org_id, hour, reason, provider_id, count) "
    "VALUES ($1, date_trunc('hour', now(), 'UTC') - $2::interval, $3, $4, 1) "
    "ON CONFLICT ON CONSTRAINT sign_in_refusal_counts_uq DO UPDATE SET count = c.count + 1"
)


async def test_refusals_are_counted_per_hour_reason_and_provider(upgraded: Upgraded) -> None:
    database, _, _ = upgraded
    org = await create_organization(database)
    provider = await add_provider(database, org)
    hour = dt.timedelta(hours=1)
    async with database.transaction("baton_app", org.id) as connection:
        for _ in range(3):
            await connection.execute(COUNT, org.id, dt.timedelta(0), "signature", None)  # the deployment provider
        await connection.execute(COUNT, org.id, dt.timedelta(0), "signature", provider)
        await connection.execute(COUNT, org.id, dt.timedelta(0), "not_a_member", None)
        await connection.execute(COUNT, org.id, hour, "signature", None)  # the hour before
        counted = await connection.fetch(
            "SELECT now() - hour >= interval '1 hour' AS earlier, reason, provider_id, count "
            "FROM baton.sign_in_refusal_counts WHERE org_id = $1 ORDER BY hour, reason, provider_id",
            org.id,
        )

    assert [tuple(row) for row in counted] == [
        (True, "signature", None, 1),
        (False, "not_a_member", None, 1),
        (False, "signature", provider, 1),
        (False, "signature", None, 3),
    ]


@pytest.mark.parametrize(
    ("hour", "reason", "count", "constraint"),
    [
        (
            "date_trunc('hour', now(), 'UTC') + interval '30 minutes'",
            "'signature'",
            1,
            "sign_in_refusal_counts_hour_check",
        ),
        ("date_trunc('hour', now(), 'UTC')", "'ana@example.com'", 1, "sign_in_refusal_counts_reason_check"),
        ("date_trunc('hour', now(), 'UTC')", "'Signature'", 1, "sign_in_refusal_counts_reason_check"),
        ("date_trunc('hour', now(), 'UTC')", "'signature'", 0, "sign_in_refusal_counts_count_check"),
    ],
    ids=["half past", "an email", "not a reason word", "nothing counted"],
)
async def test_a_count_names_a_whole_hour_a_reason_word_and_at_least_one_refusal(
    upgraded: Upgraded, hour: str, reason: str, count: int, constraint: str
) -> None:
    database, _, _ = upgraded
    org = await create_organization(database)
    with pytest.raises(asyncpg.CheckViolationError, match=constraint):
        async with database.transaction("baton_app", org.id) as connection:
            await connection.execute(
                "INSERT INTO baton.sign_in_refusal_counts (org_id, hour, reason, provider_id, count) "  # noqa: S608
                f"VALUES ($1, {hour}, {reason}, NULL, $2)",
                org.id,
                count,
            )


async def test_an_organization_sees_and_counts_only_its_own_refusals(upgraded: Upgraded) -> None:
    database, _, _ = upgraded
    org, other = await create_organization(database), await create_organization(database)
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(COUNT, org.id, dt.timedelta(0), "signature", None)
    async with database.transaction("baton_app", other.id) as connection:
        visible = await connection.fetchval("SELECT count(*) FROM baton.sign_in_refusal_counts")
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security"):
            await connection.execute(COUNT, org.id, dt.timedelta(0), "signature", None)
    async with database.connect("baton_app") as connection:
        unset = await connection.fetchval("SELECT count(*) FROM baton.sign_in_refusal_counts")

    assert (visible, unset) == (0, 0)


# -- 3. and 4. what the read-only and the resolver roles read ----------------------------------------------------------
async def readable(database: BatonDatabase, role: str, table: str) -> set[str]:
    async with database.connect() as connection:
        rows = await connection.fetch(
            "SELECT attname FROM pg_attribute WHERE attrelid = $2::regclass AND attnum > 0 AND NOT attisdropped "
            "AND has_column_privilege($1, $2::regclass, attnum, 'SELECT')",
            role,
            f"baton.{table}",
        )
    return {row["attname"] for row in rows}


async def columns_of(database: BatonDatabase, table: str) -> set[str]:
    async with database.connect() as connection:
        rows = await connection.fetch(
            "SELECT attname FROM pg_attribute WHERE attrelid = $1::regclass AND attnum > 0 AND NOT attisdropped",
            f"baton.{table}",
        )
    return {row["attname"] for row in rows}


async def test_the_read_only_role_reads_every_column_of_a_provider_test_but_the_admins_claims(
    upgraded: Upgraded,
) -> None:
    database, _, _ = upgraded
    org = await create_organization(database)
    provider = await add_provider(database, org)
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.identity_provider_tests (org_id, id, provider_id, of_settings, provider_version, "
            "state, arrived, would, started_by_member_id, ended_at) VALUES ($1, $2, $3, 'live', 1, 'passed', "
            '\'{"email": "ana@example.com"}\'::jsonb, \'{"join": true}\'::jsonb, $4, now())',
            org.id,
            uuid.uuid4(),
            provider,
            org.member_id,
        )
    async with database.transaction("baton_readonly", org.id, journaled=False) as connection:
        seen = await connection.fetchrow("SELECT state, would FROM baton.identity_provider_tests")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.fetchval("SELECT arrived FROM baton.identity_provider_tests")

    everything = await columns_of(database, "identity_provider_tests")
    assert await readable(database, "baton_readonly", "identity_provider_tests") == everything - {"arrived"}
    assert await readable(database, "baton_app", "identity_provider_tests") == everything  # the test page shows them
    assert seen is not None
    assert (seen["state"], json.loads(seen["would"])) == ("passed", {"join": True})


async def test_the_resolver_reads_only_a_providers_organization_id_and_status(
    upgraded: Upgraded,
) -> None:
    database, _, _ = upgraded
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_resolver")
        providers = await connection.fetchval("SELECT count(*) FROM baton.identity_providers WHERE status <> 'on'")
        assert providers is not None
        assert providers >= 2
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.fetchval("SELECT client_id FROM baton.identity_providers LIMIT 1")

    assert await readable(database, "baton_resolver", "identity_providers") == {"org_id", "id", "status"}


async def test_both_sign_in_lookups_answer_through_the_three_columns(upgraded: Upgraded) -> None:
    database, _, _ = upgraded
    org = await create_organization(database)
    provider = await add_provider(database, org, status="on")
    domain = f"d{secrets.token_hex(4)}.example"
    issuer, subject = "https://sign-in.baton.test/realms/baton", f"subject-{secrets.token_hex(4)}"
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.verified_domains (org_id, id, domain, status, challenge, verified_at) "
            "VALUES ($1, $2, $3, 'verified', repeat('c', 43), now())",
            org.id,
            uuid.uuid4(),
            domain,
        )
        await connection.execute(
            "INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, "
            "linked_via) VALUES ($1, $2, $3, NULL, $4, $5, $6, 'sign_in')",
            org.id,
            uuid.uuid4(),
            org.member_id,
            issuer,
            subject,
            subject_hash(issuer, subject),
        )
    async with database.connect("baton_app") as connection:
        route = await connection.fetch("SELECT org_id, slug, provider_id FROM baton.baton_sign_in_route($1)", domain)
        memberships = await connection.fetch(
            "SELECT org_id, member_id, provider_id FROM baton.baton_memberships_for_identity($1, $2)", issuer, subject
        )

    assert [tuple(row) for row in route] == [(org.id, org.slug, provider)]
    assert [tuple(row) for row in memberships] == [(org.id, org.member_id, provider)]


# -- 5. broker codes per member ---------------------------------------------------------------------------------------
async def test_a_member_holds_at_most_five_live_broker_codes(upgraded: Upgraded) -> None:
    database, _, _ = upgraded
    org = await create_organization(database)
    async with database.transaction("baton_app", org.id) as connection:
        other = await add_member(connection, org, "Ben")
    async with database.connect("baton_app") as connection:  # no organization: codes precede it
        try:
            for _ in range(3):
                await broker_code(connection, org, org.member_id, EXPIRED)  # expired codes do not count
            for _ in range(5):
                await broker_code(connection, org, org.member_id)
            with pytest.raises(asyncpg.ProgramLimitExceededError, match="of one member"):
                await broker_code(connection, org, org.member_id)
            await broker_code(connection, org, other)  # another member still signs in
            held = await connection.fetchval(
                "SELECT count(*) FROM baton.broker_codes WHERE org_id = $1 AND member_id = $2 AND expires_at > now()",
                org.id,
                org.member_id,
            )
        finally:
            await connection.execute("DELETE FROM baton.broker_codes WHERE org_id = $1", org.id)

    assert held == 5


async def test_the_deployment_holds_at_most_a_thousand_live_broker_codes(upgraded: Upgraded) -> None:
    database, _, _ = upgraded
    org = await create_organization(database)
    async with database.transaction("baton_app", org.id) as connection:
        members = [await add_member(connection, org, f"Member{n}") for n in range(201)]
    async with database.connect("baton_app") as connection:
        try:
            await connection.execute("DELETE FROM baton.broker_codes")  # this module's database: start from none
            await connection.execute(
                "INSERT INTO baton.broker_codes (code_hash, org_id, member_id, nonce, code_challenge, redirect_uri, "
                "auth_time, expires_at) SELECT sha256(convert_to(m.id::text || g, 'UTF8')), $1, m.id, 'nonce-0001', "
                "repeat('c', 43), 'https://auth.test/cb', now(), now() + interval '60 seconds' "
                "FROM unnest($2::uuid[]) m (id), generate_series(1, 5) g",
                org.id,
                members[:200],
            )
            with pytest.raises(asyncpg.ProgramLimitExceededError, match="too many broker codes waiting"):
                await broker_code(connection, org, members[200])  # a member with none, past the deployment's 1,000
            live = await connection.fetchval("SELECT count(*) FROM baton.broker_codes WHERE expires_at > now()")
        finally:
            await connection.execute("DELETE FROM baton.broker_codes WHERE org_id = $1", org.id)

    assert live == 1000


# -- 6. erasure -------------------------------------------------------------------------------------------------------
async def test_erasure_gives_every_history_version_of_an_identity_a_random_subject_hash(
    upgraded: Upgraded,
) -> None:
    database, _, _ = upgraded
    org = await create_organization(database)
    issuer, subject = f"https://idp-{secrets.token_hex(4)}.test/realm", "eve-subject"
    identity = uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        member = await add_member(connection, org, "Eve")
        await connection.execute(
            "INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, "
            "linked_via) VALUES ($1, $2, $3, NULL, $4, $5, $6, 'sign_in')",
            org.id,
            identity,
            member,
            issuer,
            subject,
            subject_hash(issuer, subject),
        )
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.member_identities SET pairwise_sub = 'eve-pairwise' WHERE org_id = $1 AND id = $2",
            org.id,
            identity,
        )
    async with database.transaction("baton_app", org.id) as connection:  # the erasure's unit, as the server runs it
        await connection.execute(
            "UPDATE baton.member_identities SET issuer = NULL, subject = NULL, pairwise_sub = NULL, "
            "subject_hash = sha256(uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid())), "
            "unlinked_at = now(), unlinked_reason = 'erased' WHERE org_id = $1 AND id = $2",
            org.id,
            identity,
        )
        await connection.execute(
            "UPDATE baton.members SET display_name = 'former member 7', email = NULL, status = 'erased', "
            "erased_at = now(), pseudonym_no = 7 WHERE org_id = $1 AND id = $2",
            org.id,
            member,
        )
        rewritten = await connection.fetchval("SELECT baton.baton_erase_member_history($1)", member)
    async with database.connect() as connection:
        history = await connection.fetch(
            "SELECT issuer, subject, pairwise_sub, subject_hash FROM baton.member_identities_history "
            "WHERE org_id = $1 AND id = $2",
            org.id,
            identity,
        )
        current = await connection.fetchval(
            "SELECT subject_hash FROM baton.member_identities WHERE org_id = $1 AND id = $2", org.id, identity
        )

    hashes = [bytes(row["subject_hash"]) for row in history]
    assert len(history) == 2  # the first version and the one with the pairwise subject, which the erasure ended
    assert rewritten == 1 + 2  # the member's one older version and the identity's two
    assert {(row["issuer"], row["subject"], row["pairwise_sub"]) for row in history} == {(None, None, None)}
    assert subject_hash(issuer, subject) not in hashes  # nothing recomputes the hash from an issuer and a subject
    assert current is not None
    assert len({*hashes, bytes(current)}) == 3  # drawn per row: versions do not share a value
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
    raise AssertionError("revision 0051 never waited for the running version's transaction")


async def rename_while_the_revision_runs(database: BatonDatabase) -> tuple[int | None, str, Any, Any, int]:
    """A transaction of the running version clears a provider's passed test (a write of the provider that begins no
    version), the revision starts and waits, the transaction then renames the provider, which ends a version into
    history, and commits. A revision that held the providers' history while it waited for the providers would
    deadlock with it."""
    org = await create_organization(database)
    await add_provider(database, org)
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE baton.identity_providers SET passed_test_id = NULL WHERE org_id = $1", org.id)
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0051",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        await connection.execute(
            "UPDATE baton.identity_providers SET name = 'Renamed', version = version + 1 WHERE org_id = $1", org.id
        )
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
        name = await connection.fetchval("SELECT name FROM baton.identity_providers WHERE org_id = $1", org.id)
        holding = await connection.fetchval(
            f"SELECT count(*) FROM baton.identity_providers_history WHERE org_id = $1 AND ({ANY_CIPHERTEXT})",  # noqa: S608
            org.id,
        )
    assert holding is not None
    return revision.returncode, output.decode(errors="replace")[-2000:], version, name, int(holding)


def test_a_transaction_that_writes_a_provider_while_the_revision_runs_still_commits(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0051_locks", BEFORE)

    returncode, output, version, name, holding = database.run(rename_while_the_revision_runs(database))

    assert returncode == 0, output
    assert (version, name) == ("0051", "Renamed")
    assert holding == 0  # the version the rename ended, copied before the revision, was cleared by it


# -- query plans of the new indexes ---------------------------------------------------------------------------------
PLAN_DATA = r"""
DO $data$
BEGIN
  -- 200 members with 5 live codes each (the deployment's 1,000) and 50,000 expired codes the cleanup has not reached
  INSERT INTO baton.broker_codes (code_hash, org_id, member_id, nonce, code_challenge, redirect_uri, auth_time,
                                  created_at, expires_at)
  SELECT sha256(convert_to('code' || m || ':' || g, 'UTF8')), md5('org' || (m % 50))::uuid, md5('member' || m)::uuid,
         'nonce-0001', repeat('c', 43), 'https://auth.test/cb', now(), now(), now() + interval '60 seconds'
    FROM generate_series(1, 200) m, generate_series(1, 5) g;
  INSERT INTO baton.broker_codes (code_hash, org_id, member_id, nonce, code_challenge, redirect_uri, auth_time,
                                  created_at, expires_at)
  SELECT sha256(convert_to('old' || k, 'UTF8')), md5('org' || (k % 50))::uuid, md5('member' || (k % 5000))::uuid,
         'nonce-0001', repeat('c', 43), 'https://auth.test/cb', now() - interval '1 hour', now() - interval '1 hour',
         now() - interval '59 minutes'
    FROM generate_series(1, 50000) k;
  -- 50 organizations, 30 days of hours, 3 reasons, half of them at the organization's provider
  INSERT INTO baton.sign_in_refusal_counts (org_id, hour, reason, provider_id, count)
  SELECT md5('org' || o)::uuid, date_trunc('hour', now(), 'UTC') - h * interval '1 hour', r,
         CASE WHEN h % 2 = 0 THEN md5('provider' || o)::uuid END, 61
    FROM generate_series(1, 50) o, generate_series(0, 719) h, unnest(ARRAY['signature', 'nonce', 'not_a_member']) r;
END
$data$;
"""


def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [node]
    for child in node.get("Plans", []):
        nodes.extend(walk(child))
    return nodes


@pytest.fixture(scope="module")
def planned(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    database = database_factory("baton_revision_0051_plans")

    async def load() -> None:
        async with database.connect() as connection:
            async with connection.transaction():
                await connection.execute("SET LOCAL session_replication_role = replica")
                await connection.execute(PLAN_DATA)
            await connection.execute("ANALYZE baton.broker_codes, baton.sign_in_refusal_counts")

    database.run(load())
    return database


async def generic_plan(
    database: BatonDatabase, sql: str, types: tuple[str, ...], org: str | None
) -> list[dict[str, Any]]:
    """The generic plan of ``sql`` as ``baton_app``, with the tenant policy's organization set when ``org``."""
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL plan_cache_mode = force_generic_plan")
        if org is not None:
            await connection.execute(f"SELECT set_config('baton.org_id', {org}::text, true)")
        if types:
            await connection.execute(f"PREPARE read ({', '.join(types)}) AS {sql}")
            execute = "EXECUTE read (" + ", ".join("NULL" for _ in types) + ")"
        else:
            await connection.execute(f"PREPARE read AS {sql}")
            execute = "EXECUTE read"
        document = json.loads(str(await connection.fetchval(f"EXPLAIN (FORMAT JSON) {execute}")))
    return walk(document[0]["Plan"])


@pytest.mark.parametrize(
    ("sql", "types", "org", "index"),
    [
        pytest.param(
            "SELECT count(*) FROM baton.broker_codes c WHERE c.org_id = $1::uuid AND c.member_id = $2::uuid "
            "AND c.expires_at > now()",
            ("uuid", "uuid"),
            None,
            "broker_codes_member_ix",
            id="the cap's live codes of one member",
        ),
        pytest.param(
            "SELECT count(*) FROM baton.broker_codes c WHERE c.expires_at > now()",
            (),
            None,
            "broker_codes_age_ix",
            id="the cap's live codes of the deployment",
        ),
        pytest.param(
            "DELETE FROM baton.sign_in_refusal_counts WHERE org_id = $1::uuid AND hour < $2::timestamptz "
            "RETURNING hour, reason, provider_id, count",
            ("uuid", "timestamptz"),
            "md5('org2')::uuid",
            "sign_in_refusal_counts_uq",
            id="the hourly job takes the counts of the hours before",
        ),
    ],
)
async def test_the_reads_of_the_cap_and_the_counts_probe_their_index(
    planned: BatonDatabase, sql: str, types: tuple[str, ...], org: str | None, index: str
) -> None:
    nodes = await generic_plan(planned, sql, types, org)

    shape = [(node["Node Type"], node.get("Index Name") or node.get("Relation Name")) for node in nodes]
    assert [node for node in nodes if node["Node Type"] == "Seq Scan"] == [], shape
    assert index in {node.get("Index Name") for node in nodes}, shape
