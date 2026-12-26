"""Revision 0052 on a database at 0051 that holds an organization's rows: the indexes of state verification narrowed
to one project (the journal's project subjects; the claims, work items, handoffs and runs of a project in id order)
and the briefing's granted claims of a source are built concurrently after the revision commits, each valid with the
definition the revision declares; the journal's is on every monthly partition, and on a partition made after the
upgrade too, as the partition maintenance makes them. Their use by the reads is in test_state_verification_plans.py
(and, at the NFR-6 scale, in test_nfr6_data_set.py)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from packages.server.tests.integration.conftest import BatonDatabase, create_organization, migrate

BEFORE = "0051"
DEFINITIONS = {
    "journal_entries_project_subject_ix": "CREATE INDEX journal_entries_project_subject_ix ON ONLY "
    "baton.journal_entries USING btree (org_id, project_id, subject_type, subject_id, recorded_at DESC) "
    "WHERE (payload ? 'after'::text)",
    "claims_project_id_ix": "CREATE INDEX claims_project_id_ix ON baton.claims USING btree (org_id, project_id, id)",
    "work_items_project_id_ix": "CREATE INDEX work_items_project_id_ix ON baton.work_items USING btree "
    "(org_id, project_id, id)",
    "handoffs_project_id_ix": "CREATE INDEX handoffs_project_id_ix ON baton.handoffs USING btree "
    "(org_id, project_id, id)",
    "progress_runs_project_id_ix": "CREATE INDEX progress_runs_project_id_ix ON baton.progress_runs USING btree "
    "(org_id, project_id, id)",
    "claims_source_live_ix": "CREATE INDEX claims_source_live_ix ON baton.claims USING btree "
    "(org_id, source_id, requested_at DESC, id) WHERE (state = 'granted'::text)",
}
PARTITION_INDEXES = """
SELECT p.relname AS partition, i.relname AS index, x.indisvalid
  FROM pg_inherits h
  JOIN pg_class i ON i.oid = h.inhrelid
  JOIN pg_index x ON x.indexrelid = i.oid
  JOIN pg_class p ON p.oid = x.indrelid
 WHERE h.inhparent = 'baton.journal_entries_project_subject_ix'::regclass
 ORDER BY p.relname
"""


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    database = database_factory("baton_revision_0052", BEFORE)
    database.run(create_organization(database))
    migrate(database, "0052")
    return database


async def test_every_index_is_valid_with_the_definition_the_revision_declares(upgraded: BatonDatabase) -> None:
    async with upgraded.connect() as connection:
        rows = await connection.fetch(
            "SELECT c.relname, x.indisvalid, x.indisready, pg_get_indexdef(x.indexrelid) AS definition "
            "FROM pg_index x JOIN pg_class c ON c.oid = x.indexrelid WHERE c.relname = ANY($1::text[])",
            list(DEFINITIONS),
        )
    found: dict[str, Any] = {row["relname"]: row for row in rows}
    assert sorted(found) == sorted(DEFINITIONS)
    for name, definition in DEFINITIONS.items():
        assert (found[name]["indisvalid"], found[name]["indisready"]) == (True, True), name
        assert found[name]["definition"] == definition


async def test_the_journal_index_is_on_every_partition_and_on_one_made_after_the_upgrade(
    upgraded: BatonDatabase,
) -> None:
    async with upgraded.connect() as connection:
        partitions = {
            row["relname"]
            for row in await connection.fetch(
                "SELECT c.relname FROM pg_inherits h JOIN pg_class c ON c.oid = h.inhrelid "
                "WHERE h.inhparent = 'baton.journal_entries'::regclass"
            )
        }
        before = await connection.fetch(PARTITION_INDEXES)
        await connection.execute(
            "CREATE TABLE baton.journal_entries_y2031m01 PARTITION OF baton.journal_entries "
            "FOR VALUES FROM ('2031-01-01') TO ('2031-02-01')"
        )
        after = await connection.fetch(PARTITION_INDEXES)

    assert partitions  # the installation makes the months around now
    assert {row["partition"] for row in before} == partitions
    assert all(row["indisvalid"] for row in before)
    assert {row["partition"] for row in after} == partitions | {"journal_entries_y2031m01"}
