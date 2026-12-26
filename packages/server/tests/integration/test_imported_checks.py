"""Whether baton verified the devkit audit records an import journaled for each item or plan, by target (D339,
D364, D517), on PostgreSQL 17: ``baton.baton_imported_checks`` reads the organization's ``imported.audit_record``
entries as ``baton_search``, inside the organization ``baton.org_id`` names, and ``SqlImportedChecks`` answers the
trace's ``ImportedChecks`` from it."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Callable, Collection, Mapping
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from baton_server.ledger.adapters.persistence.ledger import SqlImportedChecks
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.conftest import FIXTURE_CHAIN, BatonDatabase, create_organization, migrate
from packages.server.tests.integration.units import in_unit, slice_of

AUDIT_ENTRY = (
    "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, "
    "trust, payload, prev_hash, hash) VALUES ($1, $2, $3, now(), $4, 'imported.audit_record', 'import', 'imp_test', "
    "'imported', $7::jsonb, $5, $6)"
)
PAGE = 501  # a walkTrace page: at most 500 nodes, and its start


@pytest.fixture
async def imported(baton: Any) -> AsyncIterator[SqlImportedChecks]:
    async with slice_of(baton, SqlImportedChecks, pool_size=2) as context:
        yield context.get_bean(SqlImportedChecks)


async def audit_records(baton: Any, org: Any, *records: tuple[str, bool, bool]) -> None:
    """One ``imported.audit_record`` entry in the organization's chain for each (target, hash checked, link
    checked), as an import journals it."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(FIXTURE_CHAIN, org.id, uuid.uuid4())
        chain_id = await connection.fetchval(
            "SELECT id FROM baton.journal_chains WHERE org_id = $1 AND kind = 'organization'", org.id
        )
        for target, hash_checked, link_checked in records:
            head = await connection.fetchrow("SELECT seq, hash FROM baton.baton_journal_lock_head($1)", chain_id)
            seq = int(head["seq"]) + 1
            payload = {"target": target, "hash_checked": hash_checked, "link_checked": link_checked, "chain": "audit"}
            await connection.execute(
                AUDIT_ENTRY,
                org.id,
                chain_id,
                seq,
                uuid.uuid4(),
                head["hash"],
                hashlib.sha256(f"audit:{org.id}:{seq}".encode()).digest(),
                json.dumps(payload),
            )


async def checks(
    imported: SqlImportedChecks, org_id: uuid.UUID, targets: Collection[str]
) -> Mapping[str, tuple[bool, bool]]:
    settings = TransactionSettings.system(org_id, "imported-checks")
    return await in_unit(settings, lambda: imported.imported_checks(org_id, targets), read_only=True)


async def test_each_target_answers_whether_every_record_naming_it_was_checked(
    baton: Any, imported: SqlImportedChecks, organization: Any
) -> None:
    await audit_records(
        baton,
        organization,
        ("T-1", True, True),
        ("T-1", True, False),  # one record of T-1 whose link baton could not check
        ("T-2", True, True),
        ("P-3", False, True),
    )
    assert await checks(imported, organization.id, {"T-1", "T-2", "P-3", "T-9"}) == {
        "T-1": (True, False),
        "T-2": (True, True),
        "P-3": (False, True),
    }  # T-9: no record names it


async def test_another_organizations_records_are_invisible(
    baton: Any, imported: SqlImportedChecks, organization: Any, other_organization: Any
) -> None:
    await audit_records(baton, organization, ("T-1", True, True))
    await audit_records(baton, other_organization, ("T-1", False, False), ("T-7", True, True))
    assert await checks(imported, organization.id, {"T-1", "T-7"}) == {"T-1": (True, True)}


async def test_an_unset_organization_reads_no_record(baton: Any, organization: Any) -> None:
    await audit_records(baton, organization, ("T-1", True, True))
    async with baton.connect("baton_app") as connection:
        assert await connection.fetchval("SELECT count(*) FROM baton.baton_imported_checks(ARRAY['T-1'])") == 0
        async with connection.transaction():
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
            assert await connection.fetchval("SELECT count(*) FROM baton.baton_imported_checks(ARRAY['T-1'])") == 1


async def test_more_targets_than_a_trace_page_are_refused(
    baton: Any, imported: SqlImportedChecks, organization: Any
) -> None:
    await audit_records(baton, organization, ("T-1", True, True))
    too_many = ["T-1", *(f"T-{n}" for n in range(1000, 1000 + PAGE))]
    with pytest.raises(ValueError, match="501"):
        await checks(imported, organization.id, too_many)
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        assert await connection.fetchval("SELECT count(*) FROM baton.baton_imported_checks($1)", too_many) == 0
        assert await connection.fetchval("SELECT count(*) FROM baton.baton_imported_checks($1)", too_many[:PAGE]) == 1


async def test_no_targets_read_nothing(imported: SqlImportedChecks, organization: Any) -> None:
    sent: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        sent.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        assert await checks(imported, organization.id, set()) == {}
    finally:
        event.remove(Engine, "before_cursor_execute", record)
    assert not [statement for statement in sent if "baton_imported_checks" in statement]


async def test_the_function_runs_as_baton_search_for_baton_app_alone(baton: Any) -> None:
    async with baton.connect() as connection:
        row = await connection.fetchrow(
            "SELECT pg_get_userbyid(p.proowner) AS owner, p.prosecdef, p.provolatile::text AS provolatile, "
            "p.proacl::text AS acl, "
            "(SELECT rolcanlogin FROM pg_roles WHERE rolname = 'baton_search') AS search_logs_in "
            "FROM pg_proc p WHERE p.oid = 'baton.baton_imported_checks(text[])'::regprocedure"
        )
    assert (row["owner"], row["prosecdef"], row["provolatile"], row["search_logs_in"]) == (
        "baton_search",
        True,
        "s",
        False,
    )
    grantees = {entry.split("=")[0] for entry in row["acl"].strip("{}").split(",")}
    assert grantees == {"baton_search", "baton_app"}  # no PUBLIC entry (an empty grantee)


def test_the_upgrade_builds_the_index_on_every_partition_and_validates_the_browser_check(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    """Revision 0054 on a database 0053 left with rows: the target index is valid on the parent and on every
    partition, the records written before it are read through the function, and the 32-byte browser check, added
    ``NOT VALID``, is validated after the commit over the attempts already there."""
    database = database_factory("baton_revision_0054", "0053")

    async def before() -> Any:
        org = await create_organization(database)
        await audit_records(database, org, ("T-1", True, False))
        async with database.connect() as connection:
            await connection.execute(
                "INSERT INTO baton.console_login_attempts (state_hash, nonce, code_verifier) "
                "VALUES ($1, repeat('n', 22), repeat('v', 43))",
                hashlib.sha256(b"an attempt in flight at the deploy").digest(),
            )
        return org

    org = database.run(before())
    migrate(database, "head")

    async def after() -> tuple[set[str], set[str], bool, bool, list[tuple[Any, ...]]]:
        async with database.connect() as connection:
            partitions = {
                row["relname"]
                for row in await connection.fetch(
                    "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                    "WHERE i.inhparent = 'baton.journal_entries'::regclass"
                )
            }
            indexed = {
                row["relname"]
                for row in await connection.fetch(
                    "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                    "JOIN pg_index x ON x.indrelid = c.oid JOIN pg_class ix ON ix.oid = x.indexrelid "
                    "WHERE i.inhparent = 'baton.journal_entries'::regclass AND x.indisvalid "
                    "AND ix.relname LIKE 'journal\\_entries\\_imported\\_target\\_ix%'"
                )
            }
            parent = await connection.fetchval(
                "SELECT indisvalid FROM pg_index "
                "WHERE indexrelid = 'baton.journal_entries_imported_target_ix'::regclass"
            )
            validated = await connection.fetchval(
                "SELECT convalidated FROM pg_constraint WHERE conname = 'console_login_attempts_browser_hash_ck'"
            )
        async with database.connect("baton_app") as connection, connection.transaction():
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org.id))
            found = [
                tuple(row) for row in await connection.fetch("SELECT * FROM baton.baton_imported_checks(ARRAY['T-1'])")
            ]
        return partitions, indexed, bool(parent), bool(validated), found

    partitions, indexed, parent, validated, found = database.run(after())
    assert partitions
    assert indexed == partitions
    assert parent
    assert validated
    assert found == [("T-1", True, False)]
