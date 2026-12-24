"""A project's report over 14 days and the overview, through the running server on PostgreSQL 17 (R31.3, R31.4,
R27.3): the pricing study finished 12 tasks, has 3 blocked and handed work over twice in the window; its session
posted a status block and wrote its log line, and one task waits in Now.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_live_as_of import session_in_project
from packages.server.tests.integration.test_reports_as_of import item_in, rows_of, sent
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http
from packages.server.tests.mcp.test_reports import join_team

pytestmark = pytest.mark.asyncio(loop_scope="module")

STATUS = "- **Done:** coded the twelve interviews\n- **Next:** the price ladder"


async def test_the_14_day_report_counts_done_and_blocked_work_with_its_health_and_the_overview_lists_the_project(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-114 (in part: the report has no count of the window's handoffs): 12 items done and 3 blocked in the last
    14 days give a report with those counts, health off track and its reason naming them; the overview lists the
    project with its status, priority, Now count, latest status block and last session line."""
    await join_team(baton, organization)
    token = await issue(organization)
    ben = await add_member(baton, organization, "Ben")
    url, study = application.url, encode("prj", organization.project_id)
    async with http(token) as rest:
        done = [await item_in(rest, url, study, f"Code interview {n}", "start", "done") for n in range(1, 13)]
        blocked = []
        for n in range(1, 4):
            item = await item_in(rest, url, study, f"Price point {n}")
            await sent(rest, f"{url}/v1/items/{item}/transitions", {"event": "block", "reason": "waiting for data"})
            blocked.append(item)
        for n in range(2):
            await sent(
                rest,
                f"{url}/v1/handoffs",
                {
                    "receiver": {"kind": "member", "member": encode("mbr", ben.member_id)},
                    "project": study,
                    "context": {"current_state": f"Batch {n} coded.", "next_steps": "Check the ladder."},
                },
            )
        await sent(
            rest, f"{url}/v1/items", {"type": "task", "title": "Draft the ladder", "project": study, "bucket": "now"}
        )
        session = await session_in_project(application, token, organization)
        await sent(rest, f"{url}/v1/sessions/{session}/status", {"text": STATUS})
        await sent(rest, f"{url}/v1/session-log", {"project": study, "outcome": "coded the last interviews"})
        report = await rest.get(f"{url}/v1/reports/project", params={"project": study, "days": 14})
        overview = await rest.get(f"{url}/v1/reports/overview")
    assert (report.status_code, overview.status_code) == (200, 200), (report.text, overview.text)

    body = report.json()
    assert (body["days"], body["progress"]["done"], len(body["blockers"])) == (14, 12, 3), body
    assert sorted(body["done"]) == sorted(done)
    assert sorted(body["blockers"]) == sorted(blocked)
    assert body["health"] == "off_track"
    assert "3 blocked against 0 in progress" in body["health_reason"], body["health_reason"]
    row = next(row for row in rows_of(overview.json()).values() if row["project"]["id"] == study)
    assert (row["project"]["status"], row["project"]["priority"], row["now_count"]) == ("active", "normal", 1), row
    assert row["latest_status"]["text"]["text"] == STATUS
    assert row["last_session"]["outcome"]["text"] == "coded the last interviews"
