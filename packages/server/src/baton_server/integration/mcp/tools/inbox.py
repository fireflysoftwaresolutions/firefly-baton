"""Requests, decisions and the inbox (contracts/mcp.md: ``baton_ask``, ``baton_answer``, ``baton_step_approve``,
``baton_inbox``, ``baton_request_handoff``).

``baton_ask`` sends ``createRequest`` (kinds question, review, approval) or ``createDecision`` (kind decision);
``baton_answer`` sends ``answerRequest``, ``declineRequest`` or ``decide``; a guided decision or an approval is
answered only by its person, which the handlers check (R37.7). A run step's approval request (subject
``step:<stp_ id>``) is never answered by ``baton_answer``: it answers 409 ``confirmation-required`` and changes
nothing, and ``baton_step_approve`` answers it, destructive so the host asks the person, counted as the person's own
answer only from their own chat or Cowork session (ADR 0043). ``baton_request_handoff`` is ``createRequest`` of kind
``handoff`` about the claim (subject ``claim:<id>``), addressed to the person who holds it. Every text a person or
agent wrote reaches the model framed.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_protocol.ids import decode
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.api import claim_body
from baton_server.coordination.application.commands import GetClaim
from baton_server.execution.application.commands import CreateDecision, Decide, GetDecision
from baton_server.execution.domain.work import RunMode
from baton_server.inbox.application.commands import (
    AnswerRequest,
    CreateRequest,
    DeclineRequest,
    GetRequest,
    ListInbox,
)
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, member_name, name, quoted, source_label
from baton_server.integration.mcp.tools.chat import own_chat_session
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.ledger.application.api import EvidenceKind, approval_evidence
from baton_server.shared.kernel.errors import Conflict, NotFound, ValidationFailed
from baton_server.shared.web.representation import typeid

DECISION = "decision"
HANDOFF = "handoff"
APPROVAL = "approval"
STEP_SUBJECT = "step:"
MIN_REJECTION = 10
REASON_QUOTE = 300
"""The longest reason of an inbox item the text frames (the structured answer has it whole)."""
CLAIM_PREFIX = "clm_"
CLAIM_LOOKUPS = 10
"""The most claims one inbox page reads to name their sources: a page of claim notices stays a few short reads."""
CHECKS = EvidenceKind.CHECK
STEP_APPROVAL_TOOL = (
    "A run step's approval is answered with baton_step_approve, which your host confirms with you; nothing changed."
)


def is_step_approval(request: Mapping[str, Any]) -> bool:
    """A run step's approval request: kind approval about ``step:<stp_ id>`` (ADR 0043)."""
    return request.get("kind") == APPROVAL and str(request.get("subject") or "").startswith(STEP_SUBJECT)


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
        lines.add(f"- {name(option.get('letter'), 1)}{mark}: {quoted(option, 200)}")
    return lines.text()


def initiative_label(initiative: object) -> str:
    """ " in initiative Refunds": the initiative an inbox item is about (``InboxItem.initiative``), its name in its
    slot; nothing for an item of a project or of neither."""
    if not isinstance(initiative, Mapping):
        return ""
    return f" in initiative {name(cast('Mapping[str, Any]', initiative).get('name'))}"


def inbox_text(page: Mapping[str, Any], budget: int, claims: Mapping[str, Mapping[str, Any]] | None = None) -> str:
    """The inbox page. ``summary`` is baton's own words, in its slot; the reason a person gave (``reason``,
    ``AuthoredText``, D258) follows it framed with its author, never inside baton's sentence. An item about a claim
    (a break, a lapse, contention) names the source the claim is in, from ``claims`` (the claim ids of the page's
    items to their ``Claim``); an item about a record of an initiative (a decision asked in one) names the
    initiative there."""
    items = cast("list[Mapping[str, Any]]", page.get("items") or [])
    lines = Lines(budget).add(f"{len(items)} inbox items." if items else "Your inbox is empty.")
    for item in items:
        actions = ", ".join(name(action) for action in cast("list[Any]", item.get("actions") or []))
        where = source_label((claims or {}).get(str(item.get("ref")))) or initiative_label(item.get("initiative"))
        lines.add(
            f"- {name(item.get('kind'))} {name(item.get('ref'))}: {name(item.get('summary'))}"
            + (f" (actions: {actions})" if actions else "")
            + (f" ({where.lstrip()})" if where else "")
            + (f"; reason {quoted(item['reason'], REASON_QUOTE)}" if isinstance(item.get("reason"), Mapping) else "")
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
            "baton_step_approve": self.approve_step,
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
        session = await self._kit.session(call)
        request_id, decision_id = call.id("request", "req"), call.id("decision", "dec")
        if (request_id is None) == (decision_id is None):
            raise ValidationFailed("Answer one request or one decision.", errors=[("/request", "request or decision")])
        if decision_id is not None:
            chosen = call.text("chosen")
            if chosen is None:
                raise ValidationFailed(
                    "A decision is answered with its chosen option.", errors=[("/chosen", "required")]
                )
            # The tool takes no base_version: the decision is decided at the version this call reads.
            read = await self._kit.ask(GetDecision(call.principal, decision_id))
            command = Decide(call.principal, decision_id, chosen, base_version=int(read["version"]))
            decision = await self._kit.send(call, command)
            return ToolAnswer(decision, decision_text(decision), position_meta())
        assert request_id is not None  # noqa: S101 - one of the two, checked above
        if is_step_approval(await self._kit.ask(GetRequest(call.principal, request_id))):
            raise Conflict(ProblemType.CONFIRMATION_REQUIRED, STEP_APPROVAL_TOOL)
        text = call.text("text")
        if call.get("decline") is True:
            if text is None:
                raise ValidationFailed("A decline has its reason as text.", errors=[("/text", "required")])
            command: Any = DeclineRequest(call.principal, request_id, text)
        else:
            approve = call.get("approve")
            kind, evidence = approval_evidence(call.strings("evidence")) if call.strings("evidence") else (CHECKS, ())
            command = AnswerRequest(
                call.principal,
                request_id,
                text,
                approve=approve if isinstance(approve, bool) else None,
                evidence=evidence,
                evidence_kind=kind,
                session_id=session,
            )
        request = await self._kit.send(call, command)
        return ToolAnswer(request, request_text(request), position_meta())

    async def approve_step(self, call: ToolCall) -> ToolAnswer:
        """``baton_step_approve``: the host confirmed it with the person; it counts as theirs only from their own chat
        or Cowork session, which the step approvals check (409 ``session-not-eligible`` from any other)."""
        session = await self._kit.session(call)
        own_chat = await own_chat_session(self._kit, call, session)
        approve = bool(call.get("approve"))
        text = call.text("text")
        if not approve and (text is None or len(text.strip()) < MIN_REJECTION):
            raise ValidationFailed(
                "A rejection gives its reason as text, 10 to 2,000 characters.", errors=[("/text", "reason")]
            )
        kind, evidence = approval_evidence(call.strings("evidence")) if call.strings("evidence") else (CHECKS, ())
        command = AnswerRequest(
            call.principal,
            call.required_id("request", "req"),
            text,
            approve=approve,
            evidence=evidence,
            evidence_kind=kind,
            confirmed_tool=True,
            session_is_own_chat=own_chat,
            session_id=session,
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
        claims = await self._claims_of(call, page)
        return ToolAnswer(page, inbox_text(page, call.spec.text_budget, claims), position_meta())

    async def _claims_of(self, call: ToolCall, page: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
        """The claims the page's items are about (a break, a lapse, contention), as ``Claim``, so their lines name
        the source each is in: the first ``CLAIM_LOOKUPS`` distinct ones, read as the caller may see them; one the
        caller may no longer see keeps its line without a source."""
        refs = [
            ref
            for ref in dict.fromkeys(str(item.get("ref") or "") for item in cast("list[Any]", page.get("items") or []))
            if ref.startswith(CLAIM_PREFIX)
        ][:CLAIM_LOOKUPS]
        found: dict[str, Mapping[str, Any]] = {}
        for ref in refs:
            try:
                view = await self._kit.ask(GetClaim(call.principal, decode(ref, "clm")))
            except (NotFound, ValueError):
                continue
            found[ref] = claim_body(view)
        return found

    async def request_handoff(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        claim = call.required_id("claim", "clm")
        # The request goes to the person who holds the claim; a claim the caller may not see answers not-found.
        held = await self._kit.ask(GetClaim(call.principal, claim))
        request = await self._kit.send(
            call,
            CreateRequest(
                call.principal,
                HANDOFF,
                str(call.get("text")),
                to_member_id=held.claim.holder.member_id,
                subject=f"claim:{typeid('clm', claim)}",
                session_id=session,
            ),
        )
        return ToolAnswer(request, request_text(request), position_meta())
