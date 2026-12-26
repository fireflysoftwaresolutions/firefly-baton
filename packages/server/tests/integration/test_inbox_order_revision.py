"""Revision 0045 on a database that revision 0044 filled: ``inbox_items`` gains ``waiting_since`` and ``ends_at``,
the open items get them from the records they name (a hand-worked example per kind), and ``inbox_items_order_ix``,
built concurrently after the revision commits, is valid. It also gains a person's reason as a text of ``texts``
(D258, D259), which carries its author and which member erasure scrubs. Row-level security stays forced on the table.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization, migrate

BEFORE = "0044"
T0 = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.UTC)


def at(minutes: float) -> dt.datetime:
    return T0 + dt.timedelta(minutes=minutes)


async def text_in(connection: Any, org: Organization, body: str) -> uuid.UUID:
    text_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'note', $3, $4, $5, $6)",
        org.id,
        text_id,
        org.member_id,
        body,
        b"s" * 16,
        hashlib.sha256(b"s" * 16 + body.encode()).digest(),
    )
    return text_id


async def request(
    connection: Any,
    org: Organization,
    kind: str,
    *,
    created: dt.datetime,
    due: dt.datetime,
    state: str = "open",
    to_team: bool = False,
) -> uuid.UUID:
    request_id = uuid.uuid4()
    body = await text_in(connection, org, f"A {kind} request")
    answered = state == "answered"
    await connection.execute(
        "INSERT INTO baton.requests (org_id, id, kind, project_id, from_member_id, to_member_id, to_team_id, text_id, "
        "due_at, state, answered_by_member_id, answer_text_id, answered_at, created_at) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)",
        org.id,
        request_id,
        kind,
        org.project_id,
        org.member_id,
        None if to_team else org.member_id,
        org.team_id if to_team else None,
        body,
        due,
        state,
        org.member_id if answered else None,
        body if answered else None,
        created + dt.timedelta(minutes=10) if answered else None,
        created,
    )
    return request_id


async def item(
    connection: Any,
    org: Organization,
    member_id: uuid.UUID,
    kind: str,
    ref_type: str,
    ref_id: str,
    *,
    group_key: str | None = None,
    done: bool = False,
) -> uuid.UUID:
    item_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, project_id, group_key, summary, "
        "created_at, done_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 'An inbox item', $9, $10)",
        org.id,
        item_id,
        member_id,
        kind,
        ref_type,
        ref_id,
        org.project_id,
        group_key,
        at(30),
        at(40) if done else None,
    )
    return item_id


async def seed(database: BatonDatabase, org: Organization) -> dict[uuid.UUID, tuple[Any, Any]]:
    """What a release at 0044 left in one organization: open and done inbox items of every kind that names a time,
    and of kinds that name none. Answers each item's expected ``(waiting_since, ends_at)``, worked out by hand."""
    other = uuid.uuid4()
    expected: dict[uuid.UUID, tuple[Any, Any]] = {}
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Ben', $3)",
            org.id,
            other,
            f"ben@{org.slug}.test",
        )
        question = await request(connection, org, "question", created=at(0), due=at(120), to_team=True)
        handoff_request = await request(connection, org, "handoff", created=at(10), due=at(1440))
        answered = await request(connection, org, "handoff", created=at(5), due=at(240), state="answered")
        approval = await request(connection, org, "approval", created=at(15), due=at(180))
        handoff_id = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, "
            "receiver_member_id, context, expires_at, created_at) "
            "VALUES ($1, $2, $3, 'member', $4, 'member', $5, '{}'::jsonb, $6, $7)",
            org.id,
            handoff_id,
            org.project_id,
            other,
            org.member_id,
            at(360),
            at(20),
        )
        me = org.member_id
        req = lambda request_id: encode("req", request_id)  # noqa: E731
        lock = f"lock:{uuid.uuid4()}:2026-12-01T10:30:00.000000Z"
        rows = [
            # a question to a team: each member's copy ends when the request is due; nobody waits on a question
            ((me, "request", "request", req(question)), {"group_key": f"request:{question}"}, (None, at(120))),
            ((other, "request", "request", req(question)), {"group_key": f"request:{question}"}, (None, at(120))),
            # an open handoff request on my claims: its sender waits on me since it was sent
            ((me, "request", "request", req(handoff_request)), {}, (at(10), at(1440))),
            # an answered handoff request: nobody waits any more, but it was due at its time
            ((me, "request", "request", req(answered)), {}, (None, at(240))),
            ((me, "approval", "request", req(approval)), {}, (None, at(180))),
            ((me, "handoff", "handoff", encode("hof", handoff_id)), {}, (None, at(360))),
            # a lock warning ends when the lease it warns about ends, as its group key records
            ((me, "lock_expiring", "item", "T-0a1b2c3d4e5f"), {"group_key": lock}, (None, at(90))),
            ((me, "lock_expiring", "item", "T-0a1b2c3d4e5g"), {"group_key": "lock:unreadable"}, (None, None)),
            # decisions store no deadline; notices, mentions and assignments name nothing that ends
            ((me, "decision", "decision", encode("dec", uuid.uuid4())), {}, (None, None)),
            ((me, "notice", "request", req(question)), {}, (None, None)),
            ((me, "mention", "item", "T-0a1b2c3d4e5h"), {}, (None, None)),
            ((me, "assignment", "step", encode("stp", uuid.uuid4())), {}, (None, None)),
            # a request this organization does not hold, and a reference that is no request id
            ((me, "request", "request", req(uuid.uuid4())), {}, (None, None)),
            ((me, "request", "request", "req_not-a-typeid"), {}, (None, None)),
            # a done item keeps neither, even when what it names has both
            ((me, "request", "request", req(handoff_request)), {"done": True}, (None, None)),
        ]
        for (member_id, kind, ref_type, ref_id), extra, wanted in rows:
            expected[await item(connection, org, member_id, kind, ref_type, ref_id, **extra)] = wanted
    return expected


async def order_keys(database: BatonDatabase, org: Organization) -> dict[uuid.UUID, tuple[Any, Any]]:
    async with database.connect() as connection:
        rows = await connection.fetch(
            "SELECT id, waiting_since, ends_at FROM baton.inbox_items WHERE org_id = $1", org.id
        )
    return {row["id"]: (row["waiting_since"], row["ends_at"]) for row in rows}


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, list[Any]]:
    database = database_factory("baton_inbox_order", BEFORE)

    async def before() -> list[Any]:
        filled = []
        for _ in range(2):  # two organizations: row-level security is forced, so the backfill runs per organization
            org = await create_organization(database)
            filled.append((org, await seed(database, org)))
        return filled

    filled = database.run(before())
    migrate(database, arguments=("backfill_batch=1",))  # an item per transaction: the backfill crosses its batches
    return database, filled


async def test_open_items_get_who_waits_and_what_ends_from_the_records_they_name(upgraded: Any) -> None:
    database, filled = upgraded
    for org, expected in filled:
        assert await order_keys(database, org) == expected


async def test_the_order_index_is_valid_with_the_order_of_the_contract(upgraded: Any) -> None:
    database, _ = upgraded
    async with database.connect() as connection:
        index = await connection.fetchrow(
            "SELECT i.indisvalid, i.indisready, pg_get_indexdef(i.indexrelid) AS definition FROM pg_index i "
            "WHERE i.indexrelid = to_regclass('baton.inbox_items_order_ix')"
        )
    assert index is not None
    assert (index["indisvalid"], index["indisready"]) == (True, True)
    assert index["definition"] == (
        "CREATE INDEX inbox_items_order_ix ON baton.inbox_items USING btree "
        "(org_id, member_id, waiting_since, ends_at, created_at DESC, id) WHERE (done_at IS NULL)"
    )


async def test_the_new_columns_are_nullable_times_and_row_level_security_stays_forced(upgraded: Any) -> None:
    database, _ = upgraded
    async with database.connect() as connection:
        columns = await connection.fetch(
            "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_schema = 'baton' AND table_name = 'inbox_items' "
            "AND column_name IN ('waiting_since', 'ends_at', 'reason_text_id') ORDER BY column_name"
        )
        security = await connection.fetchrow(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = 'baton.inbox_items'::regclass"
        )
        leftovers = await connection.fetchval(
            "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'baton' AND p.proname IN ('baton_backfill_inbox_order', 'baton_typeid_uuid')"
        )
    assert [tuple(row) for row in columns] == [
        ("ends_at", "timestamp with time zone", "YES", None),
        ("reason_text_id", "uuid", "YES", None),
        ("waiting_since", "timestamp with time zone", "YES", None),
    ]
    assert (security["relrowsecurity"], security["relforcerowsecurity"]) == (True, True)
    assert leftovers == 0  # the backfill's procedure and its id decoder live only while it runs


async def reason_item(database: BatonDatabase, org: Organization, text_id: uuid.UUID) -> uuid.UUID:
    item_id = uuid.uuid4()
    async with database.transaction("baton_app", org.id, journaled=False) as connection:
        await connection.execute(
            "INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, summary, reason_text_id) "
            "VALUES ($1, $2, $3, 'break', 'item', 'T-0a1b2c3d4e5f', 'A break was taken', $4)",
            org.id,
            item_id,
            org.member_id,
            text_id,
        )
    return item_id


async def test_a_reason_is_a_text_of_the_items_organization(upgraded: Any) -> None:
    database, filled = upgraded
    (org, _), (other, _) = filled
    async with database.transaction("baton_app", org.id) as connection:
        mine = await text_in(connection, org, "Back after the review")
    async with database.transaction("baton_app", other.id) as connection:
        theirs = await text_in(connection, other, "Someone else's words")
    item_id = await reason_item(database, org, mine)
    with pytest.raises(asyncpg.ForeignKeyViolationError, match="inbox_items_reason_text_id_fk"):
        await reason_item(database, org, theirs)  # a text of another organization
    with pytest.raises(asyncpg.ForeignKeyViolationError, match="inbox_items_reason_text_id_fk"):
        await reason_item(database, org, uuid.uuid4())
    async with database.connect() as connection:
        author = await connection.fetchval(
            "SELECT t.author_member_id FROM baton.inbox_items i JOIN baton.texts t ON t.org_id = i.org_id "
            "AND t.id = i.reason_text_id WHERE i.org_id = $1 AND i.id = $2",
            org.id,
            item_id,
        )
    assert author == org.member_id  # the text carries its author, so erasure scrubs the reason with the rest


async def test_the_reason_reference_is_validated_after_the_upgrade(upgraded: Any) -> None:
    database, _ = upgraded
    async with database.connect() as connection:
        validated = await connection.fetchval(
            "SELECT convalidated FROM pg_constraint WHERE conrelid = 'baton.inbox_items'::regclass "
            "AND conname = 'inbox_items_reason_text_id_fk'"
        )
    assert validated is True
