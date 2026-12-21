"""Requests, decisions and the inbox (contracts/mcp.md: ``baton_ask``, ``baton_answer``, ``baton_inbox``,
``baton_request_handoff``).

``baton_ask`` sends ``createRequest`` (kinds question, review, approval) or ``createDecision`` (kind decision);
``baton_answer`` sends ``answerRequest``, ``declineRequest`` or ``decide``; a guided decision or an approval is
answered only by its person, which the handlers check (R37.7). ``baton_request_handoff`` is ``createRequest`` of kind
``handoff`` about the claim (subject ``claim:<id>``). Every text a person or agent wrote reaches the model framed.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_server.execution.application.commands import CreateDecision, Decide
from baton_server.execution.domain.work import RunMode
from baton_server.inbox.application.commands import AnswerRequest, CreateRequest, DeclineRequest, ListInbox
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, member_name, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.web.representation import typeid

DECISION = "decision"
HANDOFF = "handoff"


def request_text(request: Mapping[str, Any]) -> str:
    to = cast("Mapping[str, Any]", request.get("to") or {})
    addressee = (
        member_name(to.get("member"))
        if to.get("member")
        else name(cast("Mapping[str, Any]", to.get("team") or {}).get("name") or "the project")
    )
    lines = Lines(1500).add(
        f"{name(request.get('kind')).capitalize()} request {name(request.get('id'))} to {addressee}: "
        f"{name(request.get('state'))}, due {name(request.get('due_at'), 40)}."
    )
    lines.add(f"Text: {quoted(request.get('text'))}")
    if request.get("answer"):
        lines.add(f"Answer: {quoted(request['answer'])}")
    return lines.text()


def decision_text(decision: Mapping[str, Any]) -> str:
    lines = Lines(1500).add(
        f"Decision {name(decision.get('id'))} ({name(decision.get('mode'))}): {name(decision.get('state'))}"
        + (f", chosen {name(decision['chosen'])}" if decision.get("chosen") else "")
        + (" automatically" if decision.get("automatic") else "")
        + "."
    )
    lines.add(f"Question: {quoted(decision.get('question'))}")
    for option in cast("list[Mapping[str, Any]]", decision.get("options") or []):
        mark = " (recommended)" if option.get("letter") == decision.get("recommended") else ""
        lines.add(f"- {name(option.get('letter'), 1)}{mark}: {quoted(option.get('text'), 200)}")
    return lines.text()


def inbox_text(page: Mapping[str, Any], budget: int) -> str:
    items = cast("list[Mapping[str, Any]]", page.get("items") or [])
    lines = Lines(budget).add(f"{len(items)} inbox items." if items else "Your inbox is empty.")
    for item in items:
        actions = ", ".join(name(action) for action in cast("list[Any]", item.get("actions") or []))
        lines.add(
            f"- {name(item.get('kind'))} {name(item.get('ref'))}: {name(item.get('summary'))}"
            + (f" (actions: {actions})" if actions else "")
        )
    if page.get("next_cursor"):
        lines.add(f"More: call baton_inbox again with cursor {name(page['next_cursor'], 200)}.")
    return lines.text()


@component
class InboxTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {
            "baton_ask": self.ask,
            "baton_answer": self.answer,
            "baton_inbox": self.inbox,
            "baton_request_handoff": self.request_handoff,
        }

    async def ask(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        kind = str(call.get("kind"))
        if kind == DECISION:
            options = cast("list[Mapping[str, Any]]", call.get("options") or [])
            if not options or call.get("recommended") is None:
                raise ValidationFailed(
                    "A decision names its options and the recommended one.",
                    errors=[("/options", "required"), ("/recommended", "required")],
                )
            mode = call.text("mode")
            decision = await self._kit.send(
                call,
                CreateDecision(
                    call.principal,
                    str(call.get("text")),
                    tuple((str(option["letter"]), str(option["text"])) for option in options),
                    str(call.get("recommended")),
                    mode=RunMode(mode) if mode is not None else None,
                    run_id=call.id("run", "run"),
                    project_id=None,
                    addressee_member_id=call.id("to_member", "mbr"),
                    approves_step_ids=(),
                ),
            )
            return ToolAnswer(decision, decision_text(decision), position_meta())
        request = await self._kit.send(
            call,
            CreateRequest(
                call.principal,
                kind,
                str(call.get("text")),
                to_member_id=call.id("to_member", "mbr"),
                to_team_id=call.id("to_team", "team"),
                subject=call.text("subject"),
                session_id=session,
            ),
        )
        return ToolAnswer(request, request_text(request), position_meta())

    async def answer(self, call: ToolCall) -> ToolAnswer:
        await self._kit.session(call)
        request_id, decision_id = call.id("request", "req"), call.id("decision", "dec")
        if (request_id is None) == (decision_id is None):
            raise ValidationFailed("Answer one request or one decision.", errors=[("/request", "request or decision")])
        if decision_id is not None:
            chosen = call.text("chosen")
            if chosen is None:
                raise ValidationFailed(
                    "A decision is answered with its chosen option.", errors=[("/chosen", "required")]
                )
            decision = await self._kit.send(call, Decide(call.principal, decision_id, chosen))
            return ToolAnswer(decision, decision_text(decision), position_meta())
        assert request_id is not None  # noqa: S101 - one of the two, checked above
        text = call.text("text")
        if text is None:
            raise ValidationFailed("An answer or a decline has its text.", errors=[("/text", "required")])
        if call.get("decline") is True:
            command: Any = DeclineRequest(call.principal, request_id, text)
        else:
            approve = call.get("approve")
            command = AnswerRequest(
                call.principal,
                request_id,
                text,
                approve=approve if isinstance(approve, bool) else None,
                evidence=call.ids("evidence", "chk"),
            )
        request = await self._kit.send(call, command)
        return ToolAnswer(request, request_text(request), position_meta())

    async def inbox(self, call: ToolCall) -> ToolAnswer:
        done = call.get("done")
        page = await self._kit.ask(
            ListInbox(
                call.principal,
                limit=call.get("limit"),
                cursor=call.text("cursor"),
                done=done if isinstance(done, bool) else None,
                kind=call.text("kind"),
            )
        )
        return ToolAnswer(page, inbox_text(page, call.spec.text_budget), position_meta(call.text("as_of")))

    async def request_handoff(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        claim = call.required_id("claim", "clm")
        request = await self._kit.send(
            call,
            CreateRequest(
                call.principal,
                HANDOFF,
                str(call.get("text")),
                subject=f"claim:{typeid('clm', claim)}",
                session_id=session,
            ),
        )
        return ToolAnswer(request, request_text(request), position_meta())
