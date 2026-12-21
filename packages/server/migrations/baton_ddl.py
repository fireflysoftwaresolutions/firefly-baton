"""What the revisions share: running a SQL script on the migration's connection, and the table conventions.

Every revision is SQL. ``execute`` sends a whole script through asyncpg's simple query protocol, so dollar-quoted
function bodies need no splitting, inside the transaction pyfly's migration connection holds. The convention
helpers return SQL for the rules of docs/architecture/data-model.md that every tenant table follows. A revision
that was applied anywhere is never edited, and neither is a helper it calls in a way that changes its output: add a
new helper instead.
"""

from __future__ import annotations

from collections.abc import Iterable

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
