"""``listInbox``'s order (D196) through ``SqlInbox`` on PostgreSQL 17 with the tenant policy on: who waits on the
reader first, then what ends first, then the rest newest first, the id last. Every keyset page, past a cursor of each
of the four shapes the nullable ``waiting_since`` and ``ends_at`` give it, holds the rows the same page read with
``OFFSET`` holds; the Done tab stays newest first; the keys are stored with an item and cleared when it is done; and
the open lock warnings of one claim are found for a renewal to close. With scans and sorts priced out, every page's
statement reads ``inbox_items_order_ix`` in its order: the order the repository writes is the index's.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from pyfly.context import ApplicationContext
from sqlalchemy import Engine, event

from baton_protocol.canonical import format_time
from baton_server.inbox.adapters.persistence.inbox import SqlInbox
from baton_server.inbox.application.ports import InboxQuery
from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.shared.kernel.pagination import Cursor, PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)
OFFSET_PAGE = (
    "SELECT id FROM baton.inbox_items WHERE org_id = $1 AND member_id = $2 AND done_at IS NULL "
    "ORDER BY waiting_since, ends_at, created_at DESC, id LIMIT $3 OFFSET $4"
)

inbox = SqlInbox()


@pytest.fixture
async def inbox_context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlInbox, pool_size=3) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "inbox")


async def run(org: Any, work: Any) -> Any:
    return await in_unit(settings(org), work)


def at(minutes: int = 0, *, hours: int = 0) -> dt.datetime:
    return T0 + dt.timedelta(minutes=minutes, hours=hours)


def item(org: Any, number: int, created: dt.datetime, **changes: Any) -> InboxItem:
    values: dict[str, Any] = {
        "id": uuid.UUID(int=number, version=4),
        "org_id": org.id,
        "member_id": org.member_id,
        "kind": InboxKind.NOTICE,
        "ref_type": "item",
        "ref_id": f"T-{number:012d}",
        "project_id": None,
        "summary": f"item {number}",
        "created_at": created,
    }
    values.update(changes)
    return InboxItem(**values)


def number(found: InboxItem | uuid.UUID) -> int:
    return (found.id if isinstance(found, InboxItem) else found).int & 0xFFFF


async def other_member(baton: Any, org: Any) -> uuid.UUID:
    member = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Bea')",
            org.id,
            member,
        )
    return member


async def seed(baton: Any, org: Any) -> None:
    """Open items of every shape, with ties on each key, two done items (one still carrying an end, as an item the
    previous release marked done keeps it) and another member's item that waits."""
    bea = await other_member(baton, org)
    waiting = {"kind": InboxKind.REQUEST, "ref_type": "request"}
    made = [
        item(org, 1, at(1), waiting_since=T0, ends_at=at(hours=5), **waiting),
        item(org, 2, at(1), waiting_since=T0, ends_at=at(hours=5), **waiting),  # ties item 1 up to its id
        item(org, 3, at(2), waiting_since=T0, **waiting),
        item(org, 4, at(3), waiting_since=at(1), **waiting),
        item(org, 5, at(0), waiting_since=at(1), ends_at=at(hours=2), **waiting),
        item(org, 6, at(4), ends_at=at(hours=1), kind=InboxKind.APPROVAL),
        item(org, 7, at(4), ends_at=at(hours=1), kind=InboxKind.HANDOFF),  # ties item 6 up to its id
        item(org, 8, at(5), ends_at=at(hours=1), kind=InboxKind.LOCK_EXPIRING),
        item(org, 9, at(1), ends_at=at(hours=3), kind=InboxKind.APPROVAL),
        item(org, 10, at(9)),
        item(org, 11, at(9), kind=InboxKind.MENTION),  # ties item 10 up to its id
        item(org, 12, at(8)),
        item(org, 13, at(1)),
        item(org, 14, at(20), ends_at=at(hours=1), done_at=at(30), kind=InboxKind.APPROVAL),
        item(org, 15, at(30), done_at=at(31)),
        item(org, 16, at(0), member_id=bea, waiting_since=T0, **waiting),
    ]

    async def add() -> None:
        for each in made:
            await inbox.add(each)

    await run(org, add)


OPEN_ORDER = [1, 2, 3, 5, 4, 8, 6, 7, 9, 10, 11, 12, 13]
"""Worked out by hand: waiting since T0 (ending at five hours, then not ending), since a minute later (ending, then
not), then ending at one hour (newest first, the id breaking the tie), at three hours, then the rest newest first."""


async def offset_page(baton: Any, org: Any, limit: int, offset: int) -> list[int]:
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(OFFSET_PAGE, org.id, org.member_id, limit, offset)
    return [number(row["id"]) for row in rows]


def shape(cursor: str) -> tuple[bool, bool]:
    """Whether the cursor's ``waiting_since`` and ``ends_at`` are set: one of the four predicates after it."""
    waiting_since, ends_at, _ = Cursor.decode(cursor).keys
    return waiting_since is not None, ends_at is not None


@pytest.mark.parametrize("limit", [1, 2, 3, 5])
async def test_every_open_page_past_each_shape_of_cursor_is_the_page_offset_reads(
    baton: Any, inbox_context: Any, organization: Any, limit: int
) -> None:
    await seed(baton, organization)
    query = InboxQuery(member_id=organization.member_id, done=False)
    seen, shapes, cursor = [], set(), None
    while True:
        page = await run(
            organization, lambda cursor=cursor: inbox.list(organization.id, query, PageRequest.of(limit, cursor))
        )
        assert [number(found) for found in page.items] == await offset_page(baton, organization, limit, len(seen))
        seen += [number(found) for found in page.items]
        if page.next_cursor is None:
            break
        shapes.add(shape(page.next_cursor))
        cursor = page.next_cursor
    assert seen == OPEN_ORDER
    if limit == 1:  # a boundary after every row: each of the four predicates ran
        assert shapes == {(True, True), (True, False), (False, True), (False, False)}


async def test_the_done_tab_stays_newest_first_whatever_ends_a_done_item_kept(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    await seed(baton, organization)
    query = InboxQuery(member_id=organization.member_id, done=True)
    first = await run(organization, lambda: inbox.list(organization.id, query, PageRequest.of(1, None)))
    assert [number(found) for found in first.items] == [15]
    assert first.next_cursor is not None
    assert Cursor.decode(first.next_cursor).keys == (at(30).isoformat(),)  # the one-key cursor it always had
    rest = await run(organization, lambda: inbox.list(organization.id, query, PageRequest.of(1, first.next_cursor)))
    assert ([number(found) for found in rest.items], rest.next_cursor) == ([14], None)


async def test_an_item_keeps_its_order_keys_and_loses_them_once_done(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    waiting = item(
        organization, 21, at(0), waiting_since=at(-5), ends_at=at(hours=4), kind=InboxKind.REQUEST, ref_type="request"
    )
    await run(organization, lambda: inbox.add(waiting))
    stored = await run(organization, lambda: inbox.get(organization.id, waiting.id))
    assert (stored.waiting_since, stored.ends_at) == (at(-5), at(hours=4))
    stored.mark_done(at(10))
    await run(organization, lambda: inbox.save(stored))
    done = await run(organization, lambda: inbox.get(organization.id, waiting.id))
    assert (done.done_at, done.waiting_since, done.ends_at) == (at(10), None, None)


async def test_the_open_lock_warnings_of_one_claim_and_holder_are_found(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    bea = await other_member(baton, organization)
    claim, other_claim = uuid.uuid4(), uuid.uuid4()

    def warning(number_: int, claim_id: uuid.UUID, end: dt.datetime, **changes: Any) -> InboxItem:
        return item(
            organization,
            number_,
            at(number_),
            kind=InboxKind.LOCK_EXPIRING,
            group_key=f"lock:{claim_id}:{format_time(end)}",
            ends_at=end,
            **changes,
        )

    made = [
        warning(31, claim, at(hours=1)),
        warning(32, claim, at(hours=9)),
        warning(33, claim, at(hours=1), done_at=at(40)),
        warning(34, other_claim, at(hours=1)),
        warning(35, claim, at(hours=1), member_id=bea),
        item(organization, 36, at(36), group_key=f"lock:{claim}:{format_time(at(hours=1))}"),  # not a warning
    ]

    async def add() -> None:
        for each in made:
            await inbox.add(each)

    await run(organization, add)
    found = await run(organization, lambda: inbox.open_lock_warnings(organization.id, organization.member_id, claim))
    assert sorted(number(each) for each in found) == [31, 32]


@contextmanager
def captured() -> Iterator[list[tuple[str, tuple[Any, ...]]]]:
    """Every statement the block sends, with its arguments, as the asyncpg driver gets them."""
    sent: list[tuple[str, tuple[Any, ...]]] = []

    def record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        sent.append((statement, tuple(parameters or ())))

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield sent
    finally:
        event.remove(Engine, "before_cursor_execute", record)


def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    return [node, *(found for child in node.get("Plans", []) for found in walk(child))]


async def test_every_open_page_reads_the_order_index_in_its_order(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    await seed(baton, organization)
    query = InboxQuery(member_id=organization.member_id, done=False)
    pages: list[tuple[str, tuple[Any, ...]]] = []
    cursor = None
    while True:
        with captured() as sent:
            page = await run(
                organization, lambda cursor=cursor: inbox.list(organization.id, query, PageRequest.of(1, cursor))
            )
        (statement,) = [(sql, args) for sql, args in sent if "FROM baton.inbox_items" in sql and "ORDER BY" in sql]
        pages.append(statement)
        if page.next_cursor is None:
            break
        cursor = page.next_cursor
    assert len(pages) == len(OPEN_ORDER)
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL enable_seqscan = off")  # the table is small: price the scan out
        await connection.execute("SET LOCAL enable_sort = off")  # a sort stays only when no index gives the order
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
        for sql, arguments in pages:
            document = json.loads(await connection.fetchval(f"EXPLAIN (FORMAT JSON) {sql}", *arguments))
            nodes = walk(document[0]["Plan"])
            described = [f"{node['Node Type']} {node.get('Index Name') or ''}".strip() for node in nodes]
            assert "inbox_items_order_ix" in {node.get("Index Name") for node in nodes}, (sql, described)
            assert not any("Sort" in node["Node Type"] for node in nodes), (sql, described)
