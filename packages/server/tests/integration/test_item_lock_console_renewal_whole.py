"""A person's own console actions keep their item lock, and an hour before it ends they hear it with Renew, through
the whole served application on PostgreSQL 17 (R24.2, R24.8, D149).

The lock runs on the database's clock, so the hours of Ben's day pass by hand: his lock's ``lease_end`` is moved to
where those hours leave it. The expiring-lock job (``ClaimSweeper.warn``) runs once, called here while the test holds
its cluster lock, so no tick of the application's own scheduler runs it a second time in the same minute.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from pyfly.scheduling.lock import DistributedLock
from sqlalchemy import text

from baton_protocol.ids import decode, encode
from baton_server.coordination.application.jobs import ClaimSweeper
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_console_claim_release import console_headers
from packages.server.tests.integration.test_step_approval_follow_up import granted_maintainer
from packages.server.tests.integration.units import in_unit
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

LOCK_TIME = dt.timedelta(hours=8)
WARNINGS = "baton.claim-warnings"


def _time(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


async def lock_ends_in(org: Organization, claim_id: uuid.UUID, left: dt.timedelta) -> dt.datetime:
    """Move the lock's end to ``left`` from the database's now, as the hours before it would; answers the new end."""
    moved: list[dt.datetime] = []

    async def move() -> None:
        async with unit_session() as session:
            moved.append(
                (
                    await session.execute(
                        text(
                            "UPDATE baton.claims SET lease_end = now() + :left WHERE org_id = :org AND id = :claim "
                            "RETURNING lease_end"
                        ),
                        {"left": left, "org": org.id, "claim": claim_id},
                    )
                ).scalar_one()
            )

    await in_unit(TransactionSettings(org.id, None, "hours-pass"), move)
    return moved[0]


@pytest_asyncio.fixture(loop_scope="module")
async def warnings_held(application: Running) -> AsyncIterator[None]:  # noqa: F811 - the fixture imported above
    """The expiring-lock job's cluster lock, held by the test: the scheduler's own ticks skip while it is held."""
    lock = application.bean(DistributedLock)
    for _ in range(100):
        if await lock.try_acquire(WARNINGS, 120):
            break
        await asyncio.sleep(0.1)  # a tick of the job holds it for the few milliseconds it runs
    else:
        pytest.fail("the expiring-lock job's lock stayed taken")
    try:
        yield
    finally:
        await lock.release(WARNINGS)


async def test_bens_comment_renews_his_lock_and_an_hour_before_it_ends_his_inbox_offers_renew(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    warnings_held: None,
    baton: Any,
) -> None:
    """AC-344: Ben starts DOC-3 in the console with no agent session; seven hours later (16:00) he comments on it, and
    his lock ends eight hours from then (00:00). At 23:00 the expiring-lock job runs: DOC-3 is in progress under his
    lock, and his inbox has one lock_expiring notice that the lock ends at 00:00, with Renew. He renews from it, and
    the lock ends eight hours from then (07:10); DOC-3 stays in progress."""
    await granted_maintainer(baton, organization, organization.member_id)
    console = await console_headers(application, organization)
    async with httpx.AsyncClient(base_url=application.url, headers=console, timeout=30) as ben:

        async def send(path: str, body: dict[str, Any], status: int) -> Any:
            answer = await ben.post(path, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
            assert answer.status_code == status, answer.text
            return answer.json()

        project = encode("prj", organization.project_id)
        item = await send("/v1/items", {"project": project, "type": "task", "title": "DOC-3 fee tables"}, 201)
        path = f"/v1/items/{item['id']}"
        started = await send(f"{path}/transitions", {"event": "start"}, 200)
        assert started["state"] == "in_progress"
        claim = decode(started["lock"]["claim"], "clm")

        await lock_ends_in(organization, claim, LOCK_TIME - dt.timedelta(hours=7))  # 16:00: an hour left
        await send(f"{path}/comments", {"text": "The fee tables need the Q3 rates."}, 201)
        commented = (await ben.get(path)).json()["lock"]
        assert commented["renewed_by"] == "action", commented
        assert (
            LOCK_TIME.total_seconds() - 60 <= commented["lease_end"]["seconds_remaining"] <= LOCK_TIME.total_seconds()
        )

        ends = await lock_ends_in(organization, claim, dt.timedelta(hours=1, seconds=1))  # 23:00: an hour left
        await application.bean(ClaimSweeper).warn()

        at_eleven = (await ben.get(path)).json()
        assert at_eleven["state"] == "in_progress"
        assert at_eleven["lock"]["claim"] == started["lock"]["claim"], "still under Ben's own lock"
        inbox = (await ben.get("/v1/inbox", params={"limit": 200})).json()["items"]
        notices = [one for one in inbox if one["kind"] == "lock_expiring"]
        assert len(notices) == 1, notices
        (notice,) = notices
        assert notice["ref"] == item["id"]
        assert _time(notice["ends_at"]) == ends, "the notice names when the lock ends"
        assert "renew" in notice["actions"]

        renewed = await send(f"{path}/lock:renew", {}, 200)
        assert renewed["state"] == "in_progress"
        left = renewed["lock"]["lease_end"]["seconds_remaining"]
        assert LOCK_TIME.total_seconds() - 60 <= left <= LOCK_TIME.total_seconds(), "eight hours from the renewal"
        assert _time(renewed["lock"]["lease_end"]["at"]) > ends + dt.timedelta(hours=6)
