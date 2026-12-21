"""Alembic environment of the firefly baton server.

``alembic upgrade head`` (run from packages/server) runs it on pyfly's primary datasource,
``pyfly.data.relational.url`` (``PYFLY_DATA_RELATIONAL_URL``), which must log in as ``baton_owner``; the server never
migrates at startup. Every revision runs in one transaction under pyfly's schema lock, so two migration jobs never
interleave.

Revisions are written by hand in SQL (row-level security, triggers, partitions and definer functions have no ORM
form), so there is no target metadata and autogenerate is refused.
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from pyfly.data.relational.migrations import migration_connection, migration_url

config = context.config

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = None


def run_migrations_offline() -> None:
    """Write the SQL of the revisions instead of running it (``alembic upgrade --sql``)."""
    context.configure(url=migration_url(config), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection):
    context.configure(connection=connection, target_metadata=target_metadata, transaction_per_migration=False)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    async with migration_connection(config) as connection:
        await connection.run_sync(do_run_migrations)


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is None:
        asyncio.run(run_async_migrations())
    else:
        do_run_migrations(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
