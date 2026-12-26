"""The daily bound of a device's outage replays on the running server and PostgreSQL 17 (contracts/hooks.md "Replay",
C-BE-14): POST /v1/replay takes at most 10,000 events of one device a day, counted for every replica in the
database, so neither a long outage's buffer nor forged buffered times add more in a day.
"""

from __future__ import annotations

import datetime as dt
import math
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_hook_intervals_served import Desk, desk_of
from packages.server.tests.integration.test_session_intervals_served import INSTALL, buffered
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization = served.port, served.application, served.organization
issue, start_session = served.issue, served.start_session
__all__ = ["desk_of"]

DAILY_LIMIT = 10_000


async def test_the_10001st_replayed_event_of_a_device_in_a_day_is_refused_on_postgresql(
    baton: Any, organization: Organization, desk_of: Callable[..., Any]
) -> None:
    """Ana's laptop has replayed 9,999 events today. A replay of two more answers 429 rate-limited, waiting until the
    next UTC midnight, and records neither; a replay of one, the day's 10,000th, is accepted; the next, the 10,001st,
    is refused."""
    desk: Desk = await desk_of(organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE devices SET install_id_hash = $3 WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.device_id,
            bytes.fromhex(INSTALL),
        )
        now: dt.datetime = await connection.fetchval("SELECT now()")
        await connection.execute(
            "INSERT INTO replay_counts (org_id, device_id, day, events) "
            "VALUES ($1, $2, CAST(timezone('UTC', now()) AS date), $3)",
            organization.id,
            organization.device_id,
            DAILY_LIMIT - 1,
        )
    session = encode("ses", desk.session_id)
    at = now - dt.timedelta(minutes=1)

    async def replay(*seqs: int) -> Any:
        laptop = {"local_key": "laptop", "server_session": session, "events": [buffered(seq, at) for seq in seqs]}
        async with http(desk.token) as rest:
            return await rest.post(
                f"{desk.application.url}/v1/replay",
                json={"install_id_hash": INSTALL, "sessions": [laptop]},
                headers={"Idempotency-Key": uuid.uuid4().hex},
            )

    two, tenth_thousand, one_more = await replay(1, 2), await replay(1), await replay(2)

    midnight = dt.datetime.combine(now.astimezone(dt.UTC).date() + dt.timedelta(days=1), dt.time(), dt.UTC)
    assert (two.status_code, str(two.json().get("type", "")).rsplit("/", 1)[-1]) == (429, "rate-limited")
    assert abs(int(two.headers["Retry-After"]) - math.ceil((midnight - now).total_seconds())) <= 60
    assert (tenth_thousand.status_code, tenth_thousand.json()["accepted"]) == (200, 1)
    assert one_more.status_code == 429
    async with baton.transaction("baton_app", organization.id) as connection:
        recorded = await connection.fetch(
            "SELECT client_seq FROM client_events WHERE org_id = $1 AND session_id = $2 ORDER BY client_seq",
            organization.id,
            desk.session_id,
        )
        counted = await connection.fetchval(
            "SELECT events FROM replay_counts WHERE org_id = $1 AND device_id = $2",
            organization.id,
            organization.device_id,
        )
    assert ([row["client_seq"] for row in recorded], counted) == ([1], DAILY_LIMIT)
