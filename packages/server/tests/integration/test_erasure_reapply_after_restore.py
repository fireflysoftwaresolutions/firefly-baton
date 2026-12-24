"""After a restore, ``baton-server erasures reapply`` applies again the member erasures the restore lost, on PostgreSQL
17, as an operator runs it (ADR 0037, the backups threat; docs/operations/runbooks/restore.md).

A backup of the organization's database is taken (a file copy of the database, ``CREATE DATABASE … TEMPLATE``) while
Eve and Zoe still hold their personal data: Eve deactivated, Zoe deactivated with her erasure approved but not yet run,
Ivy, Kai, Mia and Noa active, Rex deactivated, and Pia a placeholder (an imported identity, such as an agent's). After
it, Eve asks for her erasure and it is approved; Ivy is deactivated, her work going to Ana, and her erasure approved;
Leo joins, Kai is deactivated, his work going to Leo, and his erasure approved; then Leo leaves and is approved too; Rex
comes back, Mia is deactivated, her work going to Rex, and her erasure approved; Noa is deactivated naming Pia (a list
the console could not have written, as a successor is a person) and her erasure approved. The data request job erases
all seven in the live database. ``deploy/postgres/erasures.sql`` lists the live database's erasures with each one's
successor, and the command applies them to the restored backup:

- Eve, Zoe, Ivy, Kai, Mia and Noa hold no personal data any more (name, email, sign-in identity, the texts they wrote),
  Ana keeps hers, and the restored database's journal records their erasures; Zoe's restored request completes;
- Ivy, Kai, Mia and Noa, active in the backup, are deactivated again first: Ivy's work goes to Ana, whom her
  deactivation named; Kai's successor Leo is not in the backup, Mia's Rex is deactivated there and Noa's Pia is no
  person, so nothing of theirs is handed over and Ana, the admin, is told of each by their pseudonym;
- Leo, whom the backup does not hold, needs nothing, and the command exits 0;
- a second run finds every erasure applied already.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.test_jobs_command import JOB_SECONDS, server_environment

ROOT = Path(__file__).resolve().parents[4]
ERASURES_SQL = ROOT / "deploy/postgres/erasures.sql"
ISSUER = "https://id.baton.test/realms/restore"


@dataclass(frozen=True)
class Members:
    eve: uuid.UUID
    zoe: uuid.UUID
    ivy: uuid.UUID
    kai: uuid.UUID
    leo: uuid.UUID
    mia: uuid.UUID
    noa: uuid.UUID


@dataclass(frozen=True)
class Restored:
    backup: Any
    org: Any
    members: Members
    before: dict[str, Any]
    first: subprocess.CompletedProcess[str]
    second: subprocess.CompletedProcess[str]
    zoe_request: uuid.UUID


async def deactivations(database: Any, org: Any) -> dict[str, str | None]:
    """The successor each ``member.deactivated`` entry of ``database`` names, by member id."""
    async with database.connect() as connection:
        rows = await connection.fetch(
            "SELECT subject_id, payload ->> 'successor' AS successor FROM baton.journal_entries "
            "WHERE org_id = $1 AND type = 'member.deactivated' ORDER BY seq",
            org.id,
        )
    return {row["subject_id"]: row["successor"] for row in rows}


async def add_person(connection: Any, org: Any, name: str, status: str) -> uuid.UUID:
    """A person with an email, a sign-in identity and a text they wrote."""
    member_id = uuid.uuid4()
    subject = f"{name.lower()}-sub"
    await connection.execute(
        "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email) "
        "VALUES ($1, $2, 'person', $3, 'member', $4, $5)",
        org.id,
        member_id,
        status,
        name,
        f"{name.lower()}@acme.test",
    )
    await connection.execute(
        "INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, "
        "linked_via) VALUES ($1, $2, $3, NULL, $4, $5, $6, 'sign_in')",
        org.id,
        uuid.uuid4(),
        member_id,
        ISSUER,
        subject,
        hashlib.sha256(ISSUER.encode() + b"\x00" + subject.encode()).digest(),
    )
    body = f"{name} wrote this"
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'reason', $3, $4::text, substring(sha256(convert_to($4::text, 'UTF8')) FROM 1 FOR 16), "
        "sha256(convert_to($4::text, 'UTF8')))",
        org.id,
        uuid.uuid4(),
        member_id,
        body,
    )
    return member_id


async def add_placeholder(connection: Any, org: Any, identity: str) -> uuid.UUID:
    """A placeholder member, as an import makes one for an identity that is no person of the organization."""
    member_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, placeholder_identity) "
        "VALUES ($1, $2, 'placeholder', 'active', 'member', $3, $3)",
        org.id,
        member_id,
        identity,
    )
    return member_id


async def approve_erasure(connection: Any, org: Any, member_id: uuid.UUID) -> uuid.UUID:
    """An erasure the member asked for and the admin (Ana) approved, as the approval leaves it for the job."""
    request_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, state, "
        "approved_by_member_id, due_at) VALUES ($1, $2, 'erasure', $3, $3, 'approved', $4, now() + interval '30 days')",
        org.id,
        request_id,
        member_id,
        org.member_id,
    )
    return request_id


async def deactivate(connection: Any, org: Any, member_id: uuid.UUID, successor: uuid.UUID) -> None:
    """The member's deactivation as the live database recorded it: the status, and ``member.deactivated`` naming the
    successor, on the organization's chain."""
    await connection.execute(
        "UPDATE baton.members SET status = 'deactivated', deactivated_at = now() WHERE org_id = $1 AND id = $2",
        org.id,
        member_id,
    )
    chain = await connection.fetchval(
        "SELECT id FROM baton.journal_chains WHERE org_id = $1 AND kind = 'organization'", org.id
    )
    head = await connection.fetchrow("SELECT seq, hash FROM baton.baton_journal_lock_head($1)", chain)
    await connection.execute(
        "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, "
        "trust, payload, prev_hash, hash) VALUES ($1, $2, $3, now(), $4, 'member.deactivated', 'member', $5, "
        "'console', $6::jsonb, $7, $8)",
        org.id,
        chain,
        int(head["seq"]) + 1,
        uuid.uuid4(),
        str(member_id),
        json.dumps({"successor": str(successor), "handoff": str(uuid.uuid4())}),
        head["hash"],
        hashlib.sha256(f"deactivated:{member_id}".encode()).digest(),
    )


async def back_up(source: Any) -> str:
    """A copy of the database's files as they are now: the backup a restore brings back."""
    name = f"{source.name}_backup"
    connection = await asyncpg.connect(source.cluster.dsn("postgres"))
    try:
        # no session (autovacuum's either) may be connected to a template while it is copied
        await connection.execute(f'ALTER DATABASE "{source.name}" WITH ALLOW_CONNECTIONS false')
        await connection.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = $1 AND pid <> pg_backend_pid()",
            source.name,
        )
        await connection.execute(f'CREATE DATABASE "{name}" TEMPLATE "{source.name}"')
        await connection.execute(f'ALTER DATABASE "{source.name}" WITH ALLOW_CONNECTIONS true')
    finally:
        await connection.close()
    return name


async def drop(cluster: Any, name: str) -> None:
    connection = await asyncpg.connect(cluster.dsn("postgres"))
    try:
        await connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await connection.close()


async def erasure_list(database: Any) -> str:
    """``psql -At -f deploy/postgres/erasures.sql`` on ``database``, as the superuser."""
    async with database.connect() as connection:
        rows = await connection.fetch(ERASURES_SQL.read_text(encoding="utf-8"))
    return "".join(f"{row[0]}\n" for row in rows)


async def personal_data(database: Any, org: Any, member_id: uuid.UUID) -> dict[str, Any]:
    async with database.connect() as connection:
        member = await connection.fetchrow(
            "SELECT display_name, email, status FROM baton.members WHERE org_id = $1 AND id = $2", org.id, member_id
        )
        identities = await connection.fetch(
            "SELECT issuer, subject FROM baton.member_identities WHERE org_id = $1 AND member_id = $2",
            org.id,
            member_id,
        )
        bodies = await connection.fetch(
            "SELECT body FROM baton.texts WHERE org_id = $1 AND author_member_id = $2", org.id, member_id
        )
    return {
        "name": member["display_name"],
        "email": member["email"],
        "status": member["status"],
        "identities": [(row["issuer"], row["subject"]) for row in identities],
        "texts": [row["body"] for row in bodies],
    }


def reapply(database: Any, listing: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "baton_server.main", "erasures", "reapply", str(listing)],
        env=server_environment(database),
        capture_output=True,
        text=True,
        timeout=JOB_SECONDS,
        check=False,
    )


def outcomes(completed: subprocess.CompletedProcess[str]) -> dict[str, str]:
    """The command's own lines (pyfly's log shares standard output in the test profile), by member id."""
    found = re.findall(r"^([a-z -]+): member (mbr_\w+) of organization", completed.stdout, re.M)
    return {member: outcome for outcome, member in found}


@pytest.fixture(scope="module")
def restored(
    database_factory: Callable[..., Any], make_organization: Callable[[Any], Any], tmp_path_factory: Any
) -> Iterator[Restored]:
    source = database_factory("baton_restore_src")
    org = source.run(make_organization(source))

    async def before_the_backup() -> tuple[uuid.UUID, ...]:
        async with source.transaction("baton_app", org.id) as connection:
            eve = await add_person(connection, org, "Eve", "deactivated")
            zoe = await add_person(connection, org, "Zoe", "deactivated")
            ivy = await add_person(connection, org, "Ivy", "active")
            kai = await add_person(connection, org, "Kai", "active")
            mia = await add_person(connection, org, "Mia", "active")
            noa = await add_person(connection, org, "Noa", "active")
            rex = await add_person(connection, org, "Rex", "deactivated")
            pia = await add_placeholder(connection, org, "pia@build-host")
            zoe_request = await approve_erasure(connection, org, zoe)
        return eve, zoe, ivy, kai, mia, noa, rex, pia, zoe_request

    eve, zoe, ivy, kai, mia, noa, rex, pia, zoe_request = source.run(before_the_backup())
    backup_name = source.run(back_up(source))
    backup = type(source)(source.cluster, backup_name)
    try:

        async def after_the_backup() -> uuid.UUID:
            async with source.transaction("baton_app", org.id) as connection:
                await approve_erasure(connection, org, eve)
                await deactivate(connection, org, ivy, org.member_id)
                await approve_erasure(connection, org, ivy)
                leo = await add_person(connection, org, "Leo", "active")
                await deactivate(connection, org, kai, leo)
                await approve_erasure(connection, org, kai)
            async with source.transaction("baton_app", org.id) as connection:
                await connection.execute(
                    "UPDATE baton.members SET status = 'deactivated', deactivated_at = now() "
                    "WHERE org_id = $1 AND id = $2",
                    org.id,
                    leo,
                )
                await approve_erasure(connection, org, leo)
            async with source.transaction("baton_app", org.id) as connection:
                await connection.execute(
                    "UPDATE baton.members SET status = 'active', deactivated_at = NULL WHERE org_id = $1 AND id = $2",
                    org.id,
                    rex,
                )
                await deactivate(connection, org, mia, rex)
                await approve_erasure(connection, org, mia)
                await deactivate(connection, org, noa, pia)
                await approve_erasure(connection, org, noa)
            return leo

        leo = source.run(after_the_backup())
        job = subprocess.run(
            [sys.executable, "-m", "baton_server.main", "job", "run", "DataRequestJobs.run"],
            env=server_environment(source),
            capture_output=True,
            text=True,
            timeout=JOB_SECONDS,
            check=False,
        )
        assert job.returncode == 0, job.stderr[-3000:]
        members = Members(eve, zoe, ivy, kai, leo, mia, noa)
        for erased in (eve, zoe, ivy, kai, leo, mia, noa):
            assert source.run(personal_data(source, org, erased))["status"] == "erased", "the live database erased her"
        listing = tmp_path_factory.mktemp("restore") / "erasures.jsonl"
        listing.write_text(source.run(erasure_list(source)), encoding="utf-8")
        before = source.run(personal_data(backup, org, eve))
        first = reapply(backup, listing)
        second = reapply(backup, listing)
        yield Restored(backup, org, members, before, first, second, zoe_request)
    finally:
        asyncio.run(drop(source.cluster, backup_name))


def test_the_restored_backup_holds_no_personal_data_of_the_members_erased_after_it(restored: Restored) -> None:
    assert restored.before["email"] == "eve@acme.test", "the backup was taken before Eve's erasure"
    backup, org, members = restored.backup, restored.org, restored.members

    for erased in (members.eve, members.zoe, members.ivy, members.kai, members.mia, members.noa):
        data = backup.run(personal_data(backup, org, erased))
        assert data["name"].startswith("former member "), data
        assert (data["email"], data["status"]) == (None, "erased")
        assert data["identities"] == [(None, None)]
        assert data["texts"] == [None]
    ana = backup.run(personal_data(backup, org, org.member_id))
    assert (ana["name"], ana["email"], ana["status"]) == ("Ana", f"ana@{org.slug}.test", "active")


def test_the_restored_journal_records_each_erasure_and_zoes_restored_request_completes(restored: Restored) -> None:
    backup, org, members = restored.backup, restored.org, restored.members

    async def facts() -> tuple[list[tuple[str, str]], str]:
        async with backup.connect() as connection:
            entries = await connection.fetch(
                "SELECT type, subject_id FROM baton.journal_entries WHERE org_id = $1 AND type IN "
                "('member.erased', 'data_request.completed') ORDER BY seq",
                org.id,
            )
            state = await connection.fetchval(
                "SELECT state FROM baton.data_requests WHERE org_id = $1 AND id = $2", org.id, restored.zoe_request
            )
        return [(row["type"], row["subject_id"]) for row in entries], state

    entries, state = backup.run(facts())

    assert sorted(entries) == sorted(
        [
            ("member.erased", str(members.eve)),
            ("member.erased", str(members.zoe)),
            ("member.erased", str(members.ivy)),
            ("member.erased", str(members.kai)),
            ("member.erased", str(members.mia)),
            ("member.erased", str(members.noa)),
            ("data_request.completed", str(restored.zoe_request)),
        ]
    )
    assert state == "completed"


def test_an_active_member_is_deactivated_again_first_and_the_admins_hear_of_one_with_no_successor(
    restored: Restored,
) -> None:
    backup, org, members = restored.backup, restored.org, restored.members

    async def notices() -> list[tuple[str, str]]:
        async with backup.connect() as connection:
            rows = await connection.fetch(
                "SELECT ref_id, summary FROM baton.inbox_items WHERE org_id = $1 AND member_id = $2 "
                "AND ref_type = 'member'",
                org.id,
                org.member_id,
            )
        return [(row["ref_id"], row["summary"]) for row in rows]

    assert restored.first.returncode == 0, restored.first.stderr[-3000:]
    assert outcomes(restored.first) == {
        encode("mbr", members.eve): "re-applied",
        encode("mbr", members.zoe): "re-applied",
        encode("mbr", members.ivy): "deactivated again and re-applied",
        encode("mbr", members.kai): "deactivated again with no successor and re-applied",
        encode("mbr", members.leo): "absent",
        encode("mbr", members.mia): "deactivated again with no successor and re-applied",
        encode("mbr", members.noa): "deactivated again with no successor and re-applied",
    }
    assert re.search(
        r"^7 erasures: 2 re-applied, 1 deactivated again and re-applied, "
        r"3 deactivated again with no successor and re-applied, 1 absent$",
        restored.first.stdout,
        re.M,
    ), restored.first.stdout
    named = backup.run(deactivations(backup, org))
    assert (named[str(members.ivy)], named[str(members.kai)]) == (str(org.member_id), None)
    told = dict(backup.run(notices()))
    assert sorted(told) == sorted(encode("mbr", m) for m in (members.kai, members.mia, members.noa))
    no_successor = re.compile(r"^former member \d+ was deactivated again after a restore, with no successor")
    assert all(no_successor.match(summary) for summary in told.values()), told


def test_a_successor_the_restored_database_holds_deactivated_or_as_no_person_receives_nothing(
    restored: Restored,
) -> None:
    """Mia named Rex, whom the backup holds deactivated, and Noa named Pia, a placeholder: neither gets their work."""
    backup, org, members = restored.backup, restored.org, restored.members

    async def handed_over() -> list[str]:
        async with backup.connect() as connection:
            rows = await connection.fetch(
                "SELECT sender_member_id FROM baton.handoffs WHERE org_id = $1 AND sender_member_id = ANY($2::uuid[])",
                org.id,
                [members.mia, members.noa],
            )
        return [str(row["sender_member_id"]) for row in rows]

    named = backup.run(deactivations(backup, org))

    assert (named[str(members.mia)], named[str(members.noa)]) == (None, None)
    assert backup.run(handed_over()) == []


def test_a_second_run_finds_the_erasures_applied_already(restored: Restored) -> None:
    members = restored.members

    assert restored.second.returncode == 0, restored.second.stderr[-3000:]
    assert outcomes(restored.second) == {
        encode("mbr", members.eve): "already erased",
        encode("mbr", members.zoe): "already erased",
        encode("mbr", members.ivy): "already erased",
        encode("mbr", members.kai): "already erased",
        encode("mbr", members.leo): "absent",
        encode("mbr", members.mia): "already erased",
        encode("mbr", members.noa): "already erased",
    }
