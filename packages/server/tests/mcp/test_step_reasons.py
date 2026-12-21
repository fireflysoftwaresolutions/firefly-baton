"""``baton_step`` sends a block's or a skip's text as the transition's reason (StepTransition ``reason``), which the
step's journal entry keeps as a reason; only a close's text is its evidence.

The command bus is the boundary here: the fake kit keeps the command the tool sends.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.commands import TransitionStep
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.tools.runs import RunTools
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.mcp.support import caller

CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"
RUN = encode("run", uuid.UUID("0193e1c0-0000-7000-8000-0000000000b1"))
STEP = encode("stp", uuid.UUID("0193e1c0-0000-7000-8000-0000000000b2"))
WAITING = "Waiting for the statistics office to publish the 2025 figures."


class Kit:
    def __init__(self) -> None:
        self.sent: list[Any] = []

    async def session(self, call: ToolCall) -> uuid.UUID:
        return uuid.UUID("0193e1c0-0000-7000-8000-0000000000aa")

    async def send(self, call: ToolCall, command: Any) -> dict[str, Any]:
        self.sent.append(command)
        return {"id": STEP, "number": 1, "name": "Size the market", "state": "blocked"}


async def stepped(arguments: dict[str, Any]) -> TransitionStep:
    spec = Catalog.load(CONTRACTS).tool("baton_step")
    assert spec is not None
    kit = Kit()
    await RunTools(kit).step(ToolCall(spec, caller(Scope.WORK), {"run": RUN, "step": STEP, **arguments}))  # type: ignore[arg-type]
    [command] = kit.sent
    assert isinstance(command, TransitionStep)
    return command


@pytest.mark.parametrize("action", ["block", "skip"])
@pytest.mark.asyncio
async def test_a_block_or_a_skip_sends_its_text_as_the_reason(action: str) -> None:
    command = await stepped({"action": action, "text": WAITING})
    assert (command.event, command.reason, command.text) == (action, WAITING, None)


@pytest.mark.asyncio
async def test_a_close_sends_its_text_as_evidence() -> None:
    command = await stepped({"action": "close", "glyph": "✓", "text": "Sized at 4.1 billion euros."})
    assert (command.text, command.reason) == ("Sized at 4.1 billion euros.", None)
