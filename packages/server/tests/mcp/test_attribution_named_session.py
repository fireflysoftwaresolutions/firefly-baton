"""A tool call that names its session acts in that session (contracts/mcp.md "Sessions"): the dispatcher asks
execution for the caller acting in the named session before the tool runs, so every entry the call journals names
the session and its agent, as a hook event of that session would. A session the caller does not hold is refused
before the tool runs, and the tool never sees it."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Mapping
from pathlib import Path

from mcp import types
from pyfly.security import SecurityContextHolder

from baton_protocol.ids import encode
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.dispatch import ToolDispatcher, ToolFunction, ToolSet
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.shared.web.principal import BatonPermissionEvaluator, security_context_for
from packages.server.tests.mcp.support import caller

CATALOG = Catalog.load(Path(__file__).resolve().parents[4] / "contracts")
HELD = uuid.UUID("0190a5c0-7a1b-7c2d-8e3f-4a5b6c7d8e9f")
HELD_AGENT = uuid.UUID("0190a5c0-7a1b-7c2d-8e3f-4a5b6c7d8ea0")
COLLEAGUES = uuid.UUID("0190a5c0-7a1b-7c2d-8e3f-4a5b6c7d8ea1")


class Sessions:
    """Execution's side of the binding: the caller holds ``HELD`` only, which runs the agent ``HELD_AGENT``."""

    async def act_in(self, principal: Principal, session_id: uuid.UUID) -> Principal:
        if session_id != HELD:
            raise NotFound("session")
        return dataclasses.replace(principal, session_id=session_id, agent_id=HELD_AGENT)


class Recorder(ToolSet):
    """``baton_session_end`` records the session and agent the call reached it with."""

    def __init__(self) -> None:
        self.seen: list[tuple[uuid.UUID | None, uuid.UUID | None]] = []

    def tools(self) -> Mapping[str, ToolFunction]:
        async def record(call: ToolCall) -> ToolAnswer:
            self.seen.append((call.principal.session_id, call.principal.agent_id))
            return ToolAnswer({"ended": True}, "Ended.")

        return {"baton_session_end": record}


async def end(recorder: Recorder, session: uuid.UUID) -> types.CallToolResult:
    dispatcher = ToolDispatcher(CATALOG, [recorder], BatonPermissionEvaluator(), sessions=Sessions())
    with SecurityContextHolder.using(security_context_for(caller(Scope.READ, Scope.CLAIMS))):
        return await dispatcher.call("baton_session_end", {"session": encode("ses", session)})


async def test_a_call_naming_a_session_it_holds_reaches_the_tool_acting_in_that_session_and_its_agent() -> None:
    recorder = Recorder()
    result = await end(recorder, HELD)
    assert not result.is_error
    assert recorder.seen == [(HELD, HELD_AGENT)]


async def test_a_call_naming_a_session_it_does_not_hold_is_refused_before_the_tool_runs() -> None:
    recorder = Recorder()
    result = await end(recorder, COLLEAGUES)
    assert result.is_error
    assert (result.structured_content or {})["problem"]["slug"] == "not-found"
    assert recorder.seen == [], "the tool never ran, so nothing was journaled"
