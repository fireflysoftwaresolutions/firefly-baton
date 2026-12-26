# ruff: noqa: S608
# The SQL names tables and roles from the catalog or the test itself, never from input.
"""The journal is append-only for every role, and its chain cannot fork, as data-model.md "Journal" requires.

Each test is a refusal of the design review: the head lock the runtime role cannot take itself, the chain guard's
compare-and-swap, the mutation guards that run as the invoker, and partitions read by name.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

import asyncpg
import pytest

ZERO = bytes(32)


def digest(*parts: object) -> bytes:
    return hashlib.sha256("|".join(str(part) for part in parts).encode()).digest()


async def new_chain(connection: asyncpg.Connection, org_id: uuid.UUID) -> uuid.UUID:
    """A new chain: the project chain of the organization's project (the organization's own chain holds the
    entries the fixtures journal their writes with)."""
    chain = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.journal_chains (org_id, id, kind, project_id) "
        "VALUES ($1, $2, 'project', (SELECT id FROM baton.projects WHERE org_id = $1 ORDER BY key LIMIT 1))",
        org_id,
        chain,
    )
    return chain


async def append(connection: asyncpg.Connection, org_id: uuid.UUID, chain: uuid.UUID, seq: int, prev: bytes) -> bytes:
    entry_hash = digest(chain, seq)
    await connection.execute(
        "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, "
        "trust, payload, prev_hash, hash) VALUES ($1, $2, $3, now(), $4, 'test.appended', 'organization', $7, "
        "'system', '{}', $5, $6)",
        org_id,
        chain,
        seq,
        uuid.uuid4(),
        prev,
        entry_hash,
        str(org_id),
    )
    return entry_hash


@pytest.fixture
async def chain_with_entry(baton: Any, organization: Any) -> tuple[uuid.UUID, bytes]:
    async with baton.transaction("baton_app", organization.id) as connection:
        chain = await new_chain(connection, organization.id)
        first = await append(connection, organization.id, chain, 1, ZERO)
    return chain, first


async def test_a_new_chain_gets_its_genesis_head(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        chain = await new_chain(connection, organization.id)
        head = await connection.fetchrow("SELECT seq, hash FROM baton.baton_journal_lock_head($1)", chain)
    assert (head["seq"], head["hash"]) == (0, ZERO)


async def test_an_append_through_the_head_lock_moves_the_head(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        chain = await new_chain(connection, organization.id)
        head = await connection.fetchrow("SELECT seq, hash FROM baton.baton_journal_lock_head($1)", chain)
        second = await append(connection, organization.id, chain, head["seq"] + 1, head["hash"])
        moved = await connection.fetchrow(
            "SELECT seq, hash FROM baton.journal_heads WHERE org_id = $1 AND chain_id = $2", organization.id, chain
        )
    assert (moved["seq"], moved["hash"]) == (1, second)


async def test_the_runtime_role_cannot_lock_or_move_a_head_itself(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        chain = await new_chain(connection, organization.id)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.execute(
                "SELECT seq FROM baton.journal_heads WHERE org_id = $1 AND chain_id = $2 FOR UPDATE",
                organization.id,
                chain,
            )
    async with baton.transaction("baton_app", organization.id) as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.execute("UPDATE baton.journal_heads SET seq = 7 WHERE org_id = $1", organization.id)


@pytest.mark.parametrize(
    ("seq", "prev"),
    [
        pytest.param(3, "head", id="gap"),
        pytest.param(1, "genesis", id="fork of the first entry"),
        pytest.param(2, "genesis", id="broken link"),
    ],
)
async def test_the_chain_guard_refuses_an_entry_that_does_not_follow_the_head(
    baton: Any, organization: Any, chain_with_entry: Any, seq: int, prev: str
) -> None:
    chain, first = chain_with_entry
    async with baton.transaction("baton_app", organization.id) as connection:
        with pytest.raises(asyncpg.SerializationError, match="does not follow the head"):
            await append(connection, organization.id, chain, seq, first if prev == "head" else ZERO)


async def test_an_entry_cannot_be_dated_into_another_partition(
    baton: Any, organization: Any, chain_with_entry: Any
) -> None:
    chain, first = chain_with_entry
    async with baton.transaction("baton_app", organization.id) as connection:
        with pytest.raises(asyncpg.CheckViolationError, match="recorded at the time of its transaction"):
            await connection.execute(
                "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, "
                "subject_id, trust, payload, prev_hash, hash) VALUES ($1, $2, 2, date_trunc('month', now()) + "
                "interval '1 month', $3, 'test.forked', 'organization', 'x', 'system', '{}', $4, $5)",
                organization.id,
                chain,
                uuid.uuid4(),
                first,
                digest("fork"),
            )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE baton.journal_entries SET type = 'test.tampered' WHERE org_id = $1",
        "DELETE FROM baton.journal_entries WHERE org_id = $1",
        "UPDATE baton.journal_chains SET kind = 'organization' WHERE org_id = $1",
        "DELETE FROM baton.journal_paths WHERE org_id = $1",
        "UPDATE baton.journal_checkpoints SET sink_ref = 'x' WHERE org_id = $1",
    ],
)
async def test_the_runtime_role_cannot_change_journal_rows(
    baton: Any, organization: Any, chain_with_entry: Any, statement: str
) -> None:
    """AC-478 (in part: verification passes after the refused statements): The journal is append-only."""
    async with baton.transaction("baton_app", organization.id) as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="permission denied"):
            await connection.execute(statement, organization.id)


@pytest.mark.parametrize("table", ["journal_entries", "journal_paths", "journal_heads", "journal_chains"])
async def test_no_role_but_the_superuser_may_truncate_the_journal(baton: Any, table: str) -> None:
    async with baton.connect("baton_owner") as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="TRUNCATE on"):
            await connection.execute(f"TRUNCATE baton.{table} CASCADE")


@pytest.fixture
async def writer_with_update(baton: Any) -> Any:
    """A role given UPDATE and DELETE on the journal by mistake: the guard, not the grant, must stop it."""
    role = f"probe_writer_{uuid.uuid4().hex[:8]}"
    async with baton.connect() as connection:
        await connection.execute(f"CREATE ROLE {role} NOLOGIN NOBYPASSRLS")
        await connection.execute(f"GRANT USAGE ON SCHEMA baton TO {role}")
        await connection.execute(f"GRANT SELECT, UPDATE, DELETE ON baton.journal_entries TO {role}")
    yield role
    async with baton.connect() as connection:
        await connection.execute(f"REVOKE ALL ON baton.journal_entries FROM {role}")
        await connection.execute(f"REVOKE ALL ON SCHEMA baton FROM {role}")
        await connection.execute(f"DROP ROLE {role}")


async def test_the_mutation_guard_stops_a_role_that_was_granted_update(
    baton: Any, organization: Any, chain_with_entry: Any, writer_with_update: str
) -> None:
    async with baton.connect() as connection, connection.transaction():
        await connection.execute(f"SET LOCAL ROLE {writer_with_update}")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="UPDATE on journal_entries"):
            await connection.execute(
                "UPDATE baton.journal_entries SET type = 'test.tampered' WHERE org_id = $1", organization.id
            )


async def test_the_owner_cannot_delete_entries_outside_retention(
    baton: Any, organization: Any, chain_with_entry: Any
) -> None:
    async with baton.transaction("baton_owner", organization.id) as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="DELETE on journal_entries"):
            await connection.execute("DELETE FROM baton.journal_entries WHERE org_id = $1", organization.id)


async def test_the_maintenance_flag_alone_does_not_let_the_runtime_role_write(
    baton: Any, organization: Any, chain_with_entry: Any, writer_with_update: str
) -> None:
    async with baton.connect() as connection, connection.transaction():
        await connection.execute(f"SET LOCAL ROLE {writer_with_update}")
        await connection.execute(
            "SELECT set_config('baton.org_id', $1, true), set_config('baton.journal_maintenance', 'on', true)",
            str(organization.id),
        )
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="DELETE on journal_entries"):
            await connection.execute("DELETE FROM baton.journal_entries WHERE org_id = $1", organization.id)


@pytest.mark.parametrize("role", ["baton_app", "baton_readonly"])
async def test_a_partition_read_by_name_is_refused(baton: Any, chain_with_entry: Any, role: str) -> None:
    async with baton.connect() as connection:
        partition = await connection.fetchval(
            "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
            "WHERE i.inhparent = 'baton.journal_entries'::regclass AND c.relname = "
            "'journal_entries_y' || to_char(now(), 'YYYY') || 'm' || to_char(now(), 'MM')"
        )
    async with baton.connect(role) as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="permission denied"):
            await connection.fetchval(f"SELECT count(*) FROM baton.{partition}")


async def test_a_partition_obeys_its_own_policy_even_when_granted(
    baton: Any, organization: Any, chain_with_entry: Any
) -> None:
    role = f"probe_reader_{uuid.uuid4().hex[:8]}"
    partition = "journal_entries_y{:%Y}m{:%m}"
    async with baton.connect() as connection:
        now = await connection.fetchval("SELECT now()")
        partition = partition.format(now, now)
        own = await connection.fetchval(f"SELECT count(*) FROM baton.{partition} WHERE org_id = $1", organization.id)
        assert own >= 1  # the chain's entry, and the entries the organization's fixtures were journaled with
        await connection.execute(f"CREATE ROLE {role} NOLOGIN NOBYPASSRLS")
        await connection.execute(f"GRANT USAGE ON SCHEMA baton TO {role}")
        await connection.execute(f"GRANT SELECT ON baton.{partition} TO {role}")
        try:
            async with connection.transaction():
                await connection.execute(f"SET LOCAL ROLE {role}")
                assert await connection.fetchval(f"SELECT count(*) FROM baton.{partition}") == 0
                await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
                assert await connection.fetchval(f"SELECT count(*) FROM baton.{partition}") == own
        finally:
            await connection.execute(f"REVOKE ALL ON baton.{partition} FROM {role}")
            await connection.execute(f"REVOKE ALL ON SCHEMA baton FROM {role}")
            await connection.execute(f"DROP ROLE {role}")


async def test_a_checkpoint_records_its_sink_once(baton: Any, organization: Any, chain_with_entry: Any) -> None:
    chain, first = chain_with_entry
    checkpoint = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.journal_checkpoints (org_id, id, chain_id, reason, first_seq, last_seq, last_hash, "
            "first_prev_hash, body, digest) VALUES ($1, $2, $3, 'hourly', 1, 1, $4, $5, '{}', $6)",
            organization.id,
            checkpoint,
            chain,
            first,
            ZERO,
            digest("checkpoint"),
        )
        await connection.execute("SELECT baton.baton_journal_record_sink($1, 'sink://chain/1.json')", checkpoint)
        stored = await connection.fetchrow(
            "SELECT sink_ref, sink_written_at IS NOT NULL AS written, "
            "current_setting('baton.journal_maintenance', true) AS flag "
            "FROM baton.journal_checkpoints WHERE org_id = $1 AND id = $2",
            organization.id,
            checkpoint,
        )
        assert (stored["sink_ref"], stored["written"], stored["flag"]) == ("sink://chain/1.json", True, "off")
        with pytest.raises(asyncpg.NoDataFoundError, match="no sink to record"):
            await connection.execute("SELECT baton.baton_journal_record_sink($1, 'sink://other')", checkpoint)
