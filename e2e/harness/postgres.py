"""PostgreSQL 17 for the suite, and a database prepared exactly as a deployment prepares it.

Two sources (ADR 0022, decision 12):

- **Testcontainers** on Linux and wherever Docker runs: the digest-pinned image of ``deploy/compose/compose.yaml``.
- **A native server** on the macOS and Windows runners, which have no Linux containers: the CI job installs
  PostgreSQL 17 with a SHA-pinned setup action and passes its superuser URL in ``BATON_E2E_POSTGRES_URL``. The
  cluster must be dedicated to the suite, because the installation creates cluster-wide roles.

Either way the suite checks that the server really is version 17, then prepares one fresh database the way the
Database engineer specified: the installation block of data-model.md "Roles and grants" as the superuser, the
migrations as ``baton_owner`` through pyfly's migration command, and the server connecting as ``baton_app``.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import uuid
from collections.abc import Coroutine, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import quote, unquote, urlsplit

import asyncpg

from e2e.harness import processes
from e2e.harness.errors import FeatureMissingError
from e2e.harness.paths import POSTGRES_INSTALLATION, SERVER_PACKAGE, compose_image

T = TypeVar("T")

NATIVE_URL_VARIABLE = "BATON_E2E_POSTGRES_URL"
REQUIRED_MAJOR = 17
MIGRATION_TIMEOUT_SECONDS = 300.0


@dataclass(frozen=True)
class PostgresEndpoint:
    """Where a PostgreSQL server listens, and its superuser."""

    host: str
    port: int
    superuser: str
    password: str
    admin_database: str

    @classmethod
    def from_url(cls, url: str) -> PostgresEndpoint:
        parts = urlsplit(url)
        if parts.scheme not in {"postgres", "postgresql"} or not parts.hostname or not parts.username:
            raise ValueError(f"{NATIVE_URL_VARIABLE} must be postgresql://superuser:password@host:port/database")
        return cls(
            host=parts.hostname,
            port=parts.port or 5432,
            superuser=unquote(parts.username),
            password=unquote(parts.password or ""),
            admin_database=parts.path.lstrip("/") or "postgres",
        )

    def dsn(self, *, database: str, user: str | None = None, password: str | None = None, driver: str = "") -> str:
        """A libpq-style URL; ``driver="asyncpg"`` gives the ``postgresql+asyncpg://`` form pyfly expects."""
        scheme = f"postgresql+{driver}" if driver else "postgresql"
        login = quote(user or self.superuser, safe="")
        secret = quote(self.password if password is None else password, safe="")
        return f"{scheme}://{login}:{secret}@{self.host}:{self.port}/{quote(database, safe='')}"


def _run(coroutine: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coroutine)


async def _server_version(endpoint: PostgresEndpoint) -> int:
    connection = await asyncpg.connect(endpoint.dsn(database=endpoint.admin_database))
    try:
        return int(await connection.fetchval("SHOW server_version_num"))
    finally:
        await connection.close()


def require_version(endpoint: PostgresEndpoint) -> int:
    """The server's ``server_version_num``; refuses anything but PostgreSQL 17 (R20.1, AC-81)."""
    version = _run(_server_version(endpoint))
    if version // 10000 != REQUIRED_MAJOR:
        raise RuntimeError(f"the suite needs PostgreSQL {REQUIRED_MAJOR}, the server is {version}")
    return version


@contextmanager
def postgres_17() -> Iterator[PostgresEndpoint]:
    """A running PostgreSQL 17: the native server named by ``BATON_E2E_POSTGRES_URL``, else a container."""
    native = os.environ.get(NATIVE_URL_VARIABLE)
    if native:
        endpoint = PostgresEndpoint.from_url(native)
        require_version(endpoint)
        yield endpoint
        return

    from testcontainers.community.postgres import PostgresContainer

    password = secrets.token_hex(16)
    container = PostgresContainer(
        compose_image("postgres"), username="postgres", password=password, dbname="postgres", driver=None
    )
    # The same cluster settings as deploy/compose/compose.yaml.
    container.with_env("POSTGRES_INITDB_ARGS", "--encoding=UTF8 --locale=C.UTF-8")
    with container:
        endpoint = PostgresEndpoint(
            host=container.get_container_host_ip(),
            port=int(container.get_exposed_port(5432)),
            superuser="postgres",
            password=password,
            admin_database="postgres",
        )
        require_version(endpoint)
        yield endpoint


class Database:
    """One database on an endpoint, with superuser access for the observations a scenario makes from outside."""

    def __init__(self, endpoint: PostgresEndpoint, name: str) -> None:
        self.endpoint = endpoint
        self.name = name

    @classmethod
    def create(cls, endpoint: PostgresEndpoint, *, prefix: str = "baton_e2e") -> Database:
        name = f"{prefix}_{secrets.token_hex(6)}"
        _run(
            _execute(
                endpoint, endpoint.admin_database, f"CREATE DATABASE \"{name}\" TEMPLATE template0 ENCODING 'UTF8'"
            )
        )
        return cls(endpoint, name)

    def drop(self) -> None:
        _run(
            _execute(self.endpoint, self.endpoint.admin_database, f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')
        )

    def execute(self, sql: str, *arguments: object) -> str:
        """Run one statement (or, without arguments, a script) as the superuser."""
        return _run(_execute(self.endpoint, self.name, sql, *arguments))

    def fetch(self, sql: str, *arguments: object) -> list[dict[str, Any]]:
        """Rows as dictionaries, read as the superuser (which bypasses row-level security)."""
        return _run(_fetch(self.endpoint, self.name, sql, arguments))

    def fetchval(self, sql: str, *arguments: object) -> Any:
        rows = self.fetch(sql, *arguments)
        return next(iter(rows[0].values())) if rows else None

    def set_login_password(self, role: str, password: str) -> None:
        """``ALTER ROLE ... LOGIN PASSWORD``, which takes no bind parameters: the server quotes the role as an
        identifier and the password as a literal (``format`` with ``%I`` and ``%L``), so no value is pasted into SQL."""
        statement = self.fetchval(
            "SELECT format('ALTER ROLE %I LOGIN PASSWORD %L', $1::text, $2::text)", role, password
        )
        self.execute(str(statement))


async def _execute(endpoint: PostgresEndpoint, database: str, sql: str, *arguments: object) -> str:
    connection = await asyncpg.connect(endpoint.dsn(database=database))
    try:
        status: str = await connection.execute(sql, *arguments)
        return status
    finally:
        await connection.close()


async def _fetch(
    endpoint: PostgresEndpoint, database: str, sql: str, arguments: Sequence[object]
) -> list[dict[str, Any]]:
    connection = await asyncpg.connect(endpoint.dsn(database=database))
    try:
        await connection.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        return [dict(record) for record in await connection.fetch(sql, *arguments)]
    finally:
        await connection.close()


@cache
def login_passwords(endpoint: PostgresEndpoint) -> tuple[str, str]:
    """The passwords of ``baton_owner`` and ``baton_app``, generated once per cluster and run.

    The two roles belong to the cluster, not to one database: a fresh pair for each prepared database would lock out
    the server already connected to an earlier one (its replicas, its bootstrap, a new pooled connection).
    """
    return secrets.token_hex(24), secrets.token_hex(24)


class BatonDatabase(Database):
    """A database prepared for the server: installed, migrated, with login credentials for its two login roles."""

    def __init__(self, endpoint: PostgresEndpoint, name: str) -> None:
        super().__init__(endpoint, name)
        self.owner_password, self.app_password = login_passwords(endpoint)

    @classmethod
    def prepare(cls, endpoint: PostgresEndpoint, *, environment: Mapping[str, str], log: Path) -> BatonDatabase:
        plain = Database.create(endpoint)
        database = cls(endpoint, plain.name)
        try:
            database.install()
            database.migrate(environment=environment, log=log)
        except BaseException:
            database.drop()
            raise
        return database

    @property
    def app_url(self) -> str:
        """What the server connects with: ``baton_app``, the runtime role (no TRUNCATE, no journal UPDATE)."""
        return self.endpoint.dsn(database=self.name, user="baton_app", password=self.app_password, driver="asyncpg")

    @property
    def owner_url(self) -> str:
        """What migrations run as: ``baton_owner``, never the app role."""
        return self.endpoint.dsn(database=self.name, user="baton_owner", password=self.owner_password, driver="asyncpg")

    def install(self) -> None:
        if not POSTGRES_INSTALLATION.is_file():
            raise FeatureMissingError(
                f"{POSTGRES_INSTALLATION.relative_to(POSTGRES_INSTALLATION.parents[2])} is not built yet"
            )
        self.execute(POSTGRES_INSTALLATION.read_text(encoding="utf-8"))
        self.set_login_password("baton_owner", self.owner_password)
        self.set_login_password("baton_app", self.app_password)

    def migrate(self, *, environment: Mapping[str, str], log: Path) -> None:
        if not (SERVER_PACKAGE / "alembic.ini").is_file():
            raise FeatureMissingError("packages/server/alembic.ini: the server's migrations are not built yet")
        completed = processes.run(
            [processes.uv(), "run", "--frozen", "--no-sync", "alembic", "upgrade", "head"],
            cwd=SERVER_PACKAGE,
            env={**environment, "PYFLY_DATA_RELATIONAL_URL": self.owner_url},
            timeout=MIGRATION_TIMEOUT_SECONDS,
        )
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_bytes(completed.stdout + completed.stderr)
        if completed.timed_out or completed.returncode != 0:
            raise RuntimeError(f"migrations failed (exit {completed.returncode}); see {log}")

    def alter_journal_payload(self, *, chain_id: str, seq: int, key: str, value: object) -> None:
        """Change one journal entry's payload behind the server's back, as an operator with database access could.

        The append-only guard triggers stop every role, the owner included; the superuser turns them off for its own
        session with ``session_replication_role = replica`` and bypasses row-level security (Database engineer).
        """
        update = (
            "UPDATE baton.journal_entries SET payload = jsonb_set(payload, ARRAY[$3::text], $4::jsonb) "
            "WHERE chain_id = $1::uuid AND seq = $2"
        )
        _run(_tamper(self.endpoint, self.name, update, chain_id, seq, key, json.dumps(value)))

    def age_console_sign_in(self, member_id: uuid.UUID, minutes: int) -> None:
        """Move the sign-in time of the member's newest live console session ``minutes`` into the past, as if they
        signed in that long ago: a privileged write then needs a fresh sign-in (C-BE-08). A negative ``minutes``
        undoes it. The server caches a principal for 2 seconds, so the change shows after that."""
        update = (
            "UPDATE baton.console_sessions SET auth_time = auth_time - make_interval(mins => $2) "
            "WHERE id = (SELECT id FROM baton.console_sessions WHERE member_id = $1 AND ended_at IS NULL "
            "ORDER BY created_at DESC LIMIT 1)"
        )
        self.change_by_hand(update, member_id, minutes)

    def change_by_hand(self, update: str, *arguments: object) -> None:
        """Change one state row behind the server's back, with no trigger, so no history row, entry or position: an
        operator's script that the journal never hears of (``baton verify state`` must find it). It must change
        exactly one row."""
        _run(_tamper(self.endpoint, self.name, update, *arguments))


async def _tamper(endpoint: PostgresEndpoint, database: str, update: str, *arguments: object) -> None:
    connection = await asyncpg.connect(endpoint.dsn(database=database))
    try:
        async with connection.transaction():
            await connection.execute("SET LOCAL session_replication_role = replica")
            status = await connection.execute(update, *arguments)
            if status != "UPDATE 1":
                raise AssertionError(f"the tamper must change exactly one journal entry, it did {status!r}")
    finally:
        await connection.close()
