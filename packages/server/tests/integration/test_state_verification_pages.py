# ruff: noqa: E501
# The seed is SQL, written as one bulk load writes it.
"""A state verification at a past position over more than two pages of subjects, on PostgreSQL 17: at that position
half the claims are read from the current rows and half from their history rows, interleaved in id order, so each
page's edge falls where the history half supplies the row, and each half alone holds more than a page.

The seed: 1,100 named claims of the organization's project, granted one per transaction (the position ``P`` is the
last grant), then every even one released after ``P``, so at ``P`` its row is the history row of its grant. Ids sort
by number, so claim 500 (released: from history) ends the first page and claim 501 starts the second; rows go in
scrambled, so neither half's rows lie in id order on disk. On a database of its own: the seed writes rows and entries
by hand (triggers off, as a restore loads)."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Callable

import pytest
from pyfly.context import ApplicationContext

from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization
from packages.server.tests.integration.test_state_verification import REPOSITORIES, verify
from packages.server.tests.integration.units import slice_of

CLAIMS = 1_100
"""More than two pages of 500 (state_verification.PAGE); half of them, 550, from each half of the as_of read."""

SEED = """
CREATE TEMP TABLE seed_tx (g integer, position bigint, txn_id uuid, committed_at timestamptz) ON COMMIT DROP;
INSERT INTO seed_tx
SELECT g, $3::bigint + g, md5('tx' || $1::uuid::text || g)::uuid, now() - make_interval(secs => ($4 * 3 / 2 - g))
FROM generate_series(1, $4 * 3 / 2) g;
INSERT INTO baton.journal_transactions (org_id, position, txn_id, committed_at)
SELECT $1, position, txn_id, committed_at FROM seed_tx;
CREATE TEMP TABLE seed_claim (k integer, id uuid, granted integer, released integer) ON COMMIT DROP;
INSERT INTO seed_claim
SELECT k, ('00000000-0000-7000-8000-' || lpad(k::text, 12, '0'))::uuid, k, CASE WHEN k % 2 = 0 THEN $4 + k / 2 END
FROM generate_series(1, $4) k;
INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, project_id,
                                   trust, txn_id, payload, prev_hash, hash)
SELECT $1, $2, t.g, t.committed_at - interval '1 second', md5('entry' || t.g)::uuid,
       CASE WHEN c.granted = t.g THEN 'claim.granted' ELSE 'claim.released' END, 'claim', c.id::text, $5::uuid,
       'system', t.txn_id,
       jsonb_build_object('after', jsonb_build_object(
         'state', CASE WHEN c.granted = t.g THEN 'granted' ELSE 'released' END,
         'mode', 'exclusive', 'lease_class', 'session', 'holder_session', md5('seed-session')::uuid::text,
         'holder_member', $6::uuid::text, 'fencing_token', CASE WHEN c.granted = t.g THEN c.k END,
         'resource_key', 'named:report:' || c.k, 'carried_by', NULL, 'parked_from_handoff', NULL,
         'ended_reason', CASE WHEN c.released = t.g THEN 'released' END, 'successor', NULL,
         'version', CASE WHEN c.granted = t.g THEN 1 ELSE 2 END)),
       decode(md5('p' || t.g) || md5('q' || t.g), 'hex'), decode(md5('h' || t.g) || md5('i' || t.g), 'hex')
FROM seed_tx t JOIN seed_claim c ON t.g IN (c.granted, c.released);
INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id,
                          holder_member_id, mode, state, named_key, created_via, requested_at, granted_at, ended_at,
                          ended_reason, fencing_token, hold_until, version, branch_scope, branch_key, enforcement,
                          auto, sys_from_txn, sys_from_at)
SELECT $1, c.id, 'named', 'named:report:' || c.k,
       hashtextextended('baton:claim-scope:' || $1::uuid::text || ':named:report:' || c.k, 0), $5::uuid, 'session',
       md5('seed-session')::uuid, $6, 'exclusive', CASE WHEN r.g IS NULL THEN 'granted' ELSE 'released' END,
       'report:' || c.k, 'api', g.committed_at, g.committed_at, r.committed_at,
       CASE WHEN r.g IS NOT NULL THEN 'released' END, CASE WHEN r.g IS NULL THEN c.k END,
       CASE WHEN r.g IS NULL THEN now() + interval '1 day' END, CASE WHEN r.g IS NULL THEN 1 ELSE 2 END, '**', '**',
       'enforced', false,
       coalesce(r.txn_id, g.txn_id), coalesce(r.committed_at, g.committed_at) - interval '1 second'
FROM seed_claim c JOIN seed_tx g ON g.g = c.granted LEFT JOIN seed_tx r ON r.g = c.released
ORDER BY md5(c.k::text);
INSERT INTO baton.claims_history (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id,
                                  holder_member_id, mode, state, named_key, created_via, requested_at, granted_at,
                                  fencing_token, version, branch_scope, branch_key, enforcement, auto, sys_from_txn,
                                  sys_from_at, sys_to_txn, sys_to_at)
SELECT $1, c.id, 'named', 'named:report:' || c.k,
       hashtextextended('baton:claim-scope:' || $1::uuid::text || ':named:report:' || c.k, 0), $5::uuid, 'session',
       md5('seed-session')::uuid, $6, 'exclusive', 'granted', 'report:' || c.k, 'api', g.committed_at, g.committed_at,
       c.k, 1, '**', '**', 'enforced', false, g.txn_id, g.committed_at - interval '1 second', r.txn_id,
       r.committed_at - interval '1 second'
FROM seed_claim c JOIN seed_tx g ON g.g = c.granted JOIN seed_tx r ON r.g = c.released
ORDER BY md5(c.k::text || 'history');
"""


@pytest.fixture(scope="module")
def own_database(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    return database_factory("baton_verify_pages")


@pytest.fixture
async def context(own_database: BatonDatabase) -> AsyncIterator[ApplicationContext]:
    async with slice_of(own_database, *REPOSITORIES, pool_size=4) as started:
        yield started


async def seeded(database: BatonDatabase, org: Organization) -> int:
    """The seed in one transaction; answers ``P``, the position of the last grant."""
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")  # a bulk seed, as a restore loads
        chain = await connection.fetchval(
            "INSERT INTO baton.journal_chains (org_id, id, kind, project_id) VALUES ($1, gen_random_uuid(), "
            "'project', $2) RETURNING id",
            org.id,
            org.project_id,
        )
        # the seeded positions and fencing tokens are reserved first, so every later commit draws past them
        reserved = await connection.fetchval(
            "SELECT greatest(coalesce(max(position), 0), (SELECT last_value FROM baton.journal_position_seq)) "
            "FROM baton.journal_transactions"
        )
        assert reserved is not None
        base = int(reserved)
        await connection.execute("SELECT setval('baton.journal_position_seq', $1)", base + CLAIMS * 3 // 2)
        await connection.execute(
            "SELECT setval('baton.fencing_token_seq', greatest($1, (SELECT last_value FROM baton.fencing_token_seq)))",
            CLAIMS,
        )
        values = (org.id, chain, base, CLAIMS, org.project_id, org.member_id)
        for statement in (part for part in SEED.split(";\n") if part.strip()):
            used = sorted({int(n) for n in re.findall(r"\$(\d+)", statement)})
            await connection.execute(renumbered(statement, used), *(values[n - 1] for n in used))
    return base + CLAIMS


def renumbered(statement: str, used: list[int]) -> str:
    """asyncpg binds $1…$n in order: a statement that uses some of the seed's values gets them renumbered."""
    return re.sub(r"\$(\d+)", lambda match: f"${used.index(int(match.group(1))) + 1}", statement)


async def test_a_past_position_over_three_pages_reads_each_page_edge_from_the_half_that_holds_it(
    context: ApplicationContext, own_database: BatonDatabase
) -> None:
    org = await create_organization(own_database)
    then = await seeded(own_database, org)
    async with own_database.connect() as connection:
        at_edges = await connection.fetch(
            "SELECT id::text AS id, state FROM baton.claims WHERE org_id = $1 AND id IN ($2::uuid, $3::uuid) ORDER BY id",
            org.id,
            "00000000-0000-7000-8000-000000000500",
            "00000000-0000-7000-8000-000000000501",
        )
    assert [row["state"] for row in at_edges] == ["released", "granted"]  # 500 granted at P only in its history

    answer = await verify(org, up_to=then, families=("claims",))

    assert (answer["agree"], answer["position"], answer["checked"]["claims"]) == (True, then, CLAIMS), answer
