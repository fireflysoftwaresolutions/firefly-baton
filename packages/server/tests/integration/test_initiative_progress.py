"""AC-490 (R22.3) on PostgreSQL 17 through the running server: a project's item linked to an initiative with a reason
counts toward the initiative's progress.

The example is the Refunds initiative: four items Payments made for it, two of them done, and Payments' task on the
refund API, which the Ledger work needs too.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http
from packages.server.tests.mcp.test_who_does_what import join_team

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def sent(rest: Any, method: str, url: str, body: dict[str, Any], status: int = 200, **headers: str) -> Any:
    answer = await rest.request(method, url, json=body, headers={"Idempotency-Key": uuid.uuid4().hex, **headers})
    assert answer.status_code == status, (url, answer.status_code, answer.text[:400])
    return answer.json() if answer.content else {}


async def done(rest: Any, url: str, item: dict[str, Any]) -> None:
    transitions = f"{url}/v1/items/{item['id']}/transitions"
    await sent(rest, "POST", transitions, {"event": "start"})
    await sent(rest, "POST", transitions, {"event": "done"})


async def progress(rest: Any, url: str, initiative: dict[str, Any]) -> tuple[int, int]:
    """Done of all: the initiative's progress as getInitiative answers it."""
    read = await rest.get(f"{url}/v1/initiatives/{initiative['id']}")
    assert read.status_code == 200, read.text[:300]
    counts = read.json()["progress"]
    return counts["items_done"], counts["items_done"] + counts["items_open"]


async def test_a_projects_item_linked_with_a_reason_counts_toward_its_initiative(  # AC-490
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    await join_team(baton, organization)
    token = await issue(organization)
    url, payments = application.url, encode("prj", organization.project_id)
    async with http(token) as rest:
        refunds = await sent(
            rest,
            "POST",
            f"{url}/v1/initiatives",
            {"slug": f"refunds-{uuid.uuid4().hex[:6]}", "name": "Refunds", "projects": [payments]},
            201,
        )
        own = [
            await sent(
                rest,
                "POST",
                f"{url}/v1/items",
                {"type": "task", "title": title, "project": payments, "initiative": refunds["id"], "state": "ready"},
                201,
            )
            for title in ("Refund policy", "Refund emails", "Refund reports", "Refund audit")
        ]
        for item in own[:2]:
            await done(rest, url, item)
        t9 = await sent(
            rest,
            "POST",
            f"{url}/v1/items",
            {"type": "task", "title": "Refund API", "project": payments, "state": "ready"},
            201,
        )
        before = await progress(rest, url, refunds)
        item_url = f"{url}/v1/items/{t9['id']}"
        unexplained = await rest.patch(
            item_url, json={"initiative": refunds["id"]}, headers={"If-Match": f'"{t9["version"]}"'}
        )
        linked = await sent(
            rest,
            "PATCH",
            item_url,
            {"initiative": refunds["id"], "reason": "Ledger needs the refund API"},
            status=200,
            **{"If-Match": f'"{t9["version"]}"'},
        )
        counted = await progress(rest, url, refunds)
        await done(rest, url, linked)
        finished = await progress(rest, url, refunds)

    assert before == (2, 4)
    assert (unexplained.status_code, unexplained.json()["slug"]) == (422, "reason-required")
    assert linked["initiative"]["id"] == refunds["id"]
    assert counted == (2, 5)
    assert finished == (3, 5)
