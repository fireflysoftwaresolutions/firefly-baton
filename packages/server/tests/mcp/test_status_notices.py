"""``baton_status`` takes a session's notices only once every other part of its answer is read and fits the tool's
output schema: a notice is taken once, so a status that fails after taking it would lose it for good. That a status
that reads everything delivers each notice once is tested against the running server (test_handoffs_status.py).

The buses are the boundary here: each query the tool sends is answered by a fake that can fail on one of them.
"""

from __future__ import annotations

import datetime as dt
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from baton_server.coordination.application.commands import ListClaims
from baton_server.execution.application.commands import GetSession
from baton_server.handoffs.application.commands import ListHandoffs
from baton_server.identity.application.messages import GetMe
from baton_server.inbox.application.commands import ListInbox
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.dispatch import ContractBreachError
from baton_server.integration.mcp.fallback import BoardView, fallback_text
from baton_server.integration.mcp.tools.status import HOOKS_NOTE, StatusTools, session_line
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.mcp.support import caller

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
        if isinstance(query, GetSession):
            return self.session_body
        if isinstance(query, ListHandoffs | ListInbox):
            return {"items": []}
        raise AssertionError(f"unexpected query {type(query).__name__}")

    async def take_notices(self, call: ToolCall, session_id: uuid.UUID) -> list[dict[str, Any]]:
        self.taken.append(session_id)
        return []


class Heads:
    async def moment(self, principal: Any) -> tuple[dt.datetime, int]:
        return dt.datetime(2026, 1, 14, 9, 42, tzinfo=dt.UTC), 7


def status_tools(kit: Kit) -> StatusTools:
    return StatusTools(kit, Heads(), SimpleNamespace(public_url="https://baton.acme.example"))  # type: ignore[arg-type]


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
