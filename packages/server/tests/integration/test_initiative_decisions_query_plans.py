"""``listDecisions`` over the initiatives a reader sees, as ``SqlDecisions.list`` sends it, on a seeded data set, as
baton_app with the tenant policy on (data-model.md, ``decisions_initiative_ix``): the read of one initiative's
decisions walks its index in order and stops at the page, and the read of several reads only their decisions.

The data set is one organization's 20,000 decisions of a project and three initiatives of 400 decisions each.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from baton_server.execution.adapters.persistence.execution import SqlDecisions
from baton_server.execution.application.ports import DecisionsSeen
from baton_server.shared.kernel.pagination import PageRequest
from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization
from packages.server.tests.integration.test_board_query_plans import Recorder, compiled, walk

PAGE = 50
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
SCANS = {"Index Scan", "Index Only Scan", "Bitmap Heap Scan", "Bitmap Index Scan", "Seq Scan"}


@dataclass(frozen=True)
class Seeded:
    database: BatonDatabase
    org: Organization
    initiatives: tuple[uuid.UUID, ...]


@pytest.fixture(scope="module")
def seeded(database_factory: Callable[..., BatonDatabase]) -> Seeded:
    database = database_factory("baton_initiative_decision_plans")

    async def seed() -> tuple[Organization, tuple[uuid.UUID, ...]]:
        org = await create_organization(database)
        async with database.transaction("baton_app", org.id) as connection:
            text_id = uuid.uuid4()
            await connection.execute(
                "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
                "VALUES ($1, $2, 'question', $3, 'Which region does the survey start in?', $4, $5)",
                org.id,
                text_id,
                org.member_id,
                b"s" * 16,
                b"c" * 32,
            )
            await connection.execute(PROJECT_DECISIONS, org.id, org.project_id, text_id, OPTIONS, timeout=120)
            initiatives = tuple(uuid.uuid4() for _ in range(3))
            for number, initiative_id in enumerate(initiatives):
                await connection.execute(
                    "INSERT INTO baton.initiatives (org_id, id, slug, name) VALUES ($1, $2, $3, 'Grid survey')",
                    org.id,
                    initiative_id,
                    f"grid-{number}",
                )
                await connection.execute(INITIATIVE_DECISIONS, org.id, initiative_id, text_id, OPTIONS)
        async with database.connect() as connection:
            await connection.execute("VACUUM ANALYZE baton.decisions", timeout=120)
        return org, initiatives

    org, initiatives = database.run(seed())
    return Seeded(database, org, initiatives)


async def initiative_read(org: Organization, seen: frozenset[uuid.UUID]) -> Any:
    """The statement the first page of ``listDecisions`` sends for the decisions of the initiatives ``seen``."""
    recorder = Recorder()
    repository = SqlDecisions(session=cast(AsyncSession, recorder))
    await repository.list(org.id, PageRequest(PAGE), seen=DecisionsSeen(seen))
    reads = [statement for statement in recorder.sent if "initiative_id IN" in compiled(statement)[0]]
    assert len(reads) == 1, [compiled(statement)[0] for statement in recorder.sent]
    return reads[0]


async def planned(seeded: Seeded, statement: Any) -> list[dict[str, Any]]:
    """The executed plan's nodes, as ``baton_app`` in the organization."""
    sql, arguments = compiled(statement)
    async with seeded.database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL jit = off")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(seeded.org.id))
        document = await connection.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}", *arguments)
    return walk(json.loads(str(document))[0]["Plan"])


def shape(nodes: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(node["Node Type"], node.get("Index Name") or node.get("Relation Name") or "") for node in nodes]


async def test_a_page_of_the_one_initiative_a_reader_sees_reads_its_index_in_order(seeded: Seeded) -> None:
    nodes = await planned(seeded, await initiative_read(seeded.org, frozenset(seeded.initiatives[:1])))

    scans = [node for node in nodes if node["Node Type"] in SCANS]
    assert [node for node in nodes if node["Node Type"] == "Sort"] == [], shape(nodes)
    assert [(node["Node Type"], node.get("Index Name")) for node in scans] == [
        ("Index Scan", "decisions_initiative_ix")
    ], shape(nodes)
    assert scans[0]["Actual Rows"] == PAGE + 1, shape(nodes)  # the page and the row that says another follows


async def test_a_page_of_the_initiatives_a_reader_sees_reads_only_their_decisions(seeded: Seeded) -> None:
    nodes = await planned(seeded, await initiative_read(seeded.org, frozenset(seeded.initiatives[:2])))

    scans = [node for node in nodes if node["Node Type"] in SCANS]
    assert [node for node in scans if node["Node Type"] == "Seq Scan"] == [], shape(nodes)
    assert {node.get("Index Name") for node in scans if "Index Name" in node} == {"decisions_initiative_ix"}, shape(
        nodes
    )
    assert max(node["Actual Rows"] for node in scans) <= 800, shape(nodes)  # the two initiatives' decisions only
