"""Revision 0047 on a database that revision 0046 left: every member with an ``oidc_subject`` gets one identity of
the deployment provider (provider null, ``linked_via`` ``backfill``) with the member's version, so no row begins a
version, none goes to history and no journal entry is written; identities the new version already linked, or an
admin unlinked, are left as they are; a second run changes nothing; a member the backfill could not link fails the
revision; and a downgrade is refused.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import subprocess
import sys
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from packages.server.tests.integration.conftest import (
    SERVER_PACKAGE,
    BatonDatabase,
    Organization,
    create_organization,
    migrate,
)

BEFORE = "0046"
ISSUER = "https://sign-in.baton.test/realms/baton"
NIL = uuid.UUID(int=0)
CREATED = dt.datetime(2026, 3, 2, 8, 30, tzinfo=dt.UTC)
VERSION_BEGAN = dt.datetime(2026, 6, 1, 12, 0, tzinfo=dt.UTC)


def subject_hash(subject: str) -> bytes:
    return hashlib.sha256(ISSUER.encode() + b"\x00" + subject.encode()).digest()


def alembic(database: BatonDatabase, *command: str) -> subprocess.CompletedProcess[str]:
    """An Alembic command as the migration job runs it, whatever its outcome."""
    return subprocess.run(
        [sys.executable, "-m", "alembic", *command],
        cwd=SERVER_PACKAGE,
        env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


async def older_member(
    database: BatonDatabase, org: Organization, name: str, subject: str | None, status: str
) -> uuid.UUID:
    """A member the previous release wrote before the backfill began: its version is the one it began months ago."""
    member_id = uuid.uuid4()
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")  # as a restore loads it
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, display_name, email, oidc_issuer, oidc_subject, "
            "created_at, sys_from_txn, sys_from_at) VALUES ($1, $2, 'person', $3, $4, $5, $6, $7, $8, $9, $10)",
            org.id,
            member_id,
            status,
            name,
            f"{name.lower()}@{org.slug}.test",
            ISSUER if subject else None,
            subject,
            CREATED,
            NIL,
            VERSION_BEGAN,
        )
    return member_id


async def seed(database: BatonDatabase, org: Organization) -> dict[str, Any]:
    """Members of every kind the backfill meets, and the identities the new version wrote while it rolled out."""
    tag = org.slug
    members = {
        "active": await older_member(database, org, "Ada", f"{tag}-ada", "active"),
        "deactivated": await older_member(database, org, "Dan", f"{tag}-dan", "deactivated"),
        "invited": await older_member(database, org, "Ivy", None, "invited"),
    }
    async with database.transaction("baton_app", org.id) as connection:
        for name in ("fresh", "linked", "unlinked"):  # written by a version running now, seconds before the backfill
            members[name] = uuid.uuid4()
            await connection.execute(
                "INSERT INTO baton.members (org_id, id, kind, status, display_name, email, oidc_issuer, oidc_subject) "
                "VALUES ($1, $2, 'person', 'active', $3, $4, $5, $6)",
                org.id,
                members[name],
                name.title(),
                f"{name}@{tag}.test",
                ISSUER,
                f"{tag}-{name}",
            )
        existing = {}
        for name, unlinked in (("linked", False), ("unlinked", True)):
            existing[name] = uuid.uuid4()
            await connection.execute(
                "INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, "
                "subject_hash, linked_via, unlinked_at, unlinked_reason) VALUES ($1, $2, $3, NULL, $4, $5, $6, "
                "'sign_in', CASE WHEN $7 THEN now() END, CASE WHEN $7 THEN 'admin' END)",
                org.id,
                existing[name],
                members[name],
                ISSUER,
                f"{tag}-{name}",
                subject_hash(f"{tag}-{name}"),
                unlinked,
            )
    return {"members": members, "existing": existing}


async def snapshot(database: BatonDatabase, org: Organization) -> dict[str, Any]:
    async with database.connect() as connection:
        return {
            "identities": {
                row["id"]: dict(row)
                for row in await connection.fetch("SELECT * FROM baton.member_identities WHERE org_id = $1", org.id)
            },
            "members": {
                row["id"]: (row["sys_from_txn"], row["sys_from_at"], row["created_at"])
                for row in await connection.fetch(
                    "SELECT id, sys_from_txn, sys_from_at, created_at FROM baton.members WHERE org_id = $1", org.id
                )
            },
            "history": (
                await connection.fetchval("SELECT count(*) FROM baton.members_history WHERE org_id = $1", org.id),
                await connection.fetchval(
                    "SELECT count(*) FROM baton.member_identities_history WHERE org_id = $1", org.id
                ),
            ),
            "journal": await connection.fetchval(
                "SELECT count(*) FROM baton.journal_entries WHERE org_id = $1", org.id
            ),
        }


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, list[Any]]:
    database = database_factory("baton_identities_backfill", BEFORE)

    async def before() -> list[Any]:
        filled = []
        for _ in range(2):  # row-level security is forced, so the backfill runs once per organization
            org = await create_organization(database)
            filled.append((org, await seed(database, org), await snapshot(database, org)))
        return filled

    filled = database.run(before())
    # to 0047, not head: the second run rewinds to 0046, and a later revision cannot run twice
    migrate(database, "0047", arguments=("backfill_batch=1",))  # a member per transaction: the backfill crosses batches
    return database, filled


async def test_each_member_with_a_subject_gets_one_deployment_identity_with_the_members_version(upgraded: Any) -> None:
    database, filled = upgraded
    for org, seeded, before in filled:
        after = await snapshot(database, org)
        members = seeded["members"]
        new = [row for row in after["identities"].values() if row["id"] not in before["identities"]]
        assert sorted(row["member_id"] for row in new) == sorted(
            members[name] for name in ("active", "deactivated", "fresh")
        )
        for row in new:
            txn, began, created = after["members"][row["member_id"]]
            subject = row["subject"]
            assert (row["org_id"], row["provider_id"], row["issuer"], row["linked_via"]) == (
                org.id,
                None,
                ISSUER,
                "backfill",
            )
            assert row["subject_hash"] == subject_hash(subject)
            assert (row["linked_at"], row["last_sign_in_at"], row["unlinked_at"], row["pairwise_sub"]) == (
                created,
                None,
                None,
                None,
            )
            assert (row["sys_from_txn"], row["sys_from_at"]) == (txn, began)  # the member's version: no new one
            assert row["id"].version == 7
        older = {members["active"], members["deactivated"]}
        assert {(after["members"][m][0], after["members"][m][1], after["members"][m][2]) for m in older} == {
            (NIL, VERSION_BEGAN, CREATED)
        }
        subjects = {row["member_id"]: row["subject"] for row in new}
        assert subjects[members["active"]] == f"{org.slug}-ada"


async def test_identities_already_written_stay_and_nothing_is_journaled(upgraded: Any) -> None:
    database, filled = upgraded
    for org, seeded, before in filled:
        after = await snapshot(database, org)
        for identity_id in seeded["existing"].values():
            assert after["identities"][identity_id] == before["identities"][identity_id]
        per_member: dict[uuid.UUID, int] = {}
        for row in after["identities"].values():
            per_member[row["member_id"]] = per_member.get(row["member_id"], 0) + 1
        with_subject = {member for name, member in seeded["members"].items() if name != "invited"}
        assert per_member == dict.fromkeys(with_subject, 1)  # the unlinked identity is not linked again
        assert after["members"] == before["members"]
        assert (after["history"], after["journal"]) == (before["history"], before["journal"])


async def test_a_second_run_of_the_backfill_changes_nothing(upgraded: Any) -> None:
    database, filled = upgraded
    first = [await snapshot(database, org) for org, _, _ in filled]
    for found in first:  # what the first run backfilled: Ada, Dan and the fresh member of each organization
        assert sum(row["linked_via"] == "backfill" for row in found["identities"].values()) == 3
    async with database.connect() as connection:
        await connection.execute("UPDATE baton.alembic_version SET version_num = $1", BEFORE)
    migrate(database, "0047", arguments=("backfill_batch=1",))
    assert [await snapshot(database, org) for org, _, _ in filled] == first
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
        left = await connection.fetchval(
            "SELECT count(*) FROM pg_proc WHERE proname = 'baton_backfill_member_identities'"
        )
    assert (version, left) == ("0047", 0)  # the revision ran again; its procedure lives only while it runs


async def test_a_downgrade_is_refused_and_the_schema_stays(upgraded: Any) -> None:
    database, _ = upgraded
    completed = alembic(database, "downgrade", "0045")
    assert completed.returncode != 0
    assert "forward only" in completed.stdout + completed.stderr
    async with database.connect() as connection:
        assert await connection.fetchval("SELECT version_num FROM baton.alembic_version") == "0047"


def test_a_member_the_backfill_cannot_link_fails_the_revision(database_factory: Callable[..., BatonDatabase]) -> None:
    database = database_factory("baton_identities_conflict", BEFORE)

    async def before() -> tuple[Organization, uuid.UUID]:
        org = await create_organization(database)
        ada = await older_member(database, org, "Ada", "taken-subject", "active")
        async with database.transaction("baton_app", org.id) as connection:
            # a wrong link the new version wrote: Ada's subject on Ana, so Ada's own identity cannot be inserted
            await connection.execute(
                "INSERT INTO baton.member_identities (org_id, id, member_id, issuer, subject, subject_hash, "
                "linked_via) VALUES ($1, $2, $3, $4, 'taken-subject', $5, 'sign_in')",
                org.id,
                uuid.uuid4(),
                org.member_id,
                ISSUER,
                subject_hash("taken-subject"),
            )
        return org, ada

    async def after(org: Organization, ada: uuid.UUID) -> tuple[Any, Any]:
        async with database.connect() as connection:
            version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
            linked = await connection.fetchval(
                "SELECT count(*) FROM baton.member_identities WHERE org_id = $1 AND member_id = $2", org.id, ada
            )
        return version, linked

    org, ada = database.run(before())
    completed = alembic(database, "-x", "backfill_batch=1", "upgrade", "head")
    assert completed.returncode != 0
    assert f"organization {org.id}: 1 members" in completed.stdout + completed.stderr
    assert database.run(after(org, ada)) == (BEFORE, 0)  # the revision stays to be run again once the link is fixed


def test_a_member_whose_subject_no_identity_can_hold_fails_the_last_check_by_name(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_identities_too_long", BEFORE)

    async def before() -> tuple[Organization, uuid.UUID, uuid.UUID]:
        org = await create_organization(database)
        ada = await older_member(database, org, "Ada", f"{org.slug}-ada", "active")
        long = await older_member(database, org, "Lee", "s" * 256, "active")  # an identity's subject is 255 at most
        return org, ada, long

    async def after(org: Organization) -> tuple[Any, Any]:
        async with database.connect() as connection:
            version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
            linked = await connection.fetch("SELECT member_id FROM baton.member_identities WHERE org_id = $1", org.id)
        return version, [row["member_id"] for row in linked]

    org, ada, long = database.run(before())
    completed = alembic(database, "-x", "backfill_batch=1", "upgrade", "head")
    output = completed.stdout + completed.stderr

    assert completed.returncode != 0
    assert f"organization {org.id}: 1 members" in output
    assert str(long) in output
    assert str(ada) not in output
    assert "check constraint" not in output
    assert database.run(after(org)) == (BEFORE, [ada])  # Ada's batch committed; the revision stays to be run again
