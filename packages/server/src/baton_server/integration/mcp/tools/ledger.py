"""Results, checks and the trace (contracts/mcp.md: ``baton_result_record``, ``baton_activity_record``,
``baton_result_check``, ``baton_trace``). ``baton_citation_check`` (a ``fact_check`` check) is served once the schema
registry validates its kind.

Each sends the ledger command or query of its REST operation (``recordResult``, ``recordCheck``, ``walkTrace``)
with the arguments in the REST body models, under the same rules as the ledger controller: registry kinds
(``kind_ref``, check kinds other than ``tests`` and ``ci``, a check's ``evidence``) answer 422 until the schema
registry validates them. Never contents: a result names a commit, a file or a report, never what is in it (R9.7).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.support import model, present
from baton_server.ledger.adapters.web.controller import CHECK_KINDS, details_of
from baton_server.ledger.adapters.web.models import CheckCreate, ResultCreate
from baton_server.ledger.application.commands import RecordCheck, RecordResult, WalkTrace
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest


def not_yet(pointer: str) -> ValidationFailed:
    """What the REST operation answers for a field of the schema registry, which validates it in a later step."""
    return ValidationFailed(
        f"{pointer.removeprefix('/')} comes with the schema registry; leave it out for now.",
        errors=[(pointer, "not supported yet")],
    )


def result_text(result: Mapping[str, Any]) -> str:
    lines = Lines(1200).add(
        f"Recorded {name(result.get('kind'))} result {name(result.get('id'))}: "
        f"{name(result.get('natural_key'), 200)}, state {name(result.get('state'))}."
    )
    if result.get("unattributed"):
        lines.add("baton could not attribute it to a session: name the session or the activity next time.")
    return lines.text()


def check_text(check: Mapping[str, Any]) -> str:
    lines = Lines(1200).add(
        f"Recorded check {name(check.get('id'))} on result {name(check.get('result'))}: "
        f"{name(check.get('outcome'))} ({name(check.get('kind') or 'tests')}: {name(check.get('command'), 200)})."
    )
    if check.get("summary"):
        lines.add(f"Summary: {quoted(check['summary'])}")
    return lines.text()


def trace_text(page: Mapping[str, Any], budget: int) -> str:
    start = cast("Mapping[str, Any]", page.get("start") or {})
    nodes = cast("list[Mapping[str, Any]]", page.get("nodes") or [])
    edges = cast("list[Mapping[str, Any]]", page.get("edges") or [])
    lines = Lines(budget).add(
        f"Trace from {name(start.get('type'))} {name(start.get('ref'), 200)} ({name(start.get('label'), 200)}): "
        f"{len(nodes)} nodes, {len(edges)} links."
    )
    for node in nodes:
        state = f", {name(node['state'])}" if node.get("state") else ""
        hidden = " (restricted)" if node.get("restricted") else ""
        lines.add(
            f"- {name(node.get('type'))} {name(node.get('ref'), 200)}: {name(node.get('label'), 200)}{state}{hidden}"
        )
    for edge in edges:
        lines.add(f"- {name(edge.get('from'), 200)} {name(edge.get('relation'))} {name(edge.get('to'), 200)}")
    if page.get("next_cursor"):
        lines.add(f"More: call baton_trace again with cursor {name(page['next_cursor'], 200)}.")
    return lines.text()


@component
class LedgerTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {
            "baton_result_record": self.record_result,
            "baton_activity_record": self.record_result,
            "baton_result_check": self.record_check,
            "baton_trace": self.trace,
        }

    async def record_result(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        body = model(
            ResultCreate,
            present(
                {
                    "kind": call.get("kind"),
                    "details": call.get("details"),
                    "activity": call.get("activity"),
                    "step": call.get("step"),
                    "item": call.get("item"),
                    "kind_ref": call.get("kind_ref"),
                }
            ),
        )
        if body.kind_ref is not None:
            raise not_yet("/kind_ref")
        command = RecordResult(
            call.principal,
            body.kind,
            details_of(body.details),
            activity_id=call.id("activity", "act"),
            step_id=call.id("step", "stp"),
            item=body.item,
            session_id=session,
        )
        result = await self._kit.send(call, command)
        return ToolAnswer(result, result_text(result), position_meta())

    async def record_check(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        body = model(
            CheckCreate,
            present(
                {
                    "command": call.get("command"),
                    "outcome": call.get("outcome"),
                    "output_sha256": call.get("output_sha256"),
                    "kind": call.get("kind"),
                    "kind_ref": call.get("kind_ref"),
                    "evidence": call.get("evidence"),
                }
            ),
        )
        if body.kind is not None and body.kind not in CHECK_KINDS:
            raise not_yet("/kind")
        if body.kind_ref is not None:
            raise not_yet("/kind_ref")
        if body.evidence is not None:
            raise not_yet("/evidence")
        if body.command is None:
            raise ValidationFailed("A tests or ci check names its command.", errors=[("/command", "required")])
        command = RecordCheck(
            call.principal,
            call.required_id("result", "res"),
            body.command,
            body.outcome,
            output_sha256=body.output_sha256,
            session_id=session,
        )
        check = await self._kit.send(call, command)
        return ToolAnswer(check, check_text(check), position_meta())

    async def trace(self, call: ToolCall) -> ToolAnswer:
        query = WalkTrace(
            call.principal,
            str(call.get("node")),
            PageRequest.of(None, call.text("cursor")),
            direction=str(call.get("direction") or "both"),
            hops=int(call.get("hops") or 1),
        )
        page = await self._kit.ask(query)
        return ToolAnswer(page, trace_text(page, call.spec.text_budget), position_meta(call.text("as_of")))
