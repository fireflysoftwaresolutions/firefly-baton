"""What the revisions share: running a SQL script on the migration's connection, and the table conventions.

Every revision is SQL. ``execute`` sends a whole script through asyncpg's simple query protocol, so dollar-quoted
function bodies need no splitting, inside the transaction pyfly's migration connection holds. The convention
helpers return SQL for the rules of docs/architecture/data-model.md that every tenant table follows. A revision
that was applied anywhere is never edited, and neither is a helper it calls in a way that changes its output: add a
new helper instead. :class:`ConcurrentIndex` and :class:`Validation` are what a revision declares for env.py's step
after the commit: indexes built concurrently and constraints validated without a lock that stops writes (D91).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from alembic import op

SEARCH_PATH = "SET LOCAL search_path = baton, extensions, pg_catalog, pg_temp;\n"
"""Every script runs with the owner's path, whatever the login's configuration says."""

TENANT_PREDICATE = "nullif(current_setting('baton.org_id', true), '')::uuid"
"""The organization the transaction set; null (no row matches) when the setting is unset or empty."""


def execute(script: str) -> None:
    """Run ``script`` (several statements) in the migration's transaction."""
    bind = op.get_bind()
    # The first statement through SQLAlchemy begins the driver's transaction; a script sent before it would commit
    # on its own.
    bind.exec_driver_sql("SELECT 1")
    adapted = bind.connection.dbapi_connection
    if adapted is None:
        raise RuntimeError("the migration connection has no driver connection")
    driver = adapted.driver_connection
    if not driver.is_in_transaction():
        raise RuntimeError("migrations must run inside a transaction")
    adapted.run_async(lambda connection: connection.execute(SEARCH_PATH + script))


def forward_only() -> None:
    """Refuse a downgrade: migrations only go forward; a mistake is fixed by a new revision."""
    raise RuntimeError("firefly baton migrations are forward only: write a new revision that undoes the change")


def tenant_tables(tables: Iterable[str], *, key: str = "org_id") -> str:
    """Row-level security for tenant tables: enabled, forced (the owner obeys it too) and one tenant policy."""
    statements = []
    for table in tables:
        statements.append(
            f"ALTER TABLE baton.{table} ENABLE ROW LEVEL SECURITY;\n"
            f"ALTER TABLE baton.{table} FORCE ROW LEVEL SECURITY;\n"
            f"CREATE POLICY tenant_isolation ON baton.{table}\n"
            f"  USING ({key} = {TENANT_PREDICATE})\n"
            f"  WITH CHECK ({key} = {TENANT_PREDICATE});\n"
        )
    return "".join(statements)


def app_grants(tables: Iterable[str], privileges: str = "SELECT, INSERT, UPDATE, DELETE") -> str:
    """The runtime role's privileges on state tables, and SELECT for the read-only role."""
    names = ", ".join(f"baton.{table}" for table in tables)
    return f"GRANT {privileges} ON {names} TO baton_app;\nGRANT SELECT ON {names} TO baton_readonly;\n"


def lookup_policies(role: str, policy: str, tables: Iterable[str]) -> str:
    """A ``SELECT``-only policy of ``true`` for a function-owning role (``baton_resolver`` or ``baton_search``)."""
    return "".join(
        f"CREATE POLICY {policy} ON baton.{table} FOR SELECT TO {role} USING (true);\n"
        f"GRANT SELECT ON baton.{table} TO {role};\n"
        for table in tables
    )


def foreign_keys(table: str, references: Iterable[tuple[str, str]], *, deferred: bool = False) -> str:
    """Composite in-tenant foreign keys of ``table``: ``(org_id, column) REFERENCES target (org_id, id)``.

    ``references`` holds ``(column, target)`` pairs; the constraint is named ``<table>_<column>_fk``. ``deferred``
    makes them ``DEFERRABLE INITIALLY DEFERRED``, for rows written later in the same transaction.
    """
    timing = " DEFERRABLE INITIALLY DEFERRED" if deferred else ""
    return "".join(
        f"ALTER TABLE baton.{table} ADD CONSTRAINT {table}_{column}_fk\n"
        f"  FOREIGN KEY (org_id, {column}) REFERENCES baton.{target} (org_id, id){timing};\n"
        for column, target in references
    )


@dataclass(frozen=True, slots=True)
class ConcurrentIndex:
    """An index a revision declares in its ``CONCURRENT_INDEXES``: built after the revisions commit, by env.py, with
    ``CREATE INDEX CONCURRENTLY`` (decision D91), so writes to the table go on while it builds.

    ``columns`` is the index's column list as written after the table name (``(org_id, txn_id)``, ``USING gin
    (path_key gin_trgm_ops)``); ``where`` its partial predicate. A partitioned table gets the index on the parent
    only, then one concurrent build per partition, attached to it, so the parent's index is valid once every
    partition has its own; partitions created later get theirs when they are attached.
    """

    name: str
    table: str
    columns: str
    where: str | None = None
    unique: bool = False
    drops: tuple[str, ...] = ()
    """Indexes this one replaces, dropped concurrently once it is valid."""

    def create(self, table: str, name: str, *, concurrently: bool, only: bool = False) -> str:
        unique = "UNIQUE " if self.unique else ""
        how = "CONCURRENTLY " if concurrently else ""
        on = "ONLY " if only else ""
        where = f" WHERE {self.where}" if self.where else ""
        return f"CREATE {unique}INDEX {how}{name} ON {on}baton.{table} {self.columns}{where}"


def partition_index_name(index: str, parent: str, partition: str) -> str:
    """``<index><partition suffix>`` (``journal_entries_txn_ix_y2027m01``), hashed down to 63 bytes when longer."""
    suffix = partition[len(parent) :] if partition.startswith(parent) else "_" + partition
    name = index + suffix
    if len(name.encode()) <= 63:
        return name
    digest = hashlib.sha256(name.encode()).hexdigest()[:8]
    return f"{name[: 63 - 9]}_{digest}"


async def _index_state(connection: Any, name: str) -> bool | None:
    """True when ``baton.<name>`` is a valid index, False when it exists but is invalid, None when it is missing."""
    return await connection.fetchval(
        "SELECT i.indisvalid FROM pg_catalog.pg_index i WHERE i.indexrelid = to_regclass($1)", f"baton.{name}"
    )


async def _build(connection: Any, index: ConcurrentIndex, table: str, name: str) -> None:
    state = await _index_state(connection, name)
    if state is True:
        return
    if state is False:  # a build that was interrupted leaves an invalid index behind: drop it and start over
        await connection.execute(f"DROP INDEX CONCURRENTLY baton.{name}")
    await connection.execute(index.create(table, name, concurrently=True))


async def build_concurrent_index(connection: Any, index: ConcurrentIndex) -> None:
    """Build ``index`` on an asyncpg connection outside any transaction; a valid index is left as it is."""
    await _build_index(connection, index)
    for replaced in index.drops:
        await connection.execute(f"DROP INDEX CONCURRENTLY IF EXISTS baton.{replaced}")


async def _build_index(connection: Any, index: ConcurrentIndex) -> None:
    kind = await connection.fetchval(
        "SELECT c.relkind::text FROM pg_catalog.pg_class c WHERE c.oid = to_regclass($1)", f"baton.{index.table}"
    )
    if kind is None:
        raise RuntimeError(f"baton.{index.table} does not exist: index {index.name} cannot be built")
    if kind != "p":
        await _build(connection, index, index.table, index.name)
        return
    if await _index_state(connection, index.name) is True:
        return
    if await _index_state(connection, index.name) is None:
        await connection.execute(index.create(index.table, index.name, concurrently=False, only=True))
    partitions = await connection.fetch(
        """
        SELECT child.relname AS partition,
               EXISTS (SELECT 1 FROM pg_catalog.pg_inherits ii
                         JOIN pg_catalog.pg_index pi ON pi.indexrelid = ii.inhrelid
                        WHERE ii.inhparent = to_regclass($2) AND pi.indrelid = child.oid) AS attached
          FROM pg_catalog.pg_inherits i JOIN pg_catalog.pg_class child ON child.oid = i.inhrelid
         WHERE i.inhparent = to_regclass($1)
         ORDER BY child.relname
        """,
        f"baton.{index.table}",
        f"baton.{index.name}",
    )
    for row in partitions:
        if row["attached"]:
            continue
        name = partition_index_name(index.name, index.table, row["partition"])
        await _build(connection, index, row["partition"], name)
        await connection.execute(f"ALTER INDEX baton.{index.name} ATTACH PARTITION baton.{name}")


@dataclass(frozen=True, slots=True)
class Validation:
    """A constraint a revision adds ``NOT VALID`` (checked for new rows at once, with a brief lock and no scan) and
    declares in its ``VALIDATIONS``: env.py validates it after the revisions commit, scanning under ``SHARE UPDATE
    EXCLUSIVE``, so reads and writes of the table go on meanwhile."""

    table: str
    constraint: str


async def validate_constraint(connection: Any, validation: Validation) -> None:
    """``VALIDATE CONSTRAINT`` outside any transaction, unless the constraint is valid already."""
    valid = await connection.fetchval(
        "SELECT c.convalidated FROM pg_catalog.pg_constraint c WHERE c.conrelid = to_regclass($1) AND c.conname = $2",
        f"baton.{validation.table}",
        validation.constraint,
    )
    if valid is None:
        raise RuntimeError(f"baton.{validation.table} has no constraint {validation.constraint}")
    if not valid:
        await connection.execute(f"ALTER TABLE baton.{validation.table} VALIDATE CONSTRAINT {validation.constraint}")
