"""Results, checks, findings and the trace (contracts/mcp.md: ``baton_result_record``, ``baton_activity_record``,
``baton_result_check``, ``baton_finding_record``, ``baton_citation_check``, ``baton_trace``).

Each sends the ledger command or query of its REST operation (``recordResult``, ``recordCheck``, ``recordFinding``,
``walkTrace``), built by the ledger controller's own functions (``result_command``, ``check_command``,
``finding_command``) from the same body models, so MCP and REST validate the same way: registry kinds
(``kind_ref``), check kinds and a check's ``evidence`` are checked against the schema registry by the handlers.

A finding is a statement with at least one citation; its quote is hashed by baton and kept as erasable text, and
baton never fetches the source (D87, D89). ``baton_citation_check`` is a ``fact_check`` check whose evidence is what
the caller found when they re-read each cited source. It sends no outcome: the ledger gives the check the one its
citations give (any changed, gone or unreachable fails; all unchanged passes, or is partial when the check left some
of the finding's citations out), so MCP and REST follow one rule. Never contents: a result
names a document, a dataset, a file or a commit, never what is in it (R9.7).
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
from baton_server.ledger.adapters.web.controller import check_command, finding_command, result_command
from baton_server.ledger.adapters.web.models import CheckCreate, FindingCreate, ResultCreate
from baton_server.ledger.application.commands import RecordCheck, WalkTrace
from baton_server.shared.kernel.pagination import PageRequest

FACT_CHECK = "fact_check"


def result_text(result: Mapping[str, Any]) -> str:
    lines = Lines(1200).add(
        f"Recorded {name(result.get('kind'))} result {name(result.get('id'))}: "
        f"{name(result.get('natural_key'), 200)}, state {name(result.get('state'))}."
    )
    if result.get("unattributed"):
        lines.add("baton could not attribute it to a session: name the session or the activity next time.")
    return lines.text()


def check_text(check: Mapping[str, Any]) -> str:
    command = f": {name(check.get('command'), 200)}" if check.get("command") else ""
    lines = Lines(1200).add(
        f"Recorded check {name(check.get('id'))} on result {name(check.get('result'))}: "
        f"{name(check.get('outcome'))} ({name(check.get('kind') or 'tests')}{command})."
    )
    if check.get("summary"):
        lines.add(f"Summary: {quoted(check['summary'])}")
    return lines.text()


def citation_line(citation: Mapping[str, Any], author: object) -> str:
    """One citation: where it points, when it was retrieved, and its quoted passage framed with the finding's author
    (null once erased, or where the organization keeps hashes only)."""
    where = citation.get("uri") or citation.get("doi") or citation.get("result")
    line = (
        f"- [{name(citation.get('ordinal'))}] {name(citation.get('id'))} {name(where, 300)}, retrieved "
        f"{name(citation.get('retrieved_at'), 40)}"
    )
    quote = citation.get("quote")
    if isinstance(quote, Mapping) and cast("Mapping[str, Any]", quote).get("exact"):
        line += ": " + quoted(cast("Mapping[str, Any]", quote)["exact"], 200, author=author)
    return line


def finding_text(finding: Mapping[str, Any], budget: int) -> str:
    result = cast("Mapping[str, Any]", finding.get("result") or {})
    citations = cast("list[Mapping[str, Any]]", finding.get("citations") or [])
    confidence = f", {name(finding['confidence'])} confidence" if finding.get("confidence") else ""
    topic = f" on {name(finding['topic'], 160)}" if finding.get("topic") else ""
    lines = Lines(budget).add(
        f"Recorded finding {name(result.get('id'))}{topic} ({len(citations)} citations{confidence}):"
    )
    statement = finding.get("statement")
    lines.add(quoted(statement, 600))
    author = cast("Mapping[str, Any]", statement).get("author") if isinstance(statement, Mapping) else None
    lines.extend(citation_line(citation, author) for citation in citations)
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
            "baton_finding_record": self.record_finding,
            "baton_citation_check": self.check_citations,
            "baton_trace": self.trace,
        }

    async def record_result(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        fields = ("kind", "details", "activity", "step", "item", "kind_ref")
        body = model(ResultCreate, present({key: call.get(key) for key in fields}))
        result = await self._kit.send(call, result_command(call.principal, body, session_id=session))
        return ToolAnswer(result, result_text(result), position_meta())

    async def record_check(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        fields = ("command", "outcome", "output_sha256", "kind", "kind_ref", "evidence")
        body = model(CheckCreate, present({key: call.get(key) for key in fields}))
        command = check_command(call.principal, call.required_id("result", "res"), body, session_id=session)
        check = await self._kit.send(call, command)
        return ToolAnswer(check, check_text(check), position_meta())

    async def record_finding(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        fields = ("statement", "confidence", "topic", "citations", "item", "step")
        body = model(FindingCreate, present({key: call.get(key) for key in fields}))
        finding = await self._kit.send(call, finding_command(call.principal, body, session_id=session))
        return ToolAnswer(finding, finding_text(finding, call.spec.text_budget), position_meta())

    async def check_citations(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        citations = [dict(citation) for citation in cast("list[Mapping[str, Any]]", call.get("citations") or [])]
        command = RecordCheck(
            call.principal,
            call.required_id("finding", "res"),
            None,
            None,
            session_id=session,
            kind=FACT_CHECK,
            evidence={"citations": citations},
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
        return ToolAnswer(page, trace_text(page, call.spec.text_budget), position_meta())
