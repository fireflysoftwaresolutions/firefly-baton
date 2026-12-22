"""Which channel the person-only writes speak for (ADR 0044 decision 7, D169): ``baton_assign``,
``baton_distribute_apply`` and ``baton_take_answer`` count as the person only from the person's own chat or Cowork
session, reached through an OAuth chat connector; a device token never does, whatever its client calls itself.

The buses are the boundary here: the fake kit answers the session and request reads and keeps the commands the tools
send. The rule itself (who may change what) is the handlers', tested in the unit suite and on PostgreSQL.
"""

from __future__ import annotations

import dataclasses
import uuid
from pathlib import Path
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.execution.application.commands import AssignStep, GetSession, ListRuns
from baton_server.inbox.application.commands import AnswerRequest, DeclineRequest, GetRequest
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.tools.assignments import AssignmentTools
from baton_server.shared.kernel.errors import Conflict, PersonRequired, ValidationFailed
from baton_server.shared.kernel.principal import Principal, Scope, Surface
from baton_server.work.application.commands import ApplyDistribution, AssignItem
from packages.server.tests.mcp.support import caller

CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"
CATALOG = Catalog.load(CONTRACTS)
SESSION = uuid.UUID("0193e1c0-0000-7000-8000-0000000000aa")
REQUEST = "req_01jfb0q4z6x8n2m4k6h8g0f2d4"
BEN = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d5"
ITEM = "RS-ihu5cyodam75"
RUN = "run_01jfb0q4z6x8n2m4k6h8g0f2d6"
STEP = "stp_01jfb0q4z6x8n2m4k6h8g0f2d7"
PLAN = "P-ii8hy6i0cnzb"
OAUTH = "oauth"


class Kit:
    """The session the call resolves to runs on ``host``; ``refuse`` is what the change's handler raises."""

    def __init__(self, host: str, refuse: Exception | None = None) -> None:
        self.host = host
        self.refuse = refuse
        self.sent: list[Any] = []

    async def optional_session(self, call: ToolCall) -> uuid.UUID:
        return SESSION

    async def session(self, call: ToolCall) -> uuid.UUID:
        return SESSION

    async def ask(self, query: Any) -> dict[str, Any]:
        if isinstance(query, GetSession):
            return {"id": "ses_x", "host_kind": self.host}
        if isinstance(query, ListRuns):
            return {"items": [{"id": RUN}]}
        assert isinstance(query, GetRequest)
        return {"id": REQUEST, "kind": "take", "state": "open", "take": {"unit": f"item:{ITEM}"}}

    async def send(self, call: ToolCall, command: Any) -> dict[str, Any]:
        self.sent.append(command)
        if self.refuse is not None and not getattr(command, "confirmed_tool", False):
            raise self.refuse
        if isinstance(command, (AnswerRequest, DeclineRequest)):
            return {"id": REQUEST, "kind": "take", "state": "accepted", "take": {"unit": f"item:{ITEM}"}}
        if isinstance(command, ApplyDistribution):
            return {"distribution": "dst_x", "applied": 1, "units": [], "warnings": []}
        if isinstance(command, AssignStep):
            return {"item": None, "step": {"id": STEP, "name": "Size the market", "assignee": None}, "warnings": []}
        return {"item": {"id": ITEM, "title": "Fact check the DE fees", "assignee": None}, "step": None, "warnings": []}


def chat_connector() -> Principal:
    return dataclasses.replace(caller(Scope.WORK, Scope.INBOX), surface=Surface.CLAUDE_CONNECTORS, token_kind=OAUTH)


def device() -> Principal:
    return caller(Scope.WORK, Scope.INBOX)


def call_of(tool: str, principal: Principal, arguments: dict[str, Any], client: str = "claude-ai") -> ToolCall:
    spec = CATALOG.tool(tool)
    assert spec is not None
    return ToolCall(spec, principal, arguments, client=client)


ASSIGN = {"unit": f"item:{ITEM}", "change": {"responsible": {"member": BEN}, "reason": "Ben has the time this week."}}
APPLY = {
    "plan": PLAN,
    "basis": {"position": 7, "by": ["load"], "reassign_not_started": False, "inputs_sha256": "a" * 64},
    "changes": [{"unit": f"item:{ITEM}", "responsible": {"member": BEN}}],
    "reason": "Spread the desk research by load.",
}


@pytest.mark.asyncio
async def test_an_assignment_from_the_persons_own_chat_is_the_persons_confirmed_change() -> None:
    kit = Kit("mcp:claude-ai")
    await AssignmentTools(kit).assign(call_of("baton_assign", chat_connector(), ASSIGN))  # type: ignore[arg-type]
    [command] = kit.sent
    assert isinstance(command, AssignItem)
    assert (command.confirmed_tool, command.session_is_own_chat) == (True, True)


@pytest.mark.parametrize(
    ("principal", "host"),
    [
        pytest.param(device(), "mcp:claude-ai", id="device-token-calling-itself-claude-ai"),
        pytest.param(chat_connector(), "mcp:claude-code", id="connector-in-a-coding-session"),
    ],
)
@pytest.mark.asyncio
async def test_an_assignment_from_any_other_session_runs_as_the_agent(principal: Principal, host: str) -> None:
    kit = Kit(host)
    await AssignmentTools(kit).assign(call_of("baton_assign", principal, ASSIGN))  # type: ignore[arg-type]
    [command] = kit.sent
    assert isinstance(command, AssignItem)
    assert (command.confirmed_tool, command.session_is_own_chat) == (False, False)


@pytest.mark.asyncio
async def test_another_persons_work_answers_session_not_eligible_outside_the_persons_own_chat() -> None:
    rule = PersonRequired("An agent changes only its own work.", console_path=f"/items/{ITEM}")
    kit = Kit("mcp:claude-ai", refuse=rule)
    tools = AssignmentTools(kit)  # type: ignore[arg-type]
    with pytest.raises(Conflict) as refused:
        await tools.assign(call_of("baton_assign", device(), ASSIGN))
    assert refused.value.slug is ProblemType.SESSION_NOT_ELIGIBLE
    assert refused.value.extensions["how"] == {"console_path": f"/items/{ITEM}"}
    with pytest.raises(Conflict) as applied:
        await tools.distribute_apply(call_of("baton_distribute_apply", device(), APPLY))
    assert applied.value.slug is ProblemType.SESSION_NOT_ELIGIBLE


STEP_ASSIGN = {"unit": f"step:{STEP}", "change": {"responsible": {"member": BEN}, "reason": "Ben sized the DE market."}}


@pytest.mark.asyncio
async def test_a_step_assignment_from_the_persons_own_chat_is_the_persons_confirmed_change() -> None:
    kit = Kit("mcp:claude-desktop")
    await AssignmentTools(kit).assign(call_of("baton_assign", chat_connector(), STEP_ASSIGN, "claude-desktop"))  # type: ignore[arg-type]
    [command] = kit.sent
    assert isinstance(command, AssignStep)
    assert (encode("run", command.run_id), encode("stp", command.step_id)) == (RUN, STEP)
    assert (command.confirmed_tool, command.session_is_own_chat) == (True, True)


@pytest.mark.parametrize(
    ("principal", "host"),
    [
        pytest.param(device(), "mcp:claude-ai", id="device-token-calling-itself-claude-ai"),
        pytest.param(chat_connector(), "mcp:codex", id="connector-in-a-coding-session"),
    ],
)
@pytest.mark.asyncio
async def test_a_step_assignment_from_any_other_session_runs_as_the_agent(principal: Principal, host: str) -> None:
    kit = Kit(host)
    await AssignmentTools(kit).assign(call_of("baton_assign", principal, STEP_ASSIGN))  # type: ignore[arg-type]
    [command] = kit.sent
    assert isinstance(command, AssignStep)
    assert (command.confirmed_tool, command.session_is_own_chat) == (False, False)


@pytest.mark.asyncio
async def test_another_persons_step_answers_session_not_eligible_outside_the_persons_own_chat() -> None:
    rule = PersonRequired("An agent changes only its own work.", console_path=f"/runs/{RUN}")
    kit = Kit("mcp:claude-ai", refuse=rule)
    with pytest.raises(Conflict) as refused:
        await AssignmentTools(kit).assign(call_of("baton_assign", device(), STEP_ASSIGN))  # type: ignore[arg-type]
    assert refused.value.slug is ProblemType.SESSION_NOT_ELIGIBLE
    assert refused.value.extensions["how"] == {"console_path": f"/runs/{RUN}"}


@pytest.mark.asyncio
async def test_a_distribution_from_the_persons_own_chat_is_applied_as_previewed_and_confirmed() -> None:
    kit = Kit("mcp:chatgpt")
    principal = dataclasses.replace(chat_connector(), surface=Surface.CHATGPT_APP)
    await AssignmentTools(kit).distribute_apply(call_of("baton_distribute_apply", principal, APPLY, "chatgpt"))  # type: ignore[arg-type]
    [command] = kit.sent
    assert isinstance(command, ApplyDistribution)
    assert (command.confirmed_tool, command.session_is_own_chat) == (True, True)
    assert (command.by, command.reassign_not_started, command.inputs_sha256) == (("load",), False, "a" * 64)
    assert [unit for unit, _ in command.changes] == [f"item:{ITEM}"]


@pytest.mark.parametrize(
    ("principal", "host", "own_chat"),
    [
        pytest.param(chat_connector(), "mcp:claude-ai", True, id="own-chat"),
        pytest.param(device(), "mcp:claude-ai", False, id="device-token-calling-itself-claude-ai"),
    ],
)
@pytest.mark.asyncio
async def test_a_take_answer_is_always_the_persons_answer_and_says_whether_it_came_from_their_chat(
    principal: Principal, host: str, own_chat: bool
) -> None:
    kit = Kit(host)
    tools = AssignmentTools(kit)  # type: ignore[arg-type]
    await tools.take_answer(call_of("baton_take_answer", principal, {"request": REQUEST, "accept": True}))
    reason = "Ana is drafting it today."
    await tools.take_answer(
        call_of("baton_take_answer", principal, {"request": REQUEST, "accept": False, "reason": reason})
    )
    accepted, declined = kit.sent
    assert isinstance(accepted, AnswerRequest)
    assert (accepted.accept, accepted.confirmed_tool, accepted.session_is_own_chat) == (True, True, own_chat)
    assert isinstance(declined, DeclineRequest)
    assert (declined.reason, declined.confirmed_tool, declined.session_is_own_chat) == (reason, True, own_chat)


@pytest.mark.asyncio
async def test_a_decline_without_a_reason_changes_nothing() -> None:
    kit = Kit("mcp:claude-ai")
    with pytest.raises(ValidationFailed) as refused:
        await AssignmentTools(kit).take_answer(  # type: ignore[arg-type]
            call_of("baton_take_answer", chat_connector(), {"request": REQUEST, "accept": False})
        )
    assert [error["pointer"] for error in refused.value.extensions["errors"]] == ["/reason"]
    assert kit.sent == []
