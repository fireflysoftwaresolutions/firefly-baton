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
import re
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
    # The script is a revision's own DDL constant, run as baton_owner at deployment: never request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    adapted.run_async(lambda connection: connection.execute(SEARCH_PATH + script))


def execute_outside_transaction(statement: str) -> None:
    """Run one ``statement`` (a ``CALL`` of a procedure that commits its batches) on the migration's connection
    outside any transaction: inside ``op.get_context().autocommit_block()``, alone in its message, since PostgreSQL
    runs several statements of one message as one transaction."""
    bind = op.get_bind()
    adapted = bind.connection.dbapi_connection
    if adapted is None:
        raise RuntimeError("the migration connection has no driver connection")
    driver = adapted.driver_connection
    if driver.is_in_transaction():
        raise RuntimeError("a statement that commits its own batches runs outside the revision's transaction")
    adapted.run_async(lambda connection: connection.execute(statement))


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
class Column:
    """A column a revision adds to a tracked table: its type, and what only the state table carries (``NOT NULL``,
    its default, its checks). The history table gets the type alone: an old version never had the column, so it is
    null there, and a copy must never be refused by a constraint the state table adds later."""

    name: str
    type: str
    constraints: str = ""


def tracked_columns(table: str, columns: Iterable[Column]) -> str:
    """Add ``columns`` to the tracked ``table`` and to ``<table>_history``, so the trigger that copies an ended
    version (``baton_history_copy``, which fills the history row by column name) keeps every column."""
    statements = []
    for column in columns:
        extra = f" {column.constraints}" if column.constraints else ""
        statements.append(f"ALTER TABLE baton.{table} ADD COLUMN {column.name} {column.type}{extra};\n")
        statements.append(f"ALTER TABLE baton.{table}_history ADD COLUMN {column.name} {column.type};\n")
    return "".join(statements)


_INLINE_CHECK = re.compile(r"^(?P<head>.*?)\s*CONSTRAINT\s+(?P<name>\w+)\s+CHECK\s*(?P<check>\(.*\))\s*$", re.DOTALL)


class ValidatedLater:
    """The constraints a revision adds to tables that hold rows already: each is added ``NOT VALID`` (new rows are
    checked at once, under a brief lock and without a scan) and kept in :attr:`validations`, which the revision
    declares in its ``VALIDATIONS``, so env.py validates it after the commit, scanning under ``SHARE UPDATE
    EXCLUSIVE`` while reads and writes go on. A new table needs none of this: it holds no rows to scan."""

    def __init__(self) -> None:
        self.validations: list[Validation] = []

    def check(self, table: str, name: str, expression: str) -> str:
        self.validations.append(Validation(table, name))
        return f"ALTER TABLE baton.{table} ADD CONSTRAINT {name} CHECK ({expression}) NOT VALID;\n"

    def _column(self, table: str, column: Column) -> tuple[str, str]:
        """The column's ``ADD COLUMN`` without its check, and the check as a constraint of its own."""
        found = _INLINE_CHECK.match(column.constraints)
        if found is None:
            extra = f" {column.constraints}" if column.constraints else ""
            return f"ALTER TABLE baton.{table} ADD COLUMN {column.name} {column.type}{extra};\n", ""
        head = f" {found['head']}" if found["head"] else ""
        added = f"ALTER TABLE baton.{table} ADD COLUMN {column.name} {column.type}{head};\n"
        return added, self.check(table, found["name"], found["check"][1:-1])

    def columns(self, table: str, columns: Iterable[Column]) -> str:
        """:func:`tracked_columns` with each column's ``CONSTRAINT … CHECK`` added ``NOT VALID`` after it (``NOT
        NULL`` with a constant default stays inline: it scans nothing)."""
        statements = []
        for column in columns:
            added, checked = self._column(table, column)
            statements.append(added)
            statements.append(f"ALTER TABLE baton.{table}_history ADD COLUMN {column.name} {column.type};\n")
            statements.append(checked)
        return "".join(statements)

    def plain_columns(self, table: str, columns: Iterable[Column]) -> str:
        """The same for a table without history."""
        return "".join("".join(self._column(table, column)) for column in columns)

    def foreign_keys(self, table: str, references: Iterable[tuple[str, str]], *, deferred: bool = False) -> str:
        """:func:`foreign_keys`, each added ``NOT VALID`` and validated after the commit."""
        timing = " DEFERRABLE INITIALLY DEFERRED" if deferred else ""
        statements = []
        for column, target in references:
            name = f"{table}_{column}_fk"
            self.validations.append(Validation(table, name))
            statements.append(
                f"ALTER TABLE baton.{table} ADD CONSTRAINT {name}\n"
                f"  FOREIGN KEY (org_id, {column}) REFERENCES baton.{target} (org_id, id){timing} NOT VALID;\n"
            )
        return "".join(statements)

    def reference(self, table: str, name: str, columns: str, target: str, target_columns: str) -> str:
        """A foreign key of other columns, added ``NOT VALID`` and validated after the commit."""
        self.validations.append(Validation(table, name))
        return (
            f"ALTER TABLE baton.{table} ADD CONSTRAINT {name}\n"
            f"  FOREIGN KEY {columns} REFERENCES baton.{target} {target_columns} NOT VALID;\n"
        )


def tracked_tables(tables: Iterable[tuple[str, tuple[str, ...], tuple[str, ...]]]) -> str:
    """``baton_track_history(table, excluded, lists)`` for each new state table (revision 0027 has the helper), then
    the monthly partitions of the new history tables for this month and the next three, as the daily job keeps them:
    a history table without the current month's partition would refuse the first ended version."""

    def array(values: tuple[str, ...]) -> str:
        return "ARRAY[" + ", ".join(f"'{value}'" for value in values) + "]::text[]" if values else "'{}'::text[]"

    calls = "".join(
        f"SELECT baton.baton_track_history('{table}', {array(excluded)}, {array(lists)});\n"
        for table, excluded, lists in tables
    )
    return calls + "SELECT baton.baton_journal_ensure_partitions(3);\n" if calls else ""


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
        # The index name is written in a revision; an identifier cannot be a bound parameter.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        await connection.execute(  # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query
            f"DROP INDEX CONCURRENTLY baton.{name}"
        )
    await connection.execute(index.create(table, name, concurrently=True))


async def build_concurrent_index(connection: Any, index: ConcurrentIndex) -> None:
    """Build ``index`` on an asyncpg connection outside any transaction; a valid index is left as it is."""
    await _build_index(connection, index)
    for replaced in index.drops:
        # The replaced index names are written in the revision; an identifier cannot be a bound parameter.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        await connection.execute(  # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query
            f"DROP INDEX CONCURRENTLY IF EXISTS baton.{replaced}"
        )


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
        # The revision names the index; pg_catalog names the partitions baton created. Identifiers cannot be bound.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        await connection.execute(  # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query
            f"ALTER INDEX baton.{index.name} ATTACH PARTITION baton.{name}"
        )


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
        # The table and constraint names are written in the revision; an identifier cannot be a bound parameter.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        await connection.execute(  # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query
            f"ALTER TABLE baton.{validation.table} VALIDATE CONSTRAINT {validation.constraint}"
        )


_UUID7 = (
    "encode(set_bit(set_bit(overlay(uuid_send(gen_random_uuid()) placing "
    "substring(int8send((extract(epoch FROM clock_timestamp()) * 1000)::bigint) FROM 3) FROM 1 FOR 6), 52, 1), 53, 1), "
    "'hex')::uuid"
)

PLANS_AND_TEAMS_BACKFILL = r"""
-- No SET clause: a procedure with one cannot commit. Every name is qualified; the functions it calls set their own
-- path. Owned by baton_owner and callable by it only; session_user must be baton_owner for the backfill flag.
-- Replaced, not created: a run that failed after this revision's transaction committed left it behind.
CREATE OR REPLACE PROCEDURE baton.baton_backfill_plans_and_teams(p_batch integer)
  LANGUAGE plpgsql SECURITY INVOKER AS $backfill$
DECLARE
  o uuid;
  done integer;
  missing bigint;
  low integer;
  unranked uuid[];
  last_item uuid;
  last_member uuid;
  next_item uuid;
  next_member uuid;
  last_id uuid;
  next_id uuid;
  -- Rows whose version began before this were committed before the backfill started (no transaction runs longer
  -- than 30 seconds), so every step saw them; the previous version may write later rows while the backfill runs,
  -- and those are left for the contract revision's run, which repeats this backfill before its checks.
  existed_before timestamptz := clock_timestamp() - interval '30 seconds';
BEGIN
  IF p_batch IS NULL OR p_batch < 1 THEN
    RAISE EXCEPTION 'a backfill batch holds at least one row' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  FOR o IN SELECT baton.baton_organizations() LOOP
    -- 1. board ranks, in the order the item list had (read once, kept across the batches' commits)
    PERFORM set_config('baton.org_id', o::text, true);
    unranked := ARRAY(SELECT i.id FROM baton.work_items i WHERE i.org_id = o AND i.board_rank IS NULL
                       ORDER BY i.priority_rank, i.created_at, i.id);
    COMMIT;
    low := 0;
    WHILE low < coalesce(cardinality(unranked), 0) LOOP
      PERFORM set_config('baton.history_backfill', 'on', true);
      PERFORM set_config('baton.org_id', o::text, true);
      -- the ranking is materialized: as a join's inner side it would be rescanned, and nextval called again, per row
      WITH ranked AS MATERIALIZED (
        SELECT ordered.id, baton.baton_next_board_rank() AS rank
          FROM (SELECT u.id FROM unnest(unranked[low + 1 : low + p_batch]) WITH ORDINALITY AS u (id, n)
                 ORDER BY u.n) ordered)
      UPDATE baton.work_items w SET board_rank = ranked.rank
        FROM ranked
       WHERE w.org_id = o AND w.id = ranked.id AND w.board_rank IS NULL;
      COMMIT;
      low := low + p_batch;
    END LOOP;

    -- 2. watchers as informed people, by key
    last_item := '00000000-0000-0000-0000-000000000000';
    last_member := '00000000-0000-0000-0000-000000000000';
    LOOP
      PERFORM set_config('baton.history_backfill', 'on', true);
      PERFORM set_config('baton.org_id', o::text, true);
      next_item := NULL;
      SELECT b.item_id, b.member_id INTO next_item, next_member
        FROM (SELECT w.item_id, w.member_id FROM baton.watchers w
               WHERE w.org_id = o AND (w.item_id, w.member_id) > (last_item, last_member)
               ORDER BY w.item_id, w.member_id LIMIT p_batch) b
       ORDER BY b.item_id DESC, b.member_id DESC LIMIT 1;
      EXIT WHEN next_item IS NULL;
      INSERT INTO baton.work_item_roles (org_id, item_id, role, member_id, created_at, sys_from_txn, sys_from_at)
      SELECT w.org_id, w.item_id, 'informed', w.member_id, w.created_at, w.sys_from_txn, w.sys_from_at
        FROM baton.watchers w
       WHERE w.org_id = o AND (w.item_id, w.member_id) > (last_item, last_member)
         AND (w.item_id, w.member_id) <= (next_item, next_member)
      ON CONFLICT (org_id, item_id, role, holder_id) DO NOTHING;
      last_item := next_item;
      last_member := next_member;
      COMMIT;
    END LOOP;

    -- 3. to 5. a project's milestone text, plan owners and archived projects: a few rows per project
    PERFORM set_config('baton.history_backfill', 'on', true);
    PERFORM set_config('baton.org_id', o::text, true);
    INSERT INTO baton.milestones (org_id, id, project_id, name, sys_from_txn, sys_from_at)
    SELECT p.org_id, @UUID7@, p.id, left(normalize(btrim(p.milestone), NFC), 100), p.sys_from_txn, p.sys_from_at
      FROM baton.projects p
     WHERE p.org_id = o AND nullif(btrim(p.milestone), '') IS NOT NULL
    ON CONFLICT (org_id, project_id, name) DO NOTHING;
    UPDATE baton.plans p
       SET owner_member_id = coalesce(
             (SELECT r.member_id FROM baton.plan_revisions r
               WHERE r.org_id = o AND r.plan_id = p.id AND r.member_id IS NOT NULL
               ORDER BY r.version LIMIT 1),
             p.approved_by_member_id,
             (SELECT m.id FROM baton.members m
               WHERE m.org_id = o AND m.kind = 'person' AND m.status = 'active' AND m.org_role = 'admin'
               ORDER BY m.id LIMIT 1))
     WHERE p.org_id = o AND p.kind NOT IN ('adr', 'doc') AND p.owner_member_id IS NULL;
    UPDATE baton.projects p SET archived_from_status = 'active'
     WHERE p.org_id = o AND p.status = 'archived' AND p.archived_from_status IS NULL;
    COMMIT;

    -- 6. lessons' recording and import times, by id
    last_id := '00000000-0000-0000-0000-000000000000';
    LOOP
      PERFORM set_config('baton.history_backfill', 'on', true);
      PERFORM set_config('baton.org_id', o::text, true);
      next_id := NULL;
      SELECT b.id INTO next_id
        FROM (SELECT l.id FROM baton.lessons l
               WHERE l.org_id = o AND l.id > last_id AND l.imported_at IS NULL
                 AND (l.imported OR l.recorded_at <> l.created_at)
               ORDER BY l.id LIMIT p_batch) b
       ORDER BY b.id DESC LIMIT 1;
      EXIT WHEN next_id IS NULL;
      UPDATE baton.lessons l
         SET recorded_at = CASE WHEN l.imported THEN l.first_seen::timestamp AT TIME ZONE 'UTC' ELSE l.created_at END,
             imported_at = CASE WHEN l.imported THEN l.created_at END
       WHERE l.org_id = o AND l.id > last_id AND l.id <= next_id AND l.imported_at IS NULL
         AND (l.imported OR l.recorded_at <> l.created_at);
      last_id := next_id;
      COMMIT;
    END LOOP;

    -- 7. dataset versions' dataset key, by id
    last_id := '00000000-0000-0000-0000-000000000000';
    LOOP
      PERFORM set_config('baton.history_backfill', 'on', true);
      PERFORM set_config('baton.org_id', o::text, true);
      next_id := NULL;
      SELECT b.id INTO next_id
        FROM (SELECT r.id FROM baton.results r
               WHERE r.org_id = o AND r.id > last_id AND r.kind = 'dataset_version' AND r.dataset_key IS NULL
                 AND r.details ? 'dataset'
               ORDER BY r.id LIMIT p_batch) b
       ORDER BY b.id DESC LIMIT 1;
      EXIT WHEN next_id IS NULL;
      UPDATE baton.results r SET dataset_key = (r.details -> 'dataset')::text
       WHERE r.org_id = o AND r.id > last_id AND r.id <= next_id AND r.kind = 'dataset_version'
         AND r.dataset_key IS NULL AND r.details ? 'dataset';
      last_id := next_id;
      COMMIT;
    END LOOP;

    -- every step, checked once more in one transaction, over the rows that existed before the backfill began
    PERFORM set_config('baton.org_id', o::text, true);
    SELECT count(*) INTO missing FROM baton.work_items i WHERE i.org_id = o AND i.board_rank IS NULL;
    IF missing > 0 THEN
      RAISE EXCEPTION 'organization %: % work items without a board rank', o, missing;
    END IF;
    SELECT count(*) INTO missing FROM baton.watchers w
     WHERE w.org_id = o AND w.sys_from_at < existed_before AND NOT EXISTS (
       SELECT 1 FROM baton.work_item_roles r
        WHERE r.org_id = o AND r.item_id = w.item_id AND r.role = 'informed' AND r.member_id = w.member_id);
    IF missing > 0 THEN
      RAISE EXCEPTION 'organization %: % watchers not copied as informed', o, missing;
    END IF;
    SELECT count(*) INTO missing FROM baton.projects p
     WHERE p.org_id = o AND p.sys_from_at < existed_before AND nullif(btrim(p.milestone), '') IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM baton.milestones m
                        WHERE m.org_id = o AND m.project_id = p.id
                          AND m.name = left(normalize(btrim(p.milestone), NFC), 100));
    IF missing > 0 THEN
      RAISE EXCEPTION 'organization %: % project milestones not created', o, missing;
    END IF;
    SELECT count(*) INTO missing FROM baton.plans p
     WHERE p.org_id = o AND p.sys_from_at < existed_before AND p.kind NOT IN ('adr', 'doc')
       AND p.owner_member_id IS NULL;
    IF missing > 0 THEN
      RAISE EXCEPTION 'organization %: % plans without an owner (no author, approver or active admin)', o, missing;
    END IF;
    COMMIT;
  END LOOP;
END $backfill$;
REVOKE ALL ON PROCEDURE baton.baton_backfill_plans_and_teams(integer) FROM PUBLIC;
""".replace("@UUID7@", _UUID7)
"""``baton_backfill_plans_and_teams(batch)``: what revisions 0029 to 0033 added, filled for the rows that existed
before them, a batch per transaction (revision 0035, and the contract revision of the next release runs it again
before its checks). Created, called outside a transaction and dropped by the revision that runs it. Its final check
covers the rows whose version began 30 seconds or more before it started, which every step saw: the previous version
goes on writing watchers, milestone texts and plans without an owner while it runs, and those rows are the contract
revision's to fill."""
