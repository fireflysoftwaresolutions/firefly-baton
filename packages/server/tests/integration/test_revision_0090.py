"""Revision 0090 on a database at 0089 that holds an organization's 20,000 decisions and 50 inbox items: a decision
asked in an initiative, and the inbox item about one (data-model.md, "a decision asked in an initiative").

- A decision names an initiative of its organization, or a run or a project, never both; its history keeps the
  initiative, so an as_of read does too. An inbox item is about a project or an initiative of its organization,
  never both.
- The foreign keys and checks are added ``NOT VALID`` and validated after the commit, and the decisions and inbox
  items a past release stored stay as they were.
- The foreign keys need a lock that initiative writes hold: while a transaction of the running version writes an
  initiative, the revision waits without a queued lock request and holds no lock between its attempts, so
  decisions, inbox items and initiatives are written meanwhile.
- A page of an initiative's decisions, and of a reader's initiatives', reads ``decisions_initiative_ix`` and none of
  the organization's other decisions.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import (
    SERVER_PACKAGE,
    BatonDatabase,
    Organization,
    create_organization,
    migrate,
)

BEFORE = "0089"
REVISION = "0090"
SALT, COMMITMENT = b"s" * 16, b"c" * 32
OPTIONS = '[{"letter": "A", "text": "Survey the north first"}, {"letter": "B", "text": "Survey the coast first"}]'
PROJECT_DECISIONS = r"""
INSERT INTO baton.decisions (org_id, id, project_id, question_text_id, options, recommended, mode, created_at)
SELECT $1, gen_random_uuid(), $2, $3, $4::jsonb, 'A', 'auto', now() - make_interval(secs => g)
  FROM generate_series(1, 20000) g
"""
INITIATIVE_DECISIONS = r"""
INSERT INTO baton.decisions (org_id, id, initiative_id, question_text_id, options, recommended, mode, created_at)
SELECT $1, gen_random_uuid(), $2, $3, $4::jsonb, 'A', 'auto', now() - make_interval(secs => g)
  FROM generate_series(1, 400) g
"""
PROJECT_ITEMS = r"""
INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, project_id, summary)
SELECT $1, gen_random_uuid(), $2, 'decision', 'decision', 'dec_' || g, $3, 'Which region does the survey start in?'
  FROM generate_series(1, 50) g
"""
STORED = """
SELECT (SELECT count(*) FROM baton.decisions WHERE org_id = $1 AND project_id IS NOT NULL),
       (SELECT md5(string_agg(id::text || ':' || version || ':' || sys_from_txn::text, ',' ORDER BY id))
          FROM baton.decisions WHERE org_id = $1 AND project_id IS NOT NULL),
       (SELECT count(*) FROM baton.decisions_history WHERE org_id = $1),
       (SELECT md5(string_agg(id::text || ':' || project_id::text, ',' ORDER BY id))
          FROM baton.inbox_items WHERE org_id = $1)
"""


@dataclass(frozen=True)
class Upgraded:
    database: BatonDatabase
    org: Organization
    initiatives: tuple[uuid.UUID, ...]
    before: tuple[Any, ...]


async def question(connection: Any, org: Organization) -> uuid.UUID:
    text_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'question', $3, 'Which region does the survey start in?', $4, $5)",
        org.id,
        text_id,
        org.member_id,
        SALT,
        COMMITMENT,
    )
    return text_id


async def initiative(connection: Any, org: Organization, slug: str) -> uuid.UUID:
    initiative_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.initiatives (org_id, id, slug, name) VALUES ($1, $2, $3, 'Survey of grid operators')",
        org.id,
        initiative_id,
        slug,
    )
    return initiative_id


async def stored(database: BatonDatabase, org: Organization) -> tuple[Any, ...]:
    async with database.connect() as connection:
        row = await connection.fetchrow(STORED, org.id)
    assert row is not None
    return tuple(row)


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> Upgraded:
    """The database at 0090; the organization's decisions and inbox items as they were at 0089; and, written after
    the revision, three initiatives of 400 decisions each."""
    database = database_factory("baton_revision_0090", BEFORE)

    async def seed() -> tuple[Organization, tuple[Any, ...]]:
        org = await create_organization(database)
        async with database.transaction("baton_app", org.id) as connection:
            text_id = await question(connection, org)
            await connection.execute(PROJECT_DECISIONS, org.id, org.project_id, text_id, OPTIONS, timeout=120)
            await connection.execute(PROJECT_ITEMS, org.id, org.member_id, org.project_id)
        return org, await stored(database, org)

    async def initiatives(org: Organization) -> tuple[uuid.UUID, ...]:
        async with database.transaction("baton_app", org.id) as connection:
            text_id = await question(connection, org)
            slugs = ("grid-north", "grid-coast", "grid-isles")
            made = tuple([await initiative(connection, org, slug) for slug in slugs])
            for initiative_id in made:
                await connection.execute(INITIATIVE_DECISIONS, org.id, initiative_id, text_id, OPTIONS)
        async with database.connect() as connection:
            await connection.execute("VACUUM ANALYZE baton.decisions", timeout=120)
        return made

    org, before = database.run(seed())
    migrate(database, REVISION)
    return Upgraded(database, org, database.run(initiatives(org)), before)


async def test_a_decision_asked_in_an_initiative_names_no_run_or_project(upgraded: Upgraded) -> None:
    database = upgraded.database
    org, other = await create_organization(database), await create_organization(database)
    asked = uuid.uuid4()
    add = (
        "INSERT INTO baton.decisions (org_id, id, initiative_id, project_id, question_text_id, options, recommended, "
        "mode) VALUES ($1, $2, $3, $4, $5, $6::jsonb, 'A', 'auto')"
    )
    async with database.transaction("baton_app", other.id) as connection:
        elsewhere = await initiative(connection, other, "grid-elsewhere")
    async with database.transaction("baton_app", org.id) as connection:
        grid, text_id = await initiative(connection, org, "grid-survey"), await question(connection, org)
        await connection.execute(add, org.id, asked, grid, None, text_id, OPTIONS)
        with pytest.raises(asyncpg.CheckViolationError):
            async with connection.transaction():
                await connection.execute(add, org.id, uuid.uuid4(), grid, org.project_id, text_id, OPTIONS)
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with connection.transaction():  # the other organization's initiative
                await connection.execute(add, org.id, uuid.uuid4(), elsewhere, None, text_id, OPTIONS)
        rows = await connection.fetch(
            "SELECT id, initiative_id, project_id FROM baton.decisions WHERE org_id = $1", org.id
        )
    assert [tuple(row) for row in rows] == [(asked, grid, None)]


async def test_the_history_of_a_decision_keeps_its_initiative(upgraded: Upgraded) -> None:
    database = upgraded.database
    org = await create_organization(database)
    asked = uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        grid = await initiative(connection, org, "grid-survey")
        await connection.execute(
            "INSERT INTO baton.decisions (org_id, id, initiative_id, question_text_id, options, recommended, mode) "
            "VALUES ($1, $2, $3, $4, $5::jsonb, 'A', 'auto')",
            org.id,
            asked,
            grid,
            await question(connection, org),
            OPTIONS,
        )
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.decisions SET state = 'taken', chosen = 'A', version = 2 WHERE org_id = $1 AND id = $2",
            org.id,
            asked,
        )
    async with database.connect() as connection:
        history = await connection.fetch(
            "SELECT version, initiative_id FROM baton.decisions_history WHERE org_id = $1 AND id = $2", org.id, asked
        )
    assert [tuple(row) for row in history] == [(1, grid)]


async def test_an_inbox_item_is_about_a_project_or_an_initiative_of_its_organization(upgraded: Upgraded) -> None:
    database = upgraded.database
    org, other = await create_organization(database), await create_organization(database)
    item = uuid.uuid4()
    add = (
        "INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, project_id, initiative_id, "
        "summary) VALUES ($1, $2, $3, 'decision', 'decision', 'dec_01', $4, $5, 'Which region comes first?')"
    )
    async with database.transaction("baton_app", other.id) as connection:
        elsewhere = await initiative(connection, other, "grid-elsewhere")
    async with database.transaction("baton_app", org.id) as connection:
        grid = await initiative(connection, org, "grid-survey")
        await connection.execute(add, org.id, item, org.member_id, None, grid)
        with pytest.raises(asyncpg.CheckViolationError):
            async with connection.transaction():
                await connection.execute(add, org.id, uuid.uuid4(), org.member_id, org.project_id, grid)
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with connection.transaction():  # the other organization's initiative
                await connection.execute(add, org.id, uuid.uuid4(), org.member_id, None, elsewhere)
        rows = await connection.fetch(
            "SELECT id, project_id, initiative_id FROM baton.inbox_items WHERE org_id = $1", org.id
        )
    assert [tuple(row) for row in rows] == [(item, None, grid)]


async def test_the_constraints_are_validated_after_the_commit_and_the_stored_rows_stay(upgraded: Upgraded) -> None:
    database, org = upgraded.database, upgraded.org
    async with database.connect() as connection:
        constraints = await connection.fetch(
            "SELECT conrelid::regclass::text AS table_name, conname, pg_get_constraintdef(oid) AS definition, "
            "convalidated FROM pg_catalog.pg_constraint "
            "WHERE conrelid IN ('baton.decisions'::regclass, 'baton.inbox_items'::regclass) "
            "AND pg_get_constraintdef(oid) LIKE '%initiative_id%' ORDER BY 1, 2"
        )
        index = await connection.fetchrow(
            "SELECT pg_get_indexdef(i.indexrelid) AS definition, i.indisvalid FROM pg_catalog.pg_index i "
            "WHERE i.indexrelid = to_regclass('baton.decisions_initiative_ix')"
        )
    assert [tuple(row) for row in constraints] == [
        (
            "baton.decisions",
            "decisions_initiative_ck",
            "CHECK (((initiative_id IS NULL) OR ((run_id IS NULL) AND (project_id IS NULL))))",
            True,
        ),
        (
            "baton.decisions",
            "decisions_initiative_id_fk",
            "FOREIGN KEY (org_id, initiative_id) REFERENCES baton.initiatives(org_id, id)",
            True,
        ),
        (
            "baton.inbox_items",
            "inbox_items_initiative_ck",
            "CHECK (((project_id IS NULL) OR (initiative_id IS NULL)))",
            True,
        ),
        (
            "baton.inbox_items",
            "inbox_items_initiative_id_fk",
            "FOREIGN KEY (org_id, initiative_id) REFERENCES baton.initiatives(org_id, id)",
            True,
        ),
    ]
    assert index is not None
    assert tuple(index) == (
        "CREATE INDEX decisions_initiative_ix ON baton.decisions USING btree "
        "(org_id, initiative_id, created_at DESC, id) WHERE (initiative_id IS NOT NULL)",
        True,
    )
    assert upgraded.before[0] == 20000
    assert await stored(database, org) == upgraded.before


def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [node]
    for child in node.get("Plans", []):
        nodes.extend(walk(child))
    return nodes


async def analyzed(database: BatonDatabase, org: Organization, sql: str, *arguments: Any) -> list[dict[str, Any]]:
    """The plan ``sql`` ran on as ``baton_app`` with the organization set, rolled back."""
    async with database.connect() as connection:
        transaction = connection.transaction()
        await transaction.start()
        try:
            await connection.execute("SET LOCAL ROLE baton_app")
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org.id))
            document = await connection.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}", *arguments)
        finally:
            await transaction.rollback()
    return walk(json.loads(str(document))[0]["Plan"])


ONE_INITIATIVE = (
    "SELECT * FROM baton.decisions WHERE org_id = $1 AND initiative_id = $2 ORDER BY created_at DESC, id LIMIT 50"
)
READERS_INITIATIVES = (
    "SELECT * FROM baton.decisions WHERE org_id = $1 AND initiative_id = ANY($2::uuid[]) "
    "ORDER BY created_at DESC, id LIMIT 50"
)
SCANS = {"Index Scan", "Index Only Scan", "Bitmap Heap Scan", "Bitmap Index Scan", "Seq Scan"}


async def test_a_page_of_one_initiatives_decisions_reads_its_index_in_order(upgraded: Upgraded) -> None:
    org, (north, *_) = upgraded.org, upgraded.initiatives

    nodes = await analyzed(upgraded.database, org, ONE_INITIATIVE, org.id, north)

    shape = [(node["Node Type"], node.get("Index Name") or node.get("Relation Name")) for node in nodes]
    scans = [node for node in nodes if node["Node Type"] in SCANS]
    assert [node for node in nodes if node["Node Type"] == "Sort"] == [], shape  # in the index's order
    assert [(node["Node Type"], node["Index Name"]) for node in scans] == [("Index Scan", "decisions_initiative_ix")]
    assert scans[0]["Actual Rows"] == 50, shape  # the page: no other decision is read


async def test_a_page_of_a_readers_initiatives_decisions_reads_only_theirs(upgraded: Upgraded) -> None:
    org, (north, coast, _) = upgraded.org, upgraded.initiatives

    nodes = await analyzed(upgraded.database, org, READERS_INITIATIVES, org.id, [north, coast])

    shape = [(node["Node Type"], node.get("Index Name") or node.get("Relation Name")) for node in nodes]
    scans = [node for node in nodes if node["Node Type"] in SCANS]
    assert [node for node in scans if node["Node Type"] == "Seq Scan"] == [], shape
    assert {node["Index Name"] for node in scans if "Index Name" in node} == {"decisions_initiative_ix"}, shape
    assert max(node["Actual Rows"] for node in scans) == 800, shape  # the two initiatives' decisions, no other


async def revision_waits(database: BatonDatabase, deadline: float) -> None:
    """Until the revision's transaction is waiting, for a lock or between its attempts at it."""
    loop = asyncio.get_running_loop()
    async with database.connect() as observer:
        while loop.time() < deadline:
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_owner' "
                "AND state = 'active' AND wait_event_type IN ('Lock', 'Timeout')"
            ):
                return
    raise AssertionError("revision 0090 never waited for the running version's transaction")


async def write_while_the_revision_waits(database: BatonDatabase) -> tuple[int | None, str, Any, Any]:
    """A transaction of the running version writes an initiative and holds it while the revision runs; another
    writes a decision, an inbox item and another initiative with a lock timeout of 2 seconds, which a lock the
    revision held or a lock request queued ahead of it would run out."""
    org = await create_organization(database)
    async with database.transaction("baton_app", org.id) as connection:
        held, written = await initiative(connection, org, "grid-north"), await initiative(connection, org, "grid-coast")
        text_id = await question(connection, org)
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:
        await writer.execute(
            "UPDATE baton.initiatives SET name = 'Survey of northern grid operators', version = version + 1 "
            "WHERE org_id = $1 AND id = $2",
            org.id,
            held,
        )
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            REVISION,
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as other:
            await other.execute("SET LOCAL lock_timeout = '2s'")
            await other.execute(
                "INSERT INTO baton.decisions (org_id, id, project_id, question_text_id, options, recommended, mode) "
                "VALUES ($1, $2, $3, $4, $5::jsonb, 'A', 'auto')",
                org.id,
                uuid.uuid4(),
                org.project_id,
                text_id,
                OPTIONS,
            )
            await other.execute(
                "INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, project_id, summary) "
                "VALUES ($1, $2, $3, 'decision', 'decision', 'dec_01', $4, 'Which region comes first?')",
                org.id,
                uuid.uuid4(),
                org.member_id,
                org.project_id,
            )
            await other.execute(
                "UPDATE baton.initiatives SET name = 'Survey of coastal grid operators', version = version + 1 "
                "WHERE org_id = $1 AND id = $2",
                org.id,
                written,
            )
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
        rows = await connection.fetchrow(
            "SELECT (SELECT count(*) FROM baton.decisions WHERE org_id = $1), "
            "(SELECT count(*) FROM baton.inbox_items WHERE org_id = $1), "
            "(SELECT sum(version) FROM baton.initiatives WHERE org_id = $1)",
            org.id,
        )
    return revision.returncode, output.decode(errors="replace")[-2000:], version, tuple(rows or ())


def test_decisions_inbox_items_and_initiatives_are_written_while_the_revision_waits_for_an_initiative_write(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0090_locks", BEFORE)

    returncode, output, version, rows = database.run(write_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, rows) == (REVISION, (1, 1, 4))
