"""The status tool's handoff requests about the reader's held claims (``waiting_for_me[].request``): the newest
handoff request the reader received about each held claim since it was granted, found on whichever page of the
received requests holds it, and no page read past the oldest grant."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from types import SimpleNamespace
from typing import Any

from baton_protocol.ids import encode
from baton_server.coordination.application.views import ClaimView
from baton_server.inbox.application.commands import ListRequests
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.tools.status import HANDOFF_REQUEST_PAGES, StatusTools
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.mcp.support import caller
from packages.server.tests.mcp.test_status_notices import CONTRACTS, Heads, RunSteps, Titles
from packages.server.tests.unit.coordination.builders import START, path_claim, session

PAGE = 200


def at(minutes: int) -> str:
    return (START + dt.timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


class Pages:
    """The received requests, newest first, ``PAGE`` per page; records each page asked for."""

    def __init__(self, requests: list[dict[str, Any]]) -> None:
        self.requests = requests
        self.asked: list[str | None] = []

    async def ask(self, query: Any) -> Any:
        assert isinstance(query, ListRequests)
        self.asked.append(query.cursor)
        start = int(query.cursor or 0)
        chunk = self.requests[start : start + PAGE]
        more = start + PAGE < len(self.requests)
        return {"items": chunk, "next_cursor": str(start + PAGE) if more else None}


def held_view(granted_minutes: int) -> ClaimView:
    claim = dataclasses.replace(
        path_claim(session("ana"), "study/market/**"), granted_at=START + dt.timedelta(minutes=granted_minutes)
    )
    return ClaimView(claim, {}, None, 0, None, None, START, False)


def request(subject: str, minutes: int, kind: str = "question") -> dict[str, Any]:
    return {
        "id": f"req_{uuid.uuid4().hex[:8]}",
        "kind": kind,
        "state": "open",
        "subject": subject,
        "created_at": at(minutes),
    }


def tools(kit: Pages) -> StatusTools:
    console = SimpleNamespace(public_url="https://baton.acme.example")
    return StatusTools(kit, Heads(), console, Titles(), RunSteps())  # type: ignore[arg-type]


def call() -> ToolCall:
    spec = Catalog.load(CONTRACTS).tool("baton_status")
    assert spec is not None
    return ToolCall(spec, caller(Scope.CLAIMS, Scope.INBOX), {})


async def test_a_handoff_request_past_the_first_page_of_received_requests_is_found() -> None:
    held = held_view(granted_minutes=0)
    subject = f"claim:{encode('clm', held.claim.id)}"
    newer = [request(f"item:T-{n}", 600 - n) for n in range(PAGE + 5)]  # a busy inbox, newest first
    asked = request(subject, 30, kind="handoff")
    kit = Pages([*newer, asked])

    found = await tools(kit)._handoff_requests(call(), [held])

    assert found == {held.claim.id: asked}
    assert kit.asked == [None, str(PAGE)]


async def test_no_page_is_read_past_the_oldest_grant() -> None:
    held = held_view(granted_minutes=500)
    older = [request(f"item:T-{n}", 450 - n) for n in range(PAGE * 3)]
    kit = Pages([request("item:T-new", 590), *older])

    found = await tools(kit)._handoff_requests(call(), [held])

    assert found == {}
    assert kit.asked == [None], "every request on the first page is older than the grant"


async def test_reading_stops_at_the_page_where_every_held_claim_found_its_request() -> None:
    held = held_view(granted_minutes=0)
    subject = f"claim:{encode('clm', held.claim.id)}"
    asked = request(subject, 900, kind="handoff")
    newer_than_the_grant = [request(f"item:T-{n}", 890 - n // 10) for n in range(PAGE * 3)]
    kit = Pages([asked, *newer_than_the_grant])

    found = await tools(kit)._handoff_requests(call(), [held])

    assert found == {held.claim.id: asked}
    assert kit.asked == [None], "the first page holds the only held claim's request"


async def test_a_request_that_no_page_holds_is_looked_for_on_a_bounded_number_of_pages() -> None:
    held = held_view(granted_minutes=0)
    newer_than_the_grant = [request(f"item:T-{n}", 900 - n // 100) for n in range(PAGE * (HANDOFF_REQUEST_PAGES + 3))]
    kit = Pages(newer_than_the_grant)

    found = await tools(kit)._handoff_requests(call(), [held])

    assert found == {}
    assert len(kit.asked) == HANDOFF_REQUEST_PAGES
