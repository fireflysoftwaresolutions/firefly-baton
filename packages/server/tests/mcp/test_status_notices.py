"""``baton_status`` takes a session's notices only once every other part of its answer is read and fits the tool's
output schema: a notice is taken once, so a status that fails after taking it would lose it for good. That a status
that reads everything delivers each notice once is tested against the running server (test_handoffs_status.py).

The buses are the boundary here: each query the tool sends is answered by a fake that can fail on one of them.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.coordination.application.commands import ListClaims, WaitingBehind
from baton_server.execution.application.commands import GetSession
from baton_server.handoffs.application.commands import ListHandoffs
from baton_server.identity.application.messages import GetMe
from baton_server.inbox.application.commands import ListInbox
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.dispatch import ContractBreachError, require_answer_fits
from baton_server.integration.mcp.fallback import BoardView, fallback_text
from baton_server.integration.mcp.tools.status import HOOKS_NOTE, StatusTools, session_line
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import caller, connected, path_claim

CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"
SESSION = uuid.UUID("0193e1c0-0000-7000-8000-0000000000aa")


class Kit:
    """The tool kit with one live session; ``failing`` names the query type that fails, and ``session`` is the body
    the session read answers."""

    def __init__(self, *, failing: type | None = None, session: dict[str, Any] | None = None) -> None:
        self.failing = failing
        self.session_body = session or {"id": "ses_x", "state": "active", "hooks_state": "active"}
        self.taken: list[uuid.UUID] = []

    async def optional_session(self, call: ToolCall, *, project_id: uuid.UUID | None = None) -> uuid.UUID:
        return SESSION

    async def ask(self, query: Any) -> Any:
        if self.failing is not None and isinstance(query, self.failing):
            raise RuntimeError(f"{type(query).__name__} is down")
        if isinstance(query, GetMe):
            return SimpleNamespace(member=SimpleNamespace(time_zone="Europe/Madrid"))
        if isinstance(query, ListClaims):
            return Page(items=[], next_cursor=None)
        if isinstance(query, WaitingBehind):
            return {}
        if isinstance(query, GetSession):
            return self.session_body
        if isinstance(query, ListHandoffs | ListInbox):
            return {"items": []}
        raise AssertionError(f"unexpected query {type(query).__name__}")

    async def take_notices(self, call: ToolCall, session_id: uuid.UUID) -> list[dict[str, Any]]:
        self.taken.append(session_id)
        return []


class Titles:
    """The work context's titles read: these tests' handoffs name no items."""

    async def item_titles(self, principal: Any, refs: Any) -> dict[str, str]:
        raise AssertionError("no handoff names an item here")


class Heads:
    async def moment(self, principal: Any) -> tuple[dt.datetime, int]:
        return dt.datetime(2026, 1, 14, 9, 42, tzinfo=dt.UTC), 7


class RunSteps:
    """Execution's steps of sessions: the status names none (only the board does)."""

    async def run_steps_of_sessions(self, principal: Any, session_ids: Any) -> dict[Any, Any]:
        raise AssertionError("the status reads no run steps")


def status_tools(kit: Kit) -> StatusTools:
    console = SimpleNamespace(public_url="https://baton.acme.example")
    return StatusTools(kit, Heads(), console, Titles(), RunSteps())  # type: ignore[arg-type]


def status_call() -> ToolCall:
    spec = Catalog.load(CONTRACTS).tool("baton_status")
    assert spec is not None
    return ToolCall(spec, caller(Scope.CLAIMS, Scope.INBOX), {})


@pytest.mark.asyncio
async def test_a_status_whose_later_read_fails_leaves_the_notices_untaken() -> None:
    kit = Kit(failing=ListHandoffs)
    with pytest.raises(RuntimeError, match="is down"):
        await status_tools(kit).status(status_call())
    assert kit.taken == []


@pytest.mark.asyncio
async def test_a_status_whose_time_zone_read_fails_leaves_the_notices_untaken() -> None:
    kit = Kit(failing=GetMe)
    with pytest.raises(RuntimeError, match="is down"):
        await status_tools(kit).status(status_call())
    assert kit.taken == []


@pytest.mark.asyncio
async def test_a_status_that_breaks_its_output_schema_leaves_the_notices_untaken() -> None:
    kit = Kit(session={"id": 42})
    with pytest.raises(ContractBreachError):
        await status_tools(kit).status(status_call())
    assert kit.taken == []


def test_a_status_answer_with_a_field_its_schema_does_not_allow_names_the_tool_the_schema_and_the_field() -> None:
    """AC-249 (R48.1, R48.5): a build whose status answer carries a field its published schema does not allow fails
    naming the tool, the schema's document and version, and the field, and never the field's value."""
    answer = {"session": None, "claims": [], "notices": [], "conflicts_for_me": [], "pending_handoffs": []}
    with pytest.raises(ContractBreachError) as breach:
        require_answer_fits(status_call().spec, {**answer, "inbox_open": 0, "mood": "sunny"})
    assert str(breach.value) == "baton_status answers outside its output schema of mcp-tools.json 1.0.0 at /mood"
    assert "sunny" not in str(breach.value)


RESEARCH = {
    "id": "ses_x",
    "member": None,
    "host_kind": "mcp:claude-ai",
    "state": "active",
    "branch": None,
    "place": {
        "source": {"id": "src_x", "kind": "documents", "name": "Market study"},
        "part": {"kind": "section", "label": "Market sizing/Germany"},
    },
}


@pytest.mark.parametrize(
    ("place", "branch", "shown"),
    [
        (RESEARCH["place"], None, "Market sizing/Germany in Market study"),
        ({"source": {"id": "src_x", "kind": "dataset", "name": "sales.orders"}, "part": None}, None, "sales.orders"),
        (None, "main", "main"),
        (None, None, "-"),
    ],
)
def test_a_session_line_shows_where_the_session_works(place: Any, branch: str | None, shown: str) -> None:
    line = session_line({**RESEARCH, "place": place, "branch": branch})
    assert line.endswith(f"(active, {shown})")


def test_the_note_for_a_host_without_hooks_names_any_shared_work() -> None:
    assert "baton_claim" in HOOKS_NOTE
    assert "a document" in HOOKS_NOTE
    assert "a dataset" in HOOKS_NOTE
    assert "before editing" not in HOOKS_NOTE


@pytest.mark.parametrize(
    ("count", "more", "shown"), [(1, False, "1 more"), (3, False, "3 more"), (100, True, "100 or more")]
)
def test_the_status_says_when_the_inbox_holds_more_than_it_counted(count: int, more: bool, shown: str) -> None:
    view = BoardView(
        now=dt.datetime(2026, 1, 14, 9, 42, tzinfo=dt.UTC),
        zone="UTC",
        project=None,
        me=None,
        session=None,
        inbox_open=count,
        inbox_more=more,
    )
    assert f"\n{shown} open in your inbox (baton_inbox)." in fallback_text(view)


@pytest.mark.asyncio(loop_scope="module")
async def test_a_grant_from_the_queue_names_its_claim(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    """The live board shows the quiet-grant line from this notice: it names the claim granted."""
    ana = await issue(organization)
    ana_session = encode("ses", await start_session(ana, organization))
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    ben_session = encode("ses", await start_session(ben, organization))
    async with connected(application.url, ana, "2026-07-28") as client:
        held = await client.call_tool("baton_claim", {**path_claim(organization, "deck/q4/**"), "session": ana_session})
    async with connected(application.url, ben, "2026-07-28") as client:
        queued = await client.call_tool(
            "baton_claim", {**path_claim(organization, "deck/q4/intro.md", wait=True), "session": ben_session}
        )
    claim = (held.structured_content or {})["claim"]
    async with connected(application.url, ana, "2026-07-28") as client:
        await client.call_tool(
            "baton_release", {"session": ana_session, "claim": claim["id"], "fencing_token": claim["fencing_token"]}
        )
    async with connected(application.url, ben, "2026-07-28") as client:
        status = await client.call_tool("baton_status", {"session": ben_session})
    waiting = (queued.structured_content or {})["claim"]["id"]
    body = status.structured_content or {}
    (granted,) = [notice for notice in body["notices"] if notice["kind"] == "granted_from_queue"]
    (mine,) = [found for found in body["claims"] if found["id"] == waiting]
    assert granted["ref"] == waiting
    assert mine["state"] == "granted"
    # The notice commits with the grant, but its created_at is the unit's start (now()) and granted_at the claim
    # decision's clock_timestamp() (claims.md), so it may read a few milliseconds earlier: it is after the wait.
    assert dt.datetime.fromisoformat(granted["created_at"]) > dt.datetime.fromisoformat(mine["requested_at"])
