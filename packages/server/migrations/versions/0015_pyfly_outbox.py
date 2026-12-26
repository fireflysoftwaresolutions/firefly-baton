"""pyfly's transactional outbox tables, for integration events delivered at least once (R52.5, ADR 0028).

Phase: expand; nothing to contract. pyfly's PostgreSQL outbox (``pyfly.eda.provider: postgres``) writes an event
row in the command's own transaction and delivers it after the commit; with ``ddl-auto: none`` the server checks
its four tables at startup and refuses to start without them. They live in schema ``pyfly`` like the MCP session
tables of revision 0001, with no organization and no row-level security: the event payloads carry ids only.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-21
"""

from alembic import op
from baton_ddl import execute, forward_only
from pyfly.data.relational.framework_schema import (
    outbox_consumers_table,
    outbox_dead_letters_table,
    outbox_deliveries_table,
    outbox_events_table,
)
from sqlalchemy import MetaData

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

OUTBOX_TABLES = (outbox_events_table, outbox_deliveries_table, outbox_consumers_table, outbox_dead_letters_table)


def upgrade() -> None:
    # The framework declares its tables without a schema: a copy in schema pyfly is created, as for the MCP
    # session tables (a schema_translate_map on the migration's connection would also move Alembic's own table).
    in_pyfly = MetaData()
    for build in OUTBOX_TABLES:
        declared = build()
        copy = declared.to_metadata(in_pyfly, schema="pyfly")
        # to_metadata names a column's own index again, with the schema in it; pyfly's startup check looks each
        # index up by the name the framework declares, so the copy keeps that name.
        names = {tuple(column.name for column in index.columns): index.name for index in declared.indexes}
        for index in copy.indexes:
            index.name = names[tuple(column.name for column in index.columns)]
    in_pyfly.create_all(op.get_bind())
    names = ", ".join(f"pyfly.{table.name}" for table in in_pyfly.sorted_tables)
    execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {names} TO baton_app;\n")


def downgrade() -> None:
    forward_only()
