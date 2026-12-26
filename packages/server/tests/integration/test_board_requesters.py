"""Who asks to take a page of board cards, on the real schema (``BoardCard.take_requested_by``, D403): the inbox's
open take requests of the page's units, oldest first, with each request's person and project, read by the table's
name in one statement whatever the page's size, now and as of a moment."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence import positions
from baton_server.shared.persistence.statements import unit_session
from baton_server.work.adapters.persistence.board import SqlBoard
from baton_server.work.application.ports import OpenTake
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_inbox_order_pages import captured
from packages.server.tests.integration.test_sign_in_schema import add_member
from packages.server.tests.integration.units import in_unit, slice_of

board = SqlBoard()
REQUESTS = re.compile(r"\bbaton\.requests(_history)?\b")
T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlBoard, pool_size=3) as made:
        yield made


def settings(org: Organization) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "board")


async def request(
    connection: Any,
    org: Organization,
    unit: str,
    asker: uuid.UUID,
    *,
    minutes: int,
    kind: str = "take",
    state: str = "open",
    project: uuid.UUID | None = None,
) -> None:
    """A request about ``unit`` from ``asker`` to the organization's member, opened ``minutes`` after T0."""
    text_id = uuid7()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'note', $3, 'I know these sources', $4, $5)",
        org.id,
        text_id,
        asker,
        b"s" * 16,
        b"c" * 32,
    )
    take = kind == "take"
    await connection.execute(
        "INSERT INTO baton.requests (org_id, id, kind, project_id, subject_ref, from_member_id, to_member_id, "
        "text_id, due_at, take_for, decider_basis, from_trust, state, created_at) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::timestamptz + interval '2 days', $10, $11, 'console', $12, $9)",
        org.id,
        uuid7(),
        kind,
        project or org.project_id,
        unit,
        asker,
        org.member_id,
        text_id,
        T0 + dt.timedelta(minutes=minutes),
        "person" if take else None,
        "accountable" if take else None,
        state,
    )


async def position_now(baton: Any, org: Organization) -> int:
    async with baton.connect() as connection:
        return int(
            await connection.fetchval("SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", org.id)
        )


async def test_a_pages_open_take_requests_come_in_one_statement_oldest_first(
    baton: Any, context: Any, organization: Organization
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        ben, lea = await add_member(connection, organization, "Ben"), await add_member(connection, organization, "Lea")
        other = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Treasury', $4)",
            organization.id,
            other,
            f"{organization.slug}/treasury",
            organization.team_id,
        )
        await request(connection, organization, "item:T-review000001", lea, minutes=5)
        await request(connection, organization, "item:T-review000001", ben, minutes=1, project=other)
        await request(connection, organization, "item:T-review000002", ben, minutes=2)
        await request(connection, organization, "item:T-review000002", lea, minutes=3, kind="approval")  # no take
        await request(connection, organization, "item:T-review000003", lea, minutes=4, state="withdrawn")  # closed
        await request(connection, organization, "item:T-elsewhere001", lea, minutes=6)  # not on the page
    units = ["item:T-review000001", "item:T-review000002", "item:T-review000003", "item:T-review000004"]

    with captured() as sent:
        found = await in_unit(settings(organization), lambda: board.open_take_requests(organization.id, units))

    assert found == {
        "item:T-review000001": [OpenTake(ben, other), OpenTake(lea, organization.project_id)],
        "item:T-review000002": [OpenTake(ben, organization.project_id)],
    }
    assert len([statement for statement, _ in sent if REQUESTS.search(statement)]) == 1
    assert await in_unit(settings(organization), lambda: board.open_take_requests(organization.id, [])) == {}


async def test_a_past_page_shows_the_take_requests_open_then(
    baton: Any, context: Any, organization: Organization
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        ben, lea = await add_member(connection, organization, "Ben"), await add_member(connection, organization, "Lea")
        await request(connection, organization, "item:T-review000001", ben, minutes=1)
    then = await position_now(baton, organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        await request(connection, organization, "item:T-review000001", lea, minutes=2)
        await request(connection, organization, "item:T-review000002", lea, minutes=3)
        await connection.execute(
            "UPDATE baton.requests SET state = 'withdrawn' WHERE org_id = $1 AND from_member_id = $2",
            organization.id,
            ben,
        )
    units = ["item:T-review000001", "item:T-review000002"]

    async def past() -> Any:
        async with unit_session() as session:
            moment = await positions.resolve(session, organization.id, then)
        with captured() as sent:
            found = await board.open_take_requests(organization.id, units, moment=moment)
        return found, sent

    found, sent = await in_unit(settings(organization), past, snapshot=True)
    now = await in_unit(settings(organization), lambda: board.open_take_requests(organization.id, units))

    assert found == {"item:T-review000001": [OpenTake(ben, organization.project_id)]}
    assert len([statement for statement, _ in sent if REQUESTS.search(statement)]) == 1
    assert now == {
        "item:T-review000001": [OpenTake(lea, organization.project_id)],
        "item:T-review000002": [OpenTake(lea, organization.project_id)],
    }
