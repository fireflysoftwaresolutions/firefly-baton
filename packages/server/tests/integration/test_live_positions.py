"""The journal position on live events, on PostgreSQL 17 (contracts/events.md, "Live stream"): the event of a journal
entry carries its transaction's position as ``batonposition``, the position a client then passes as
``min_position``; an event beyond the journal keeps it null."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext
from sqlalchemy import text

from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.live import LiveEvent, LiveEventRepository, LiveEventWriter
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.units import in_unit, slice_of


@pytest.fixture
async def data(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, LiveEventRepository, LiveEventWriter, pool_size=3) as context:
        yield context


def journal_event(chain: str, seq: int) -> dict[str, Any]:
    return {"specversion": "1.0", "batonchain": chain, "batonseq": seq, "batontrust": "verified"}


async def test_a_journal_entrys_live_event_carries_its_transactions_position_and_a_warning_none(
    baton: Any, data: ApplicationContext, organization: Any
) -> None:
    writer = data.get_bean(LiveEventWriter)
    audience = f"project:{organization.project_id}"
    chain = f"chn_{uuid.uuid4().hex[:26]}"

    async def work() -> None:
        async with unit_session() as session:  # the unit writes, so it ends with a journal entry and its position
            await session.execute(text("SELECT txid_current()"))
        await writer.append(
            LiveEvent(organization.id, organization.project_id, audience, "claim.granted", journal_event(chain, 7))
        )
        warning = {
            "specversion": "1.0",
            "batonchain": None,
            "batonseq": None,
            "batontrust": None,
            "batonposition": None,
        }
        await writer.append(
            LiveEvent(organization.id, organization.project_id, audience, "claim.lease_warning", warning)
        )

    await in_unit(TransactionSettings(organization.id, organization.member_id, "live"), work)
    async with baton.transaction("baton_app", organization.id) as connection:
        position = await connection.fetchval(
            "SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", organization.id
        )
        rows = await connection.fetch(
            "SELECT type, (event->>'batonposition')::bigint AS position FROM baton.live_events "
            "WHERE org_id = $1 ORDER BY id",
            organization.id,
        )
    assert position is not None
    assert [(row["type"], row["position"]) for row in rows] == [
        ("claim.granted", position),
        ("claim.lease_warning", None),
    ]
