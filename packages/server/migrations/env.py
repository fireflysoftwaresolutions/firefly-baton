"""Alembic environment of the firefly baton server.

``alembic upgrade head`` (run from packages/server) runs it on pyfly's primary datasource,
``pyfly.data.relational.url`` (``PYFLY_DATA_RELATIONAL_URL``), which must log in as ``baton_owner``; the server never
migrates at startup. Each revision runs in a transaction of its own (``transaction_per_migration``), all of them under
pyfly's schema lock, so two migration jobs never interleave: a revision's locks last only as long as that revision,
and a failed revision leaves the ones before it applied. A data revision that would hold row locks for long commits
its batches itself, outside its revision's transaction (``op.get_context().autocommit_block()``).

``CREATE INDEX CONCURRENTLY`` cannot run inside that transaction (decision D91). After it commits, a second step
takes the schema lock again on a connection outside any transaction and builds, concurrently, every index the
applied revisions declare in ``CONCURRENT_INDEXES`` (``baton_ddl.ConcurrentIndex``), then validates every constraint
they added ``NOT VALID`` and declare in ``VALIDATIONS`` (``baton_ddl.Validation``), so neither holds a lock that stops
writes while it scans; a validation a later revision lists in ``RETIRED_VALIDATIONS`` (its constraint dropped) is
left out, and so is an index a later revision lists in ``RETIRED_INDEXES`` (another index replaced it). The step
reads the declarations of every applied revision on each run and skips what is valid already, so an interrupted
build is finished by the next ``alembic upgrade``, and an invalid leftover index is dropped and built again.

Revisions are written by hand in SQL (row-level security, triggers, partitions and definer functions have no ORM
form), so there is no target metadata and autogenerate is refused.
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from alembic.script import ScriptDirectory
from baton_ddl import SEARCH_PATH, ConcurrentIndex, Validation, build_concurrent_index, validate_constraint
from pyfly.config.properties.data import RelationalProperties
from pyfly.data.relational.migrations import migration_config, migration_url
from pyfly.data.relational.schema import schema_lock
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

config = context.config

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = None


def declared_indexes(current: str | None) -> list[ConcurrentIndex]:
    """Every revision's ``CONCURRENT_INDEXES`` from the base up to ``current``, oldest first, but those a later
    revision names in ``RETIRED_INDEXES``: an index it replaced (one of its own indexes ``drops`` it once valid) is
    not built again on the next run. A revision after it that declares an index of the same name builds it again."""
    if current is None:
        return []
    script = ScriptDirectory.from_config(config)
    found: list[ConcurrentIndex] = []
    for revision in reversed(list(script.iterate_revisions(current, "base"))):
        retired = set(getattr(revision.module, "RETIRED_INDEXES", ()))
        found = [index for index in found if index.name not in retired]
        found.extend(getattr(revision.module, "CONCURRENT_INDEXES", ()))
    return found


def declared_validations(current: str | None) -> list[Validation]:
    """Every revision's ``VALIDATIONS`` from the base up to ``current``, oldest first, but those a later revision
    lists in ``RETIRED_VALIDATIONS``: a constraint it dropped (with its column) cannot be validated again. A revision
    after it that adds a constraint of the same name declares it again, and it is validated."""
    if current is None:
        return []
    script = ScriptDirectory.from_config(config)
    found: list[Validation] = []
    for revision in reversed(list(script.iterate_revisions(current, "base"))):
        retired = set(getattr(revision.module, "RETIRED_VALIDATIONS", ()))
        found = [validation for validation in found if validation not in retired]
        found.extend(getattr(revision.module, "VALIDATIONS", ()))
    return found


def run_migrations_offline() -> None:
    """Write the SQL of the revisions instead of running it (``alembic upgrade --sql``); the concurrent indexes
    follow the transaction, for the operator to run outside one."""
    context.configure(url=migration_url(config), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
    destination = context.get_context().destination  # pyright: ignore[reportAttributeAccessIssue]
    heads = context.get_context().get_current_heads() or ScriptDirectory.from_config(config).get_heads()
    for index in declared_indexes(heads[0] if heads else None):
        destination.write(index.create(index.table, index.name, concurrently=True) + ";\n")
    for validation in declared_validations(heads[0] if heads else None):
        destination.write(f"ALTER TABLE baton.{validation.table} VALIDATE CONSTRAINT {validation.constraint};\n")


def do_run_migrations(connection):
    context.configure(connection=connection, target_metadata=target_metadata, transaction_per_migration=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """The revisions on a connection outside any transaction, under the schema lock: Alembic begins and commits one
    transaction per revision (pyfly's ``migration_connection`` would hold one transaction around all of them)."""
    properties = RelationalProperties.from_config(migration_config(config))
    engine = create_async_engine(migration_url(config), poolclass=NullPool, hide_parameters=properties.hide_parameters)
    try:
        async with engine.connect() as connection, schema_lock(connection, timeout=properties.schema.lock_timeout):
            await connection.run_sync(do_run_migrations)
            await connection.commit()
    finally:
        await engine.dispose()


async def build_concurrent_indexes() -> None:
    """The second step: under the schema lock, outside any transaction, every declared index that is not valid."""
    properties = RelationalProperties.from_config(migration_config(config))
    engine = create_async_engine(migration_url(config), poolclass=NullPool)
    try:
        async with engine.connect() as connection, schema_lock(connection, timeout=properties.schema.lock_timeout):
            current = (await connection.execute(text("SELECT version_num FROM baton.alembic_version"))).scalar()
            await connection.commit()
            indexes = declared_indexes(current)
            validations = declared_validations(current)
            if not indexes and not validations:
                return
            raw = await connection.get_raw_connection()
            driver = raw.driver_connection
            if driver is None:
                raise RuntimeError("the migration connection has no driver connection")
            await driver.execute(SEARCH_PATH.replace("SET LOCAL", "SET"))
            for index in indexes:
                await build_concurrent_index(driver, index)
            for validation in validations:
                await validate_constraint(driver, validation)
    finally:
        await engine.dispose()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is None:
        asyncio.run(run_async_migrations())
        asyncio.run(build_concurrent_indexes())
    else:
        do_run_migrations(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
