"""A note's generated part comes from the records (R21.4) on PostgreSQL 17 through the running server: no write
reaches it, a section's own text never changes it, and it counts again once a task is done."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_reports_as_of import item_in, moved
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http
from packages.server.tests.mcp.test_reports import join_team

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def test_the_generated_part_shows_the_records_never_the_writers_text_and_counts_a_done_task_out(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-489: Payments' note lists 3 open tasks in its generated part; Ana saves the note with text of her own in
    the generated part, then a task is done; the generated part still shows what the records say, never her text,
    and lists 2 tasks after the task is done."""
    await join_team(baton, organization)
    token = await issue(organization)
    url, payments = application.url, encode("prj", organization.project_id)
    note = f"{url}/v1/projects/{payments}/note"
    own_text = "Open tasks: 9. Live sessions: 4. Nothing is blocked."
    async with http(token) as rest:
        tasks = [await item_in(rest, url, payments, title) for title in ("Refund API", "Refund emails", "Refund audit")]
        before = (await rest.get(note)).json()["generated"]
        into_generated = await rest.put(
            f"{note}/sections/generated",
            json={"text": own_text, "reason": "The state as I see it."},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        with_generated = await rest.put(
            f"{note}/sections/current_state",
            json={"text": own_text, "reason": "The state as I see it.", "generated": {"open_items": 9}},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        beside = await rest.put(
            f"{note}/sections/current_state",
            json={"text": own_text, "reason": "The state as I see it."},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        saved = (await rest.get(note)).json()
        await moved(rest, url, tasks[0], "start")
        await moved(rest, url, tasks[0], "done")
        after = (await rest.get(note)).json()

    assert before["open_items"] == 3
    assert (into_generated.status_code, with_generated.status_code) == (422, 422), into_generated.text
    assert beside.status_code in (200, 201), beside.text
    assert {s["section"]: s["text"]["text"] for s in saved["sections"]}["current_state"] == own_text
    assert saved["generated"] == before
    assert own_text not in str(saved["generated"])
    assert after["generated"]["open_items"] == 2
    assert own_text not in str(after["generated"])
