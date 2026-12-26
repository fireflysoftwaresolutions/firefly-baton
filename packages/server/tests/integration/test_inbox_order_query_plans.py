# ruff: noqa: E501
# The reads are SQL, written as data-model.md writes them.
"""``listInbox``'s order (D196) at the v1 scale of NFR-6: revision 0045 on the data set as revision 0044 left it,
then the first page and keyset pages past each shape of cursor on ``inbox_items_order_ix``, for a member with 2,000
open items, as baton_app with the tenant policy on.

The upgrade must fill the order keys of every open item from the request, handoff or lock warning it names. Each page
must read the index in its order (no sort), scan no large table, stay inside its bound, and hold exactly the rows that
follow the cursor in the contract's order. The cursor carries ``waiting_since`` and ``ends_at``, either of which may
be null (nulls sort last), so the predicate after it has four shapes: :func:`after` writes them.

The data set (nfr6_data.sql) takes a few minutes to load, so these run only with ``BATON_NFR6=1``.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import migrate

pytestmark = [
    pytest.mark.nfr6,
    pytest.mark.skipif(os.environ.get("BATON_NFR6") != "1", reason="loads the NFR-6 data set: set BATON_NFR6=1"),
]

BEFORE = "0044"
ORG = uuid.UUID("0193f000-0000-7000-8000-00000000000a")
DATA = Path(__file__).with_name("nfr6_data.sql")
LARGE = 10_000
PAGE = 51  # a page of 50 and the row that tells whether another follows
WAITING, ENDING, OPEN, DONE = 40, 360, 2_000, 500
OLD_VERSION = uuid.UUID(int=0)  # the version every row of the data set carries (nfr6_data.sql)

ORDER = "ORDER BY waiting_since, ends_at, created_at DESC, id"
COLUMNS = "id, kind, summary, waiting_since, ends_at, created_at"
FIRST = f"SELECT {COLUMNS} FROM baton.inbox_items WHERE org_id = $1 AND member_id = $2 AND done_at IS NULL {ORDER} LIMIT {PAGE}"  # noqa: S608

REQUEST = (
    "INSERT INTO baton.requests (org_id, id, kind, from_member_id, to_member_id, text_id, due_at, state, created_at, "
    "sys_from_txn, sys_from_at) VALUES ($1, $2, $3, $4, $5, $6, $7, 'open', $8, $9, $8)"
)
HANDOFF = (
    "INSERT INTO baton.handoffs (org_id, id, sender_kind, sender_member_id, receiver_kind, receiver_member_id, context, "
    "expires_at, created_at, sys_from_txn, sys_from_at) VALUES ($1, $2, 'member', $3, 'member', $4, '{}'::jsonb, $5, $6, $7, $6)"
)
ITEM = (
    "INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, group_key, summary, created_at, done_at) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7, 'An inbox item', $8, $9)"
)


async def seed_busy_member(connection: Any, member: uuid.UUID) -> None:
    """A member with 2,000 open and 500 done items, written as the release at 0044 writes them (no order keys): 40
    open handoff requests on their claims, 360 items that end (questions, approvals, handoffs and lock warnings, three
    to an end time), and 1,600 notices, mentions and assignments; two items share each creation time."""
    now: dt.datetime = await connection.fetchval("SELECT now()")
    sender = await connection.fetchval("SELECT id FROM baton.members WHERE org_id = $1 ORDER BY id LIMIT 1", ORG)
    await connection.execute(
        "INSERT INTO baton.members (org_id, id, kind, status, display_name, email, sys_from_txn, sys_from_at) "
        "VALUES ($1, $2, 'person', 'active', 'Busy member', 'busy@acme.test', $3, $4)",
        ORG,
        member,
        OLD_VERSION,
        now - dt.timedelta(days=400),
    )
    text_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, body, salt, commitment) "
        "VALUES ($1, $2, 'text', 'Please look at this', $3, sha256('Please look at this'::bytea))",
        ORG,
        text_id,
        b"s" * 16,
    )
    requests, handoffs, items = [], [], []
    for g in range(1, OPEN + DONE + 1):
        created = now - dt.timedelta(days=30) + (g // 2) * dt.timedelta(minutes=10)
        done = now if g > OPEN else None
        ends = now + (g % 130) * dt.timedelta(hours=1)
        kind, ref_type, ref_id, group_key = (
            ("notice", "mention", "assignment", "informed")[g % 4],
            "item",
            f"T-{g:012d}",
            None,
        )
        if g <= WAITING + ENDING:
            record = uuid.uuid4()
            shape = "handoff_request" if g <= WAITING else ("question", "approval", "handoff", "lock")[g % 4]
            if shape in {"handoff_request", "question", "approval"}:
                asked = now - dt.timedelta(days=3) + g * dt.timedelta(hours=1)
                request_kind = "handoff" if shape == "handoff_request" else shape
                requests.append((ORG, record, request_kind, sender, member, text_id, ends, asked, OLD_VERSION))
                kind, ref_type, ref_id = (
                    ("approval" if shape == "approval" else "request"),
                    "request",
                    encode("req", record),
                )
            elif shape == "handoff":
                handoffs.append((ORG, record, sender, member, ends, created, OLD_VERSION))
                kind, ref_type, ref_id = "handoff", "handoff", encode("hof", record)
            else:
                kind, group_key = "lock_expiring", f"lock:{record}:{format_time(ends)}"
        items.append((ORG, uuid.uuid4(), member, kind, ref_type, ref_id, group_key, created, done))
    await connection.executemany(REQUEST, requests)
    await connection.executemany(HANDOFF, handoffs)
    await connection.executemany(ITEM, items)


def after(cursor: dict[str, Any]) -> tuple[str, list[Any]]:
    """The predicate of the rows after ``cursor`` in ``waiting_since, ends_at`` (ascending, nulls last), then
    ``created_at`` descending, then ``id``, and its arguments from ``$3`` on: one shape for each of ``waiting_since``
    and ``ends_at`` being null or not. A null key bounds the scan (``IS NULL`` is an index condition); with both null
    the redundant ``created_at <= $c`` starts the index range at the cursor, as shared/persistence/pages.py does."""
    arguments: list[Any] = []

    def slot(value: Any) -> str:
        arguments.append(value)
        return f"${len(arguments) + 2}"

    waiting, ending = cursor["waiting_since"], cursor["ends_at"]
    w = slot(waiting) if waiting is not None else ""
    e = slot(ending) if ending is not None else ""
    c, i = slot(cursor["created_at"]), slot(cursor["id"])
    newer = f"(created_at < {c} OR (created_at = {c} AND id > {i}))"
    if waiting is None and ending is None:
        return f"waiting_since IS NULL AND ends_at IS NULL AND created_at <= {c} AND {newer}", arguments
    if waiting is None:
        return f"waiting_since IS NULL AND (ends_at > {e} OR ends_at IS NULL OR (ends_at = {e} AND {newer}))", arguments
    same_wait = (
        f"ends_at IS NULL AND {newer}"
        if ending is None
        else f"(ends_at > {e} OR ends_at IS NULL OR (ends_at = {e} AND {newer}))"
    )
    return f"(waiting_since > {w} OR waiting_since IS NULL OR (waiting_since = {w} AND {same_wait}))", arguments


def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [node]
    for child in node.get("Plans", []):
        nodes.extend(walk(child))
    return nodes


def plan_lines(node: dict[str, Any], depth: int = 0) -> str:
    conditions = " ".join(f"[{key}: {node[key]}]" for key in ("Index Cond", "Filter") if key in node)
    line = (
        f"{'  ' * depth}{node['Node Type']} {node.get('Index Name') or node.get('Relation Name') or ''} "
        f"rows={node.get('Actual Rows')} removed={node.get('Rows Removed by Filter', 0)} "
        f"hit={node.get('Shared Hit Blocks')} read={node.get('Shared Read Blocks')} ms={node.get('Actual Total Time')} {conditions}"
    )
    return "\n".join([line, *(plan_lines(child, depth + 1) for child in node.get("Plans", []))])


@pytest.fixture(scope="module")
def nfr6(database_factory: Any) -> Any:
    database = database_factory("baton_nfr6_inbox", BEFORE)
    member = uuid.uuid4()

    async def before() -> None:
        async with database.connect() as connection:
            await connection.execute(DATA.read_text(encoding="utf-8"), timeout=1800)
            async with connection.transaction():
                await connection.execute("SET LOCAL session_replication_role = replica")  # loaded as a restore loads
                await seed_busy_member(connection, member)
            await connection.execute("VACUUM ANALYZE", timeout=1800)

    async def after_upgrade() -> tuple[set[str], list[dict[str, Any]], dict[str, int]]:
        async with database.connect() as connection:
            await connection.execute("VACUUM ANALYZE baton.inbox_items", timeout=1800)
            ordered = [dict(row) for row in await connection.fetch(FIRST.replace(f"LIMIT {PAGE}", ""), ORG, member)]
            counts = dict(
                await connection.fetchrow(
                    "SELECT count(*) FILTER (WHERE member_id = $2 AND waiting_since IS NOT NULL) AS waiting, "
                    "count(*) FILTER (WHERE member_id = $2 AND ends_at IS NOT NULL) AS ending, "
                    "count(*) FILTER (WHERE member_id <> $2 AND (waiting_since IS NOT NULL OR ends_at IS NOT NULL)) AS others, "
                    "count(*) AS items FROM baton.inbox_items WHERE org_id = $1",
                    ORG,
                    member,
                )
            )
            large = {
                row["relname"]
                for row in await connection.fetch(
                    "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'baton' AND c.relkind = 'r' AND c.reltuples > $1",
                    LARGE,
                )
            }
        return large, ordered, counts

    database.run(before())
    started = time.perf_counter()
    migrate(database)  # 0045: the columns, the backfill of every organization, then the concurrent build
    seconds = time.perf_counter() - started
    large, ordered, counts = database.run(after_upgrade())
    return database, member, large, ordered, {**counts, "upgrade_ms": round(seconds * 1000)}


async def test_the_upgrade_fills_the_order_keys_of_the_open_items_of_the_data_set(
    nfr6: Any, record_property: Callable[[str, object], None]
) -> None:
    _, _, _, ordered, counts = nfr6
    record_property("upgrade_ms", counts["upgrade_ms"])
    record_property("items", counts["items"])
    assert (counts["waiting"], counts["ending"], counts["others"]) == (WAITING, WAITING + ENDING, 0)
    assert len(ordered) == OPEN
    assert [row["waiting_since"] is not None for row in ordered[: WAITING + 1]] == [True] * WAITING + [False]
    assert [row["ends_at"] is not None for row in ordered[WAITING : WAITING + ENDING + 1]] == [True] * ENDING + [False]


PAGES: list[tuple[str, Callable[[list[dict[str, Any]]], int | None]]] = [
    ("first page", lambda ordered: None),
    ("after a waiting item", lambda ordered: WAITING // 2 - 1),
    ("after a null waiting_since, an item that ends", lambda ordered: WAITING + ENDING // 2 - 1),
    ("after a null waiting_since and a null ends_at, deep", lambda ordered: OPEN - 100 - 1),
]


@pytest.mark.parametrize(("name", "position"), PAGES, ids=[name for name, _ in PAGES])
async def test_an_inbox_page_reads_the_order_index_in_order_and_holds_the_rows_after_the_cursor(
    nfr6: Any,
    name: str,
    position: Callable[[list[dict[str, Any]]], int | None],
    record_property: Callable[[str, object], None],
) -> None:
    database, member, large, ordered, _ = nfr6
    assert len(ordered) == OPEN
    at = position(ordered)
    if at is None:
        sql, arguments = FIRST, [ORG, member]
        wanted = ordered[:PAGE]
    else:
        predicate, extra = after(ordered[at])
        sql = f"SELECT {COLUMNS} FROM baton.inbox_items WHERE org_id = $1 AND member_id = $2 AND done_at IS NULL AND {predicate} {ORDER} LIMIT {PAGE}"  # noqa: S608
        arguments = [ORG, member, *extra]
        wanted = ordered[at + 1 : at + 1 + PAGE]
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL jit = off")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(ORG))
        rows = [dict(row) for row in await connection.fetch(sql, *arguments)]  # warms the cache once, too
        document = json.loads(await connection.fetchval(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}", *arguments))
    plan = document[0]
    nodes = walk(plan["Plan"])
    described = [
        f"{node['Node Type']} {node.get('Index Name') or node.get('Relation Name') or ''}".strip() for node in nodes
    ]
    record_property("execution_ms", round(plan["Execution Time"], 3))
    record_property("planning_ms", round(plan["Planning Time"], 3))
    record_property("plan", plan_lines(plan["Plan"]))
    assert [row["id"] for row in rows] == [row["id"] for row in wanted]  # the keyset page is the OFFSET page
    assert "inbox_items_order_ix" in {node.get("Index Name") for node in nodes}, described
    assert not any(node["Node Type"] in {"Sort", "Incremental Sort"} for node in nodes), described
    assert not {node.get("Relation Name") for node in nodes if "Seq Scan" in node["Node Type"]} & large, described
    assert plan["Execution Time"] < 10, (plan["Execution Time"], described)
