"""Revision 0089 on a database at 0088 whose members still carry the deployment provider's issuer and subject in
``members.oidc_issuer`` and ``oidc_subject``: the two columns go, with their indexes, and so does
``baton_sign_in_memberships``, the lookup that read them; ``member_identities`` holds every link.

- A member the previous version added with a subject and no identity gets one before the columns go, so he is still
  offered his organizations at sign-in; a member with an identity keeps hers, and one an admin unlinked is not linked
  again.
- The columns, their two indexes and the lookup are gone, from ``members_history`` too; every other column of every
  member and of every past version stays as it was, an erased member still has no email, and the row-level security,
  policies and grants of both tables are unchanged.
- An erasure after the revision still gives the member's past versions her pseudonym.
- A member with a subject no identity can hold (no issuer) fails the revision, which names her and drops nothing.
- While a transaction of the running version writes a member, the revision waits without a queued lock request, so
  members are read meanwhile, and it rewrites no table.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import os
import subprocess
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
)

BEFORE = "0088"
ISSUER = "https://id.example.org/realms/baton"
FIELD_TEAM = 2000
"""Researchers 0047 linked already: the members a deployment has when the columns go."""

PERSON = (
    "INSERT INTO baton.members (org_id, id, kind, status, display_name, email, oidc_issuer, oidc_subject) "
    "VALUES ($1, $2, 'person', 'active', $3, $4, $5, $6)"
)
LINK = (
    "INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, "
    "linked_via) VALUES ($1, gen_random_uuid(), $2, NULL, $3, $4, "
    "sha256(convert_to($3, 'UTF8') || '\\x00'::bytea || convert_to($4, 'UTF8')), 'backfill')"
)
FIELD_TEAM_MEMBERS = r"""
INSERT INTO baton.members (org_id, id, kind, status, display_name, email, oidc_issuer, oidc_subject)
SELECT current_setting('baton.org_id')::uuid, gen_random_uuid(), 'person', 'active', 'Field researcher ' || g,
       'researcher' || g || '@acme.test', $1, 'sub-field-' || g
  FROM generate_series(1, $2::integer) g
"""
FIELD_TEAM_LINKS = r"""
INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, linked_via)
SELECT m.org_id, gen_random_uuid(), m.id, NULL, m.oidc_issuer, m.oidc_subject,
       sha256(convert_to(m.oidc_issuer, 'UTF8') || '\x00'::bytea || convert_to(m.oidc_subject, 'UTF8')), 'backfill'
  FROM baton.members m
 WHERE m.org_id = current_setting('baton.org_id')::uuid AND m.oidc_subject LIKE 'sub-field-%'
"""
MEMBER_ROWS = (
    "SELECT to_jsonb(m) - 'oidc_issuer' - 'oidc_subject' AS row FROM baton.members m WHERE m.org_id = ANY($1::uuid[]) "
    "ORDER BY m.org_id, m.id"
)
VERSION_ROWS = (
    "SELECT to_jsonb(h) - 'oidc_issuer' - 'oidc_subject' AS row FROM baton.members_history h "
    "WHERE h.org_id = ANY($1::uuid[]) ORDER BY h.org_id, h.id, h.sys_to_at, h.sys_from_txn"
)
SECURITY = r"""
SELECT jsonb_build_object(
  'tables', (SELECT jsonb_agg(jsonb_build_array(c.relname, c.relrowsecurity, c.relforcerowsecurity) ORDER BY c.relname)
               FROM pg_class c WHERE c.oid IN ('baton.members'::regclass, 'baton.members_history'::regclass)),
  'policies', (SELECT jsonb_agg(jsonb_build_array(p.tablename, p.policyname, p.roles, p.cmd, p.qual, p.with_check)
                                ORDER BY p.tablename, p.policyname)
                 FROM pg_policies p WHERE p.schemaname = 'baton' AND p.tablename IN ('members', 'members_history')),
  'grants', (SELECT jsonb_agg(jsonb_build_array(g.table_name, g.grantee, g.privilege_type)
                              ORDER BY g.table_name, g.grantee, g.privilege_type)
               FROM information_schema.role_table_grants g
              WHERE g.table_schema = 'baton' AND g.table_name IN ('members', 'members_history')))
"""
CONSTRAINTS = (
    "SELECT conname, pg_get_constraintdef(oid) AS definition, convalidated FROM pg_constraint "
    "WHERE conrelid = 'baton.members'::regclass ORDER BY conname"
)
SIGN_IN_COLUMNS = (
    "SELECT a.attrelid::regclass::text AS relation, a.attname FROM pg_attribute a "
    "WHERE a.attname IN ('oidc_issuer', 'oidc_subject') AND NOT a.attisdropped AND a.attrelid IN "
    "(SELECT 'baton.members'::regclass UNION ALL SELECT 'baton.members_history'::regclass "
    "UNION ALL SELECT inhrelid FROM pg_inherits WHERE inhparent = 'baton.members_history'::regclass) "
    "ORDER BY 1, 2"
)
IDENTITIES = (
    "SELECT member_id, provider_id, issuer, subject, subject_hash, linked_via, linked_at, unlinked_at, sys_from_txn "
    "FROM baton.member_identities WHERE org_id = $1 AND member_id = ANY($2::uuid[]) ORDER BY member_id, linked_at"
)
MEMBERSHIPS = "SELECT org_id, member_id FROM baton.baton_memberships_for_identity($1, $2)"


@dataclasses.dataclass(frozen=True)
class People:
    ana: uuid.UUID  # the organization's admin, linked
    ben: uuid.UUID  # added by the running version while the release rolled out: a subject, no identity
    cleo: uuid.UUID  # linked, then unlinked by an admin
    dan: uuid.UUID  # invited by email: no subject
    eve: uuid.UUID  # linked, with past versions that named her
    fay: uuid.UUID  # Ben's own membership of the other organization: a subject, no identity


@dataclasses.dataclass(frozen=True)
class Snapshot:
    members: list[Any]
    versions: list[Any]
    security: Any
    constraints: list[tuple[str, str, bool]]


@dataclasses.dataclass(frozen=True)
class Upgraded:
    database: BatonDatabase
    org: Organization
    other: Organization
    people: People
    migrated: subprocess.CompletedProcess[str]
    before: Snapshot
    after: Snapshot
    columns: list[tuple[str, str]]
    indexes: list[str]
    lookup: str | None
    identities: dict[uuid.UUID, list[dict[str, Any]]]
    memberships: set[tuple[uuid.UUID, uuid.UUID]]
    members: dict[uuid.UUID, dict[str, Any]]
    field_team: tuple[int, int]


async def person(
    connection: asyncpg.Connection, org: Organization, name: str, email: str | None, subject: str | None
) -> uuid.UUID:
    member = uuid.uuid4()
    await connection.execute(PERSON, org.id, member, name, email, ISSUER if subject else None, subject)
    return member


async def seed(database: BatonDatabase) -> tuple[Organization, Organization, People]:
    org, other = await create_organization(database), await create_organization(database)
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(FIELD_TEAM_MEMBERS, ISSUER, FIELD_TEAM, timeout=120)
        await connection.execute(FIELD_TEAM_LINKS, timeout=120)
        await connection.execute(
            "UPDATE baton.members SET oidc_issuer = $3, oidc_subject = 'sub-ana' WHERE org_id = $1 AND id = $2",
            org.id,
            org.member_id,
            ISSUER,
        )
        await connection.execute(LINK, org.id, org.member_id, ISSUER, "sub-ana")
        ben = await person(connection, org, "Ben Okafor", "ben@acme.test", "sub-ben")
        cleo = await person(connection, org, "Cleo Martin", "cleo@acme.test", "sub-cleo")
        await connection.execute(LINK, org.id, cleo, ISSUER, "sub-cleo")
        dan = await person(connection, org, "Dan Weiss", "dan@acme.test", None)
        eve = await person(connection, org, "Eve Adeyemi", "eve@acme.test", "sub-eve")
        await connection.execute(LINK, org.id, eve, ISSUER, "sub-eve")
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.member_identities SET unlinked_at = now(), unlinked_reason = 'admin' "
            "WHERE org_id = $1 AND member_id = $2",
            org.id,
            cleo,
        )
    for name in ("Eve A.", "Eve Adeyemi-Lund"):  # two past versions that named her
        async with database.transaction("baton_app", org.id) as connection:
            await connection.execute(
                "UPDATE baton.members SET display_name = $3, version = version + 1 WHERE org_id = $1 AND id = $2",
                org.id,
                eve,
                name,
            )
    async with database.transaction("baton_app", other.id) as connection:
        fay = await person(connection, other, "Ben Okafor", "ben@harbor.test", "sub-ben")
    return org, other, People(org.member_id, ben, cleo, dan, eve, fay)


async def snapshot(database: BatonDatabase, orgs: list[uuid.UUID]) -> Snapshot:
    async with database.connect() as connection:
        members = [json.loads(row["row"]) for row in await connection.fetch(MEMBER_ROWS, orgs)]
        versions = [json.loads(row["row"]) for row in await connection.fetch(VERSION_ROWS, orgs)]
        security = await connection.fetchval(SECURITY)
        constraints = [tuple(row) for row in await connection.fetch(CONSTRAINTS)]
    assert isinstance(security, str)
    return Snapshot(members, versions, json.loads(security), constraints)


async def after_the_revision(
    database: BatonDatabase, org: Organization, other: Organization, people: People
) -> dict[str, Any]:
    named = [people.ana, people.ben, people.cleo, people.dan, people.eve]
    async with database.connect() as connection:
        columns = [tuple(row) for row in await connection.fetch(SIGN_IN_COLUMNS)]
        indexes = [
            row["indexname"]
            for row in await connection.fetch(
                "SELECT indexname FROM pg_indexes WHERE schemaname = 'baton' AND indexname LIKE 'members_oidc%'"
            )
        ]
        lookup = await connection.fetchval("SELECT to_regprocedure('baton.baton_sign_in_memberships(text, text)')")
        identities: dict[uuid.UUID, list[dict[str, Any]]] = {member: [] for member in [*named, people.fay]}
        for org_id, members in ((org.id, named), (other.id, [people.fay])):
            for row in await connection.fetch(IDENTITIES, org_id, members):
                identities[row["member_id"]].append(dict(row))
        field_team = await connection.fetchrow(
            "SELECT count(*) AS links, count(DISTINCT i.member_id) AS people FROM baton.member_identities i "
            "JOIN baton.members m ON m.org_id = i.org_id AND m.id = i.member_id "
            "WHERE i.org_id = $1 AND m.display_name LIKE 'Field researcher %' AND i.unlinked_at IS NULL",
            org.id,
        )
        members = {
            row["id"]: dict(row)
            for row in await connection.fetch(
                "SELECT id, created_at, sys_from_txn FROM baton.members WHERE org_id = ANY($1::uuid[])",
                [org.id, other.id],
            )
        }
    async with database.connect("baton_app") as connection:
        memberships = {tuple(row) for row in await connection.fetch(MEMBERSHIPS, ISSUER, "sub-ben")}
    assert field_team is not None
    return {
        "columns": columns,
        "indexes": indexes,
        "lookup": lookup,
        "identities": identities,
        "memberships": memberships,
        "members": members,
        "field_team": tuple(field_team),
    }


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> Upgraded:
    """The database after ``alembic upgrade 0089``, whatever it answered, and what its members were at 0088: a
    revision that refuses these members fails the tests, not their setup."""
    database = database_factory("baton_revision_0089", BEFORE)
    org, other, people = database.run(seed(database))
    orgs = [org.id, other.id]
    before = database.run(snapshot(database, orgs))
    migrated = upgrade(database, "0089")
    after = database.run(snapshot(database, orgs))
    found = database.run(after_the_revision(database, org, other, people))
    return Upgraded(
        database,
        org,
        other,
        people,
        migrated,
        before,
        after,
        found["columns"],
        found["indexes"],
        found["lookup"],
        found["identities"],
        found["memberships"],
        found["members"],
        found["field_team"],
    )


def deployment_hash(subject: str) -> bytes:
    return hashlib.sha256(ISSUER.encode() + b"\x00" + subject.encode()).digest()


def test_the_revision_links_every_member_with_a_subject_and_completes(upgraded: Upgraded) -> None:
    """Every member here has a subject an identity can hold, so none stops the revision; each of the researchers
    0047 linked keeps exactly her one identity."""
    assert upgraded.migrated.returncode == 0, upgraded.migrated.stdout + upgraded.migrated.stderr
    assert upgraded.field_team == (FIELD_TEAM, FIELD_TEAM)


def test_a_member_added_with_a_subject_and_no_identity_is_linked_and_still_offered_both_organizations(
    upgraded: Upgraded,
) -> None:
    """Ben joined while the release rolled out, so the previous version wrote his subject and no identity; in the
    other organization he is Fay's row, the same. Each gets the deployment provider identity 0047 would have given,
    keeping the member's version, and the chooser offers him both organizations."""
    people, members = upgraded.people, upgraded.members
    for member, subject in ((people.ben, "sub-ben"), (people.fay, "sub-ben")):
        [linked] = upgraded.identities[member]
        assert (
            linked["provider_id"],
            linked["issuer"],
            linked["subject"],
            bytes(linked["subject_hash"]),
            linked["linked_via"],
            linked["unlinked_at"],
        ) == (None, ISSUER, subject, deployment_hash(subject), "backfill", None)
        assert (linked["linked_at"], linked["sys_from_txn"]) == (
            members[member]["created_at"],
            members[member]["sys_from_txn"],
        )
    assert upgraded.memberships == {(upgraded.org.id, people.ben), (upgraded.other.id, people.fay)}


def test_a_linked_member_keeps_her_one_identity_and_one_an_admin_unlinked_is_not_linked_again(
    upgraded: Upgraded,
) -> None:
    people, identities = upgraded.people, upgraded.identities
    assert [row["subject"] for row in identities[people.ana]] == ["sub-ana"]
    assert [row["subject"] for row in identities[people.eve]] == ["sub-eve"]
    assert [(row["subject"], row["unlinked_at"] is not None) for row in identities[people.cleo]] == [("sub-cleo", True)]
    assert identities[people.dan] == []


def test_the_sign_in_columns_their_indexes_and_the_lookup_that_read_them_are_gone(upgraded: Upgraded) -> None:
    assert (upgraded.columns, upgraded.indexes, upgraded.lookup) == ([], [], None)


def test_every_other_column_of_every_member_and_past_version_stays_as_it_was(upgraded: Upgraded) -> None:
    before, after = upgraded.before, upgraded.after
    assert len(before.members) == FIELD_TEAM + 7  # the researchers, Ana, Ben, Cleo, Dan, Eve and Fay
    assert len(before.versions) >= 3  # Ana's version before her subject, Eve's two past names
    assert (after.members, after.versions) == (before.members, before.versions)


def test_row_level_security_policies_and_grants_of_members_and_their_history_are_unchanged(
    upgraded: Upgraded,
) -> None:
    assert upgraded.before.security["policies"], "members has its policies"
    assert upgraded.after.security == upgraded.before.security


def test_an_erased_member_still_has_no_email_and_no_other_constraint_changes(upgraded: Upgraded) -> None:
    before = {name: (definition, valid) for name, definition, valid in upgraded.before.constraints}
    after = {name: (definition, valid) for name, definition, valid in upgraded.after.constraints}
    dropped = {name for name, (definition, _) in before.items() if "oidc_" in definition}
    added = after.keys() - before.keys()

    assert dropped == {"members_check1"}
    assert added == {"members_erased_no_email_ck"}
    assert after["members_erased_no_email_ck"] == ("CHECK (((status <> 'erased'::text) OR (email IS NULL)))", True)
    assert {name: after[name] for name in after.keys() - added} == {
        name: before[name] for name in before.keys() - dropped
    }


async def test_an_erased_member_with_an_email_is_refused(upgraded: Upgraded) -> None:
    database, org, people = upgraded.database, upgraded.org, upgraded.people
    with pytest.raises(asyncpg.CheckViolationError, match="members_erased_no_email_ck"):
        async with database.transaction("baton_app", org.id, journaled=False) as connection:
            await connection.execute(
                "UPDATE baton.members SET status = 'erased', erased_at = now(), display_name = 'former member 9', "
                "pseudonym_no = 9, version = version + 1 WHERE org_id = $1 AND id = $2",
                org.id,
                people.dan,
            )


async def test_erasing_a_member_after_the_revision_gives_her_past_versions_her_pseudonym(upgraded: Upgraded) -> None:
    """Eve's identity is unlinked as erased and her row pseudonymized, as the erasure does; then
    ``baton_erase_member_history`` rewrites the versions that named her."""
    database, org, eve = upgraded.database, upgraded.org, upgraded.people.eve
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.member_identities SET issuer = NULL, subject = NULL, pairwise_sub = NULL, "
            "subject_hash = sha256(uuid_send(gen_random_uuid())), unlinked_at = now(), unlinked_reason = 'erased' "
            "WHERE org_id = $1 AND member_id = $2",
            org.id,
            eve,
        )
        await connection.execute(
            "UPDATE baton.members SET status = 'erased', erased_at = now(), display_name = 'former member 1', "
            "email = NULL, pseudonym_no = 1, version = version + 1 WHERE org_id = $1 AND id = $2",
            org.id,
            eve,
        )
        rewritten = await connection.fetchval("SELECT baton.baton_erase_member_history($1)", eve)
    async with database.connect() as connection:
        versions = await connection.fetch(
            "SELECT display_name, email FROM baton.members_history WHERE org_id = $1 AND id = $2", org.id, eve
        )

    assert len(versions) == 3  # her first name, Eve A. and Eve Adeyemi-Lund
    assert {tuple(row) for row in versions} == {("former member 1", None)}
    assert rewritten == len(versions) + 1  # and the one past version of her identity, unlinked as erased


async def subject_without_issuer(database: BatonDatabase) -> tuple[Organization, uuid.UUID]:
    org = await create_organization(database)
    async with database.transaction("baton_app", org.id) as connection:
        hana = uuid.uuid4()
        await connection.execute(PERSON, org.id, hana, "Hana Sato", "hana@acme.test", None, "sub-hana")
    return org, hana


def upgrade(database: BatonDatabase, revision: str) -> subprocess.CompletedProcess[str]:
    """``alembic upgrade`` as the migration job runs it, whatever it answers."""
    return subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", revision],
        cwd=SERVER_PACKAGE,
        env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


async def still_at_0088(database: BatonDatabase) -> tuple[Any, ...]:
    async with database.connect() as connection:
        return (
            await connection.fetchval("SELECT version_num FROM baton.alembic_version"),
            {tuple(row) for row in await connection.fetch(SIGN_IN_COLUMNS)},
            await connection.fetchval("SELECT to_regprocedure('baton.baton_sign_in_memberships(text, text)')"),
        )


def test_a_member_whose_subject_no_identity_can_hold_fails_the_revision_which_names_her_and_drops_nothing(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    """Hana's row names a subject without its issuer, which no identity can hold: the revision stops before the
    columns go, so an operator can fix her row and run it again."""
    database = database_factory("baton_revision_0089_unlinkable", BEFORE)
    _, hana = database.run(subject_without_issuer(database))

    completed = upgrade(database, "0089")

    assert completed.returncode != 0
    assert str(hana) in completed.stdout + completed.stderr
    version, columns, lookup = database.run(still_at_0088(database))
    assert (version, lookup is not None) == ("0088", True)
    assert {
        ("baton.members", "oidc_issuer"),
        ("baton.members", "oidc_subject"),
        ("baton.members_history", "oidc_issuer"),
        ("baton.members_history", "oidc_subject"),
    } <= columns


async def subject_another_member_holds(database: BatonDatabase) -> tuple[Organization, uuid.UUID, uuid.UUID]:
    """Gil signed in and is linked to ``sub-gil``; Ida's row, from an older import, names the same subject in its
    columns and has no identity."""
    org = await create_organization(database)
    async with database.transaction("baton_app", org.id) as connection:
        gil = await person(connection, org, "Gil Moreau", "gil@acme.test", None)
        await connection.execute(LINK, org.id, gil, ISSUER, "sub-gil")
        ida = await person(connection, org, "Ida Lind", "ida@acme.test", "sub-gil")
    return org, gil, ida


async def deployment_links(database: BatonDatabase, org: Organization, subject: str) -> list[uuid.UUID]:
    async with database.connect() as connection:
        rows = await connection.fetch(
            "SELECT member_id FROM baton.member_identities WHERE org_id = $1 AND provider_id IS NULL "
            "AND issuer = $2 AND subject = $3 ORDER BY linked_at",
            org.id,
            ISSUER,
            subject,
        )
    return [row["member_id"] for row in rows]


def test_a_member_whose_subject_another_members_identity_holds_fails_the_revision_and_is_linked_to_nothing(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    """Ida's columns name the subject Gil's identity holds: the revision never links her to it, so a sign-in with
    that subject keeps finding Gil alone; it stops naming Ida before the columns go."""
    database = database_factory("baton_revision_0089_taken_subject", BEFORE)
    org, gil, ida = database.run(subject_another_member_holds(database))

    completed = upgrade(database, "0089")

    assert completed.returncode != 0
    assert str(ida) in completed.stdout + completed.stderr
    assert str(gil) not in completed.stdout + completed.stderr
    assert database.run(deployment_links(database, org, "sub-gil")) == [gil]
    version, columns, lookup = database.run(still_at_0088(database))
    assert (version, lookup is not None) == ("0088", True)
    assert ("baton.members", "oidc_subject") in columns


async def revision_waits(database: BatonDatabase, deadline: float) -> None:
    """Until the revision's transaction is waiting, for a lock or between its attempts at it."""
    loop = asyncio.get_running_loop()
    async with database.connect() as observer:
        while loop.time() < deadline:
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_owner' "
                "AND state = 'active' AND wait_event_type IN ('Lock', 'Timeout')"
            ):
                return
    raise AssertionError("revision 0089 never waited for the running version's transaction")


async def read_members_while_the_revision_waits(database: BatonDatabase) -> tuple[int | None, str, Any, Any, Any, bool]:
    org = await create_organization(database)
    files = (  # the table's file and each history partition's (the partitioned history itself has none)
        "SELECT array_agg(pg_relation_filenode(oid) ORDER BY oid) FROM pg_class WHERE oid = 'baton.members'::regclass "
        "OR oid IN (SELECT inhrelid FROM pg_inherits WHERE inhparent = 'baton.members_history'::regclass)"
    )
    async with database.connect() as connection:
        before = await connection.fetchval(files)
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:  # a write of the running version: a member
        await writer.execute(
            "UPDATE baton.members SET time_zone = 'Europe/Madrid', version = version + 1 WHERE org_id = $1 AND id = $2",
            org.id,
            org.member_id,
        )
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0089",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as reader:
            await reader.execute("SET LOCAL lock_timeout = '2s'")
            members = await reader.fetchval("SELECT count(*) FROM baton.members WHERE org_id = $1", org.id)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
        kept = await connection.fetchval(
            "SELECT time_zone FROM baton.members WHERE org_id = $1 AND id = $2", org.id, org.member_id
        )
        rewritten = await connection.fetchval(files) != before  # a rewrite gives a table a new file
    return revision.returncode, output.decode(errors="replace")[-2000:], version, members, kept, rewritten


def test_members_are_read_while_the_revision_waits_for_a_transaction_that_writes_one(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0089_locks", BEFORE)

    returncode, output, version, members, kept, rewritten = database.run(
        read_members_while_the_revision_waits(database)
    )

    assert returncode == 0, output
    assert (version, members, kept, rewritten) == ("0089", 1, "Europe/Madrid", False)
