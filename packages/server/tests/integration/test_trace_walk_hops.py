"""How far one call walks the trace (R34.4), through the running server on PostgreSQL 17: from a commit traced up,
one hop or up to 5, paged, over the REST API the console reads and over the MCP trace tool. Ida's agent records the
commit in the activity A-1 on the item T-1; beyond them the ledger holds the decision D-3 on T-1 and Lea's approval
that D-3 informed, stored as the ledger stores its edges, 4 hops from the commit.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.shared.kernel.ids import uuid7
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_trace_edges import EdgeRow, insert_edges
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import connected, http, problem, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

Link = tuple[str, str, str]


async def commit_of_an_activity(url: str, token: str, org: Organization) -> tuple[str, dict[str, str]]:
    """Ida's agent works on T-1 in the activity A-1 and records the commit there; answers the commit's node and the
    nodes of T-1, A-1 and the session."""
    async with connected(url, token, "2026-07-28") as client:
        session = (await client.call_tool("baton_session", {})).structured_content or {}
        handle = session["session"]["id"]
        added = await client.call_tool(
            "baton_task_add",
            {"type": "task", "title": "Publish the fee tables", "project": encode("prj", org.project_id)},
        )
        item = (added.structured_content or {})["id"]
        started = await client.call_tool("baton_activity_start", {"session": handle, "item": item, "title": "A-1"})
        activity = (started.structured_content or {})["id"]
        sha = f"a1b2c3d{secrets.token_hex(17)[:33]}"
        details = {"repository": encode("src", org.source_id), "sha": sha, "branch": "main"}
        recorded = await client.call_tool(
            "baton_activity_record", {"session": handle, "activity": activity, "kind": "commit", "details": details}
        )
        assert not recorded.is_error, text_of(recorded)
    return f"commit:{sha}", {"item": f"item:{item}", "activity": f"activity:{activity}", "session": f"session:{handle}"}


def beyond(org: Organization, item: str) -> tuple[list[EdgeRow], dict[str, str]]:
    """What the ledger holds beyond T-1: the decision D-3 decided it, and Lea's approval came after D-3."""
    nodes = {"decision": f"decision:{encode('dec', uuid7())}", "approval": f"approval:{encode('apr', uuid7())}"}
    links = [
        (nodes["decision"], "baton:decides", item),
        (nodes["approval"], "wasInformedBy", nodes["decision"]),
    ]
    rows: list[EdgeRow] = []
    for frm, relation, to in links:
        from_type, from_id = frm.split(":", 1)
        to_type, to_id = to.split(":", 1)
        rows.append((from_type, from_id, relation, to_type, to_id, org.project_id))
    return rows, nodes


def links(page: dict[str, Any]) -> list[Link]:
    return [(edge["from"], edge["relation"], edge["to"]) for edge in page["edges"]]


async def rest_pages(url: str, token: str, node: str, hops: int, limit: int) -> list[list[Link]]:
    """Every page of the walk, ``limit`` edges a page, following ``next_cursor``."""
    pages: list[list[Link]] = []
    cursor: str | None = None
    async with http(token) as rest:
        while True:
            params: dict[str, Any] = {"node": node, "direction": "both", "hops": hops, "limit": limit}
            if cursor is not None:
                params["cursor"] = cursor
            answer = await rest.get(f"{url}/v1/trace", params=params)
            assert answer.status_code == 200, answer.text
            page = answer.json()
            pages.append(links(page))
            cursor = page["next_cursor"]
            if cursor is None:
                return pages


async def mcp_walk(client: Any, node: str, hops: int) -> list[Link]:
    """The whole walk through ``baton_trace``, page after page."""
    found: list[Link] = []
    cursor: str | None = None
    while True:
        arguments: dict[str, Any] = {"node": node, "direction": "both", "hops": hops}
        if cursor is not None:
            arguments["cursor"] = cursor
        called = await client.call_tool("baton_trace", arguments)
        assert not called.is_error, called
        page = called.structured_content or {}
        found += links(page)
        cursor = page.get("next_cursor")
        if cursor is None:
            return found


async def test_one_hop_reaches_only_the_commits_links_five_reach_leas_approval_page_by_page_and_six_are_refused(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-504: Ida walks the trace of the commit with 1 hop, with 5 hops in pages of 3, and with 6 hops, through the
    API and MCP. One hop answers only the records linked to the commit; 5 hops reach Lea's approval page by page, each
    edge once, as one page of them all does; 6 hops answer 422 on both surfaces; MCP returns the same records as the
    API. The console's History page sends this same walkTrace request (``history.spec.ts``)."""
    ida = await issue(organization)
    url = application.url
    commit, near = await commit_of_an_activity(url, ida, organization)
    rows, far = beyond(organization, near["item"])
    await insert_edges(baton, organization, rows)

    [one_hop] = await rest_pages(url, ida, commit, 1, 50)
    paged = await rest_pages(url, ida, commit, 5, 3)
    [whole] = await rest_pages(url, ida, commit, 5, 50)
    async with http(ida) as rest:
        six = await rest.get(f"{url}/v1/trace", params={"node": commit, "direction": "both", "hops": 6})
    async with connected(url, ida, "2026-07-28") as client:
        by_mcp_one = await mcp_walk(client, commit, 1)
        by_mcp_five = await mcp_walk(client, commit, 5)
        six_by_mcp = await client.call_tool("baton_trace", {"node": commit, "direction": "both", "hops": 6})

    assert {(commit, "wasGeneratedBy", near["activity"]), (commit, "wasGeneratedBy", near["session"])} <= set(one_hop)
    assert all(commit in (frm, to) for frm, _, to in one_hop), one_hop
    approval = (far["approval"], "wasInformedBy", far["decision"])
    assert approval not in one_hop
    assert len(paged) >= 3
    assert all(len(page) == 3 for page in paged[:-1])
    assert 1 <= len(paged[-1]) <= 3
    flat = [edge for page in paged for edge in page]
    assert flat == whole
    assert len(set(flat)) == len(flat)
    assert approval in flat
    assert (near["activity"], "used", near["item"]) in flat
    assert six.status_code == 422, six.text
    assert six_by_mcp.is_error
    assert problem(six_by_mcp)["status"] == 422
    assert by_mcp_one == one_hop
    assert by_mcp_five == whole
