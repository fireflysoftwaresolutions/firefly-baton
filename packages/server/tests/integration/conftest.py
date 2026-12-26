"""PostgreSQL 17 for the integration suite, prepared exactly as a deployment prepares it.

The database is installed with deploy/postgres/install.sql as the superuser and migrated with ``alembic upgrade
head`` as ``baton_owner``; tests then connect as the role they exercise (``baton_app`` for the server, never the
superuser, which bypasses row-level security). PostgreSQL runs as the digest-pinned image of
deploy/compose/compose.yaml in Testcontainers, or, where Linux containers are not available, as the native server
named by ``BATON_TEST_POSTGRES_URL`` (a superuser URL of a cluster dedicated to the suite: the installation creates
cluster-wide roles).
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import os
import secrets
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import asyncpg
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
SERVER_PACKAGE = REPO_ROOT / "packages" / "server"
INSTALLATION = REPO_ROOT / "deploy" / "postgres" / "install.sql"
COMPOSE_FILE = REPO_ROOT / "deploy" / "compose" / "compose.yaml"
NATIVE_URL_VARIABLE = "BATON_TEST_POSTGRES_URL"
LOGIN_ROLES = ("baton_owner", "baton_app", "baton_readonly")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "nfr6: query plans on a data set at the v1 scale of NFR-6 (minutes to generate; BATON_NFR6=1)"
    )


@dataclasses.dataclass(frozen=True)
class Cluster:
    """A PostgreSQL 17 server and its superuser; the login roles share one password per run."""

    host: str
    port: int
    superuser: str
    superuser_password: str
    role_password: str

    def dsn(self, database: str, role: str | None = None, *, driver: str = "") -> str:
        scheme = f"postgresql+{driver}" if driver else "postgresql"
        user = role or self.superuser
        password = self.superuser_password if role is None else self.role_password
        return f"{scheme}://{quote(user, safe='')}:{quote(password, safe='')}@{self.host}:{self.port}/{database}"


def compose_image(service: str) -> str:
    document: dict[str, Any] = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))
    image = document["services"][service]["image"]
    assert isinstance(image, str), f"{service} has no image"
    assert "@sha256:" in image, f"{service} must be pinned by digest"
    return image


async def _superuser_script(cluster: Cluster, database: str, sql: str) -> None:
    connection = await asyncpg.connect(cluster.dsn(database))
    try:
        await connection.execute(sql)
    finally:
        await connection.close()


@pytest.fixture(scope="session")
def cluster() -> Iterator[Cluster]:
    role_password = secrets.token_hex(24)
    native = os.environ.get(NATIVE_URL_VARIABLE)
    if native:
        parts = urlsplit(native)
        assert parts.hostname, f"{NATIVE_URL_VARIABLE} must name the host"
        assert parts.username, f"{NATIVE_URL_VARIABLE} must name the superuser"
        yield Cluster(
            parts.hostname, parts.port or 5432, unquote(parts.username), unquote(parts.password or ""), role_password
        )
        return

    from testcontainers.community.postgres import PostgresContainer

    password = secrets.token_hex(16)
    container = PostgresContainer(
        compose_image("postgres"), username="postgres", password=password, dbname="postgres", driver=None
    )
    container.with_env("POSTGRES_INITDB_ARGS", "--encoding=UTF8 --locale=C.UTF-8")
    container.with_command("postgres -c deadlock_timeout=200ms -c max_connections=200")
    with container:
        yield Cluster(
            container.get_container_host_ip(),
            int(container.get_exposed_port(5432)),
            "postgres",
            password,
            role_password,
        )


@dataclasses.dataclass
class BatonDatabase:
    """One installed and migrated database, and ways to reach it as each role."""

    cluster: Cluster
    name: str

    def url(self, role: str | None = None, *, driver: str = "") -> str:
        return self.cluster.dsn(self.name, role, driver=driver)

    @contextlib.asynccontextmanager
    async def connect(self, role: str | None = None) -> AsyncIterator[asyncpg.Connection]:
        """A connection as ``role`` (the superuser when None)."""
        connection = await asyncpg.connect(self.url(role))
        try:
            yield connection
        finally:
            await connection.close()

    @contextlib.asynccontextmanager
    async def transaction(
        self,
        role: str,
        org_id: uuid.UUID | None = None,
        *,
        member_id: uuid.UUID | None = None,
        journaled: bool = True,
    ) -> AsyncIterator[asyncpg.Connection]:
        """A transaction as ``role`` with ``baton.org_id`` set as the unit of work sets it (or left unset).

        A transaction of an organization that wrote state ends as a command does: with its journal entry and its
        journal position (:func:`journal_unit`), unless it has them already or ``journaled`` is false.
        """
        async with self.connect(role) as connection, connection.transaction():
            if org_id is not None:
                await connection.execute(
                    "SELECT set_config('baton.org_id', $1, true), set_config('baton.member_id', $2, true)",
                    str(org_id),
                    "" if member_id is None else str(member_id),
                )
            yield connection
            if org_id is not None and journaled:
                await journal_unit(connection, org_id)

    def run(self, coroutine: Any) -> Any:
        return asyncio.run(coroutine)


UNPOSITIONED_WRITE = (
    "SELECT txid_current_if_assigned() IS NOT NULL AND nullif(current_setting('baton.position', true), '') IS NULL"
)
UNIT_JOURNALED = (
    "SELECT EXISTS (SELECT 1 FROM baton.journal_entries e WHERE e.org_id = $1 AND e.txn_id = baton.baton_txn() "
    "AND e.recorded_at = now())"
)
FIXTURE_CHAIN = (
    "INSERT INTO baton.journal_chains (org_id, id, kind) VALUES ($1, $2, 'organization') "
    "ON CONFLICT (org_id) WHERE kind = 'organization' DO NOTHING"
)
FIXTURE_ENTRY = (
    "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, "
    "trust, payload, prev_hash, hash) VALUES ($1, $2, $3, now(), $4, 'fixture.state_written', 'organization', "
    "$7, 'system', '{}'::jsonb, $5, $6)"
)


async def fixture_entry(connection: Any, org_id: uuid.UUID) -> bool:
    """Give a transaction that wrote state without a journal entry the entry a command would have appended: one
    fixture entry in the organization's chain. True when the transaction now needs its position (it wrote state);
    False when it wrote nothing, has its position already, or failed inside the block (as a test expected)."""
    try:
        if not await connection.fetchval(UNPOSITIONED_WRITE):
            return False
    except asyncpg.InFailedSQLTransactionError:
        return False
    await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org_id))
    if await connection.fetchval(UNIT_JOURNALED, org_id):  # the test appended its own entries
        return True
    await connection.execute(FIXTURE_CHAIN, org_id, uuid.uuid4())
    chain_id = await connection.fetchval(
        "SELECT id FROM baton.journal_chains WHERE org_id = $1 AND kind = 'organization'", org_id
    )
    head = await connection.fetchrow("SELECT seq, hash FROM baton.baton_journal_lock_head($1)", chain_id)
    assert head is not None, "the organization's chain has a head"
    seq = int(head["seq"]) + 1
    entry_hash = hashlib.sha256(f"fixture:{org_id}:{seq}".encode()).digest()
    await connection.execute(FIXTURE_ENTRY, org_id, chain_id, seq, uuid.uuid4(), head["hash"], entry_hash, str(org_id))
    return True


async def journal_unit(connection: asyncpg.Connection, org_id: uuid.UUID) -> int | None:
    """End a transaction that wrote state as a command ends: its journal entry (:func:`fixture_entry`), then
    ``baton_commit_position()`` (ADR 0036). Fixtures write rows directly, where the server's commands append their
    own entries; without this every such commit fails with BT004. The position, or None when none was needed."""
    if not await fixture_entry(connection, org_id):
        return None
    return int(await connection.fetchval("SELECT baton.baton_commit_position()") or 0)


def prepare_database(cluster: Cluster, prefix: str, revision: str = "head") -> BatonDatabase:
    """Create, install and migrate a database as a deployment does (to ``revision``, head by default)."""
    name = f"{prefix}_{secrets.token_hex(5)}"
    asyncio.run(
        _superuser_script(cluster, "postgres", f"CREATE DATABASE \"{name}\" TEMPLATE template0 ENCODING 'UTF8'")
    )
    asyncio.run(_superuser_script(cluster, name, INSTALLATION.read_text(encoding="utf-8")))
    passwords = "; ".join(f"ALTER ROLE {role} PASSWORD '{cluster.role_password}'" for role in LOGIN_ROLES)
    asyncio.run(_superuser_script(cluster, name, passwords))
    database = BatonDatabase(cluster, name)
    migrate(database, revision)
    return database


DATABASE_GRANTS = """
REVOKE ALL ON DATABASE "{name}" FROM PUBLIC;
GRANT CONNECT ON DATABASE "{name}" TO baton_owner, baton_app, baton_readonly;
"""
"""What install.sql grants on the database itself: a copy takes the template's schemas and rows, not these."""


def clone_database(cluster: Cluster, template: BatonDatabase, prefix: str) -> BatonDatabase:
    """A new database as ``template`` is, copied by PostgreSQL in about a second instead of migrated again."""
    name = f"{prefix}_{secrets.token_hex(5)}"
    create = f'CREATE DATABASE "{name}" TEMPLATE "{template.name}" ENCODING \'UTF8\''
    asyncio.run(_superuser_script(cluster, "postgres", create))
    asyncio.run(_superuser_script(cluster, name, DATABASE_GRANTS.format(name=name)))
    return BatonDatabase(cluster, name)


def drop_database(cluster: Cluster, database: BatonDatabase) -> None:
    asyncio.run(_superuser_script(cluster, "postgres", f'DROP DATABASE IF EXISTS "{database.name}" WITH (FORCE)'))


def migrate(
    database: BatonDatabase, revision: str = "head", *, arguments: tuple[str, ...] = ()
) -> subprocess.CompletedProcess[str]:
    """``alembic upgrade head`` from packages/server as baton_owner: the command a deployment's migration job runs
    (``revision`` stops at an earlier one, for a test that writes the rows a past release left behind; ``arguments``
    are ``-x`` values a revision reads, such as ``backfill_batch=1``)."""
    extra = [item for argument in arguments for item in ("-x", argument)]
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", *extra, "upgrade", revision],
        cwd=SERVER_PACKAGE,
        env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return completed


@pytest.fixture(scope="session")
def database_factory(cluster: Cluster) -> Iterator[Callable[..., BatonDatabase]]:
    """A new installed and migrated database, for tests that need one of their own (data sets, races). The first
    database at a revision is installed and migrated once, as a template nobody connects to; every database at that
    revision is a copy of it, so a test file never pays for the migrations. Every database the session made is
    dropped when it ends, so a long-lived cluster (``BATON_TEST_POSTGRES_URL``) does not fill up run after run."""
    made: list[BatonDatabase] = []
    templates: dict[str, BatonDatabase] = {}

    def make(prefix: str, revision: str = "head") -> BatonDatabase:
        if revision not in templates:
            templates[revision] = prepare_database(cluster, f"baton_template_{revision}", revision)
            made.append(templates[revision])
        database = clone_database(cluster, templates[revision], prefix)
        made.append(database)
        return database

    yield make
    for database in reversed(made):
        drop_database(cluster, database)


@pytest.fixture(scope="module")
def baton(cluster: Cluster, database_factory: Callable[..., BatonDatabase]) -> Iterator[BatonDatabase]:
    """The test file's shared database, a fresh copy of the migrated template. Tests write only rows of organizations
    they create, so they never collide; a file of its own keeps the organizations of earlier files out of what a
    server it starts loads for every organization (the built-in documents), which grew with the suite."""
    database = database_factory("baton_it")
    yield database
    drop_database(cluster, database)


@dataclasses.dataclass(frozen=True)
class Organization:
    """A minimal organization: one team, member, agent, device, source and project, created as baton_app."""

    id: uuid.UUID
    slug: str
    team_id: uuid.UUID
    member_id: uuid.UUID
    agent_id: uuid.UUID
    device_id: uuid.UUID
    source_id: uuid.UUID
    project_id: uuid.UUID


async def create_organization(database: BatonDatabase) -> Organization:
    org = Organization(
        id=uuid.uuid4(),
        slug=f"org-{secrets.token_hex(6)}",
        team_id=uuid.uuid4(),
        member_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        device_id=uuid.uuid4(),
        source_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
    )
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO organizations (id, slug, name, default_team_id) VALUES ($1, $2, 'Test organization', $3)",
            org.id,
            org.slug,
            org.team_id,
        )
        await connection.execute("INSERT INTO teams (org_id, id, name) VALUES ($1, $2, 'Core')", org.id, org.team_id)
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'admin', 'Ana', $3)",
            org.id,
            org.member_id,
            f"ana@{org.slug}.test",
        )
        await connection.execute(
            "INSERT INTO devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', 'ana-mbp', 'macos')",
            org.id,
            org.device_id,
            org.member_id,
        )
        # Claude Code on ana-mbp (R46.9): her sessions there are this agent's. A database a revision test left
        # before 0056 has no agents.device_id, and its agent names no device.
        named = await connection.fetchval(
            "SELECT EXISTS (SELECT FROM pg_attribute WHERE attrelid = 'baton.agents'::regclass "
            "AND attname = 'device_id' AND NOT attisdropped)"
        )
        if named:
            await connection.execute(
                "INSERT INTO agents (org_id, id, member_id, host_kind, device_id) "
                "VALUES ($1, $2, $3, 'claude-code', $4)",
                org.id,
                org.agent_id,
                org.member_id,
                org.device_id,
            )
        else:
            await connection.execute(
                "INSERT INTO agents (org_id, id, member_id, host_kind) VALUES ($1, $2, $3, 'claude-code')",
                org.id,
                org.agent_id,
                org.member_id,
            )
        await connection.execute(
            "INSERT INTO sources (org_id, id, kind, normalized_url, display_url) VALUES ($1, $2, 'git', $3, $3)",
            org.id,
            org.source_id,
            f"github.com/{org.slug}/repo",
        )
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Repo', $4)",
            org.id,
            org.project_id,
            f"{org.slug}/repo",
            org.team_id,
        )
    return org


@pytest.fixture(scope="session")
def make_organization() -> Callable[[BatonDatabase], Any]:
    """``await make_organization(database)``: a new minimal organization in ``database``."""
    return create_organization


@pytest.fixture
async def organization(baton: BatonDatabase) -> Organization:
    return await create_organization(baton)


@pytest.fixture
async def other_organization(baton: BatonDatabase) -> Organization:
    return await create_organization(baton)
