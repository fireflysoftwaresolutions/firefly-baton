"""The suite's PostgreSQL is version 17, prepared as a deployment is, and the tamper helper changes one entry only."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from pathlib import Path

import asyncpg
import pytest

from e2e.harness.postgres import BatonDatabase, PostgresEndpoint, require_version
from e2e.harness.server import base_environment


@pytest.fixture(scope="module")
def database(postgres: PostgresEndpoint, tmp_path_factory: pytest.TempPathFactory) -> Iterator[BatonDatabase]:
    log = tmp_path_factory.mktemp("postgres") / "migrations.log"
    prepared = BatonDatabase.prepare(postgres, environment=base_environment(), log=log)
    yield prepared
    prepared.drop()


async def _insert_entry(database: BatonDatabase, chain: str) -> None:
    """One journal entry written past the guards, so the test owns a row to tamper with."""
    connection = await asyncpg.connect(database.endpoint.dsn(database=database.name))
    try:
        async with connection.transaction():
            await connection.execute("SET LOCAL session_replication_role = replica")
            await connection.execute(
                "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type,"
                " subject_id, trust, payload, prev_hash, hash) VALUES ($1::uuid, $2::uuid, 1, now(), $3::uuid,"
                " 'tool.recorded', 'session', 'ses', 'device_hook', $4::jsonb, $5, $5)",
                str(uuid.uuid4()),
                chain,
                str(uuid.uuid4()),
                json.dumps({"outcome": "ok"}),
                bytes(32),
            )
    finally:
        await connection.close()


@pytest.fixture
def chain(database: BatonDatabase) -> str:
    """A chain of its own with one entry at seq 1."""
    identifier = str(uuid.uuid4())
    asyncio.run(_insert_entry(database, identifier))
    return identifier


def test_the_server_is_postgresql_17(postgres: PostgresEndpoint) -> None:
    assert require_version(postgres) // 10000 == 17


def test_reads_a_native_superuser_url_with_an_encoded_password() -> None:
    endpoint = PostgresEndpoint.from_url("postgresql://postgres:p%40ss@127.0.0.1:5433/postgres")
    assert (endpoint.superuser, endpoint.password, endpoint.port) == ("postgres", "p@ss", 5433)


def test_the_server_role_is_the_app_role_without_superuser_rights(database: BatonDatabase) -> None:
    async def whoami() -> tuple[str, bool, bool]:
        connection = await asyncpg.connect(database.app_url.replace("+asyncpg", ""))
        try:
            row = await connection.fetchrow(
                "SELECT current_user AS name, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
            )
            assert row is not None
            return str(row["name"]), bool(row["rolsuper"]), bool(row["rolbypassrls"])
        finally:
            await connection.close()

    assert asyncio.run(whoami()) == ("baton_app", False, False)


def test_the_migrations_ran_as_the_owner_and_created_the_journal(database: BatonDatabase) -> None:
    owner = database.fetchval(
        "SELECT tableowner FROM pg_tables WHERE schemaname = 'baton' AND tablename = 'journal_heads'"
    )
    assert owner == "baton_owner"


def test_the_guard_refuses_a_plain_update_even_for_the_superuser(database: BatonDatabase, chain: str) -> None:
    with pytest.raises(asyncpg.PostgresError):
        database.execute("UPDATE baton.journal_entries SET payload = '{}'::jsonb WHERE chain_id = $1::uuid", chain)


def test_the_tamper_changes_exactly_the_named_entry(database: BatonDatabase, chain: str) -> None:
    database.alter_journal_payload(chain_id=chain, seq=1, key="outcome", value="error")
    payload = database.fetchval(
        "SELECT payload FROM baton.journal_entries WHERE chain_id = $1::uuid AND seq = 1", chain
    )
    assert payload == {"outcome": "error"}


def test_the_tamper_refuses_an_entry_that_does_not_exist(database: BatonDatabase, chain: str) -> None:
    with pytest.raises(AssertionError, match="exactly one journal entry"):
        database.alter_journal_payload(chain_id=chain, seq=99, key="outcome", value="error")


def test_prepared_databases_are_separate(postgres: PostgresEndpoint, chain: str, tmp_path: Path) -> None:
    other = BatonDatabase.prepare(postgres, environment=base_environment(), log=tmp_path / "m.log")
    try:
        assert other.fetchval("SELECT count(*) FROM baton.journal_entries WHERE chain_id = $1::uuid", chain) == 0
    finally:
        other.drop()
