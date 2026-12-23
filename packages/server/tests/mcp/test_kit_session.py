"""``ToolKit.session`` when the session a call leaves out resolves to one the caller cannot act in (contracts/mcp.md
"Sessions"): a session of the caller's member on a device that is not the caller's is not its session, so the call
answers ``session-required`` (a person outside any session goes on with none, ``optional_session``), never acting in
that session and its agent.

The query bus, the command gateway and execution's binding are the boundary here: the query bus resolves the
member's only live session, and execution refuses to bind it, as ``SessionService.act_in`` does for a caller with no
session and no device of its own.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest

from baton_protocol.problems import ProblemType
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.tools.kit import ToolKit
from baton_server.shared.kernel.errors import DomainError, NotFound
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.shared.web.commands import Answer
from packages.server.tests.mcp.support import caller

CATALOG = Catalog.load(Path(__file__).resolve().parents[4] / "contracts")
LAPTOP_SESSION = uuid.UUID("0193e1c0-0000-7000-8000-0000000000c1")


class Queries:
    """``ResolveSession`` finds the member's only live session, on the member's laptop."""

    async def query(self, query: Any) -> uuid.UUID:
        return LAPTOP_SESSION


class Gateway:
    def __init__(self) -> None:
        self.touched: list[Any] = []

    async def run(self, command: Any, render: Any, *, call: Any = None, omit: Any = ()) -> tuple[Answer, None]:
        self.touched.append(command)
        return Answer({}), None


class Refusing:
    """Execution's binding for a caller that holds no session and no device: never its member's laptop session."""

    async def act_in(self, principal: Principal, session_id: uuid.UUID) -> Principal:
        raise NotFound("session")


def kit_and_call(gateway: Gateway) -> tuple[ToolKit, ToolCall]:
    spec = CATALOG.tool("baton_claim")
    assert spec is not None
    kit = ToolKit(gateway, Queries(), Refusing())  # type: ignore[arg-type]
    return kit, ToolCall(spec, caller(Scope.CLAIMS), {})


@pytest.mark.asyncio
async def test_a_resolved_session_the_caller_cannot_act_in_answers_session_required() -> None:
    gateway = Gateway()
    kit, call = kit_and_call(gateway)
    with pytest.raises(DomainError) as refused:
        await kit.session(call)
    assert refused.value.slug is ProblemType.SESSION_REQUIRED
    assert call.principal.session_id is None, "the call does not act in the laptop's session"
    assert gateway.touched == [], "the laptop's session is not renewed by a call that is not its own"


@pytest.mark.asyncio
async def test_a_person_outside_any_session_goes_on_with_none() -> None:
    kit, call = kit_and_call(Gateway())
    assert await kit.optional_session(call) is None
    assert call.principal.session_id is None
