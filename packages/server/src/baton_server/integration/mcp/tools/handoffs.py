"""Handoffs (contracts/mcp.md: ``baton_handoff``, ``baton_handoff_respond``).

``baton_handoff`` sends ``createHandoff`` with the handoff controller's own ``handoff_spec`` from the same body model,
so a draft of a report, a dataset's analysis or a branch of code is handed over the same way through REST and MCP:
the claims keep their holder until the receiver accepts (R35), and ``accept_now`` hands the work to the caller's own
next session (R35.10). ``baton_handoff_respond`` sends ``acknowledgeHandoff``, ``acceptHandoff``,
``declineHandoff`` (with its reason) or ``withdrawHandoff``; accepting moves the claims with new tokens to
``claims_session``, else to the receiver's latest coding session in the project, else reserves them for the next one
(D63, D65, D66). Both are destructive: they give up or move what someone holds (C-AI-04).

The context's five sections are what people wrote: each reaches the model framed with its author.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_server.handoffs.adapters.web.controller import handoff_spec
from baton_server.handoffs.adapters.web.models import HandoffCreateBody
from baton_server.handoffs.adapters.web.representation import created_answer, handoff_answer
from baton_server.handoffs.application.commands import (
    AcceptHandoff,
    AcknowledgeHandoff,
    CreateHandoff,
    DeclineHandoff,
    WithdrawHandoff,
)
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, expires, handoff_claims, member_name, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.support import model, present
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.web.representation import typeid

SECTIONS = (
    ("current_state", "Current state"),
    ("next_steps", "Next steps"),
    ("decisions", "Decisions"),
    ("open_questions", "Open questions"),
    ("gotchas", "Gotchas"),
)
SECTION_QUOTE = 900


def receiver_name(receiver: object) -> str:
    if not isinstance(receiver, Mapping):
        return "someone"
    to = cast("Mapping[str, Any]", receiver)
    kind = to.get("kind")
    if kind == "next_session":
        return "your next session"
    if kind == "team":
        team = cast("Mapping[str, Any]", to.get("team") or {})
        return f"team {name(team.get('name') or team.get('id'))}"
    if kind == "session":
        return f"session {name(to.get('session'))}"
    if kind == "agent":
        agent = cast("Mapping[str, Any]", to.get("agent") or {})
        return f"agent {name(agent.get('label') or agent.get('id'))}"
    return member_name(to.get("member"))


def handoff_text(verb: str, handoff: Mapping[str, Any], budget: int) -> str:
    _, claims = handoff_claims(cast("list[Mapping[str, Any]]", handoff.get("claims") or []))
    items = cast("list[Any]", handoff.get("items") or [])
    sender = cast("Mapping[str, Any]", handoff.get("sender") or {})
    lines = Lines(budget).add(
        f"{verb} handoff {name(handoff.get('id'))} from {member_name(sender.get('member') or sender)} to "
        f"{receiver_name(handoff.get('receiver'))}: {name(handoff.get('state'))}, {claims}, "
        f"{len(items)} work items, {expires(handoff.get('expires_at'))}."
    )
    if handoff.get("claims_parked_until"):
        until = name(handoff["claims_parked_until"], 40)
        lines.add(f"Its claims are parked for your next session in the project, until {until}.")  # D413
    if handoff.get("decline_reason"):
        lines.add(f"Declined: {quoted(handoff['decline_reason'], 400)}")
    context = cast("Mapping[str, Any]", handoff.get("context") or {})
    for key, title in SECTIONS:
        if context.get(key):
            lines.add(f"{title}: {quoted(context[key], SECTION_QUOTE)}")
    return lines.text()


@component
class HandoffTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {"baton_handoff": self.hand_off, "baton_handoff_respond": self.respond}

    async def hand_off(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        fields = ("receiver", "claims", "items", "context", "evidence", "accept_now")
        body = model(
            HandoffCreateBody, {**present({key: call.get(key) for key in fields}), "session": typeid("ses", session)}
        )
        handoff = await self._kit.send(call, CreateHandoff(call.principal, handoff_spec(body)), created_answer)
        return ToolAnswer(handoff, handoff_text("Created", handoff, call.spec.text_budget), position_meta())

    async def respond(self, call: ToolCall) -> ToolAnswer:
        await self._kit.optional_session(call)
        handoff_id = call.required_id("handoff", "hof")
        action = str(call.get("action"))
        park = call.get("park") is True
        if park and action != "accept":
            raise ValidationFailed("park is for accepting a handoff only.", errors=[("/park", "accept only")])
        command: Any
        if action == "acknowledge":
            command = AcknowledgeHandoff(call.principal, handoff_id)
        elif action == "accept":  # with park, every claim waits for the receiver's next session (ADR 0046)
            command = AcceptHandoff(call.principal, handoff_id, call.id("claims_session", "ses"), park=park)
        elif action == "decline":
            reason = call.text("reason")
            if reason is None:
                raise ValidationFailed("A decline gives its reason.", errors=[("/reason", "required")])
            command = DeclineHandoff(call.principal, handoff_id, reason)
        else:
            command = WithdrawHandoff(call.principal, handoff_id)
        handoff = await self._kit.send(call, command, handoff_answer)
        verb = {"acknowledge": "Acknowledged", "accept": "Accepted", "decline": "Declined"}.get(action, "Withdrew")
        return ToolAnswer(handoff, handoff_text(verb, handoff, call.spec.text_budget), position_meta())
