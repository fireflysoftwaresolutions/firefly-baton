"""The ledger's records as the contract writes them (``Result``, ``ResultCheck``, ``Approval``, ``Finding``,
``Citation``, ``TraceEdge``, ``TracePage``, ``AccountingTime``, ``EstimatesReport``), shared by REST and MCP.

Each answer reads the references it names in one batch (``References.book``); free text comes as
``AuthoredText`` with the frame agents receive. Ids are TypeIDs, details keep only the fields a kind has.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, cast

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.ledger.application.inputs import ApproverInputs
from baton_server.ledger.application.ports import Execution
from baton_server.ledger.application.views import (
    ApprovalView,
    CheckView,
    EdgeView,
    EstimatesView,
    ExportView,
    FindingView,
    NodeView,
    ResultView,
    TimeView,
    TraceView,
)
from baton_server.ledger.domain.accounting import Figure
from baton_server.ledger.domain.approvals import Approval, ApproverWrote, EvidenceKind
from baton_server.ledger.domain.checks import Check
from baton_server.ledger.domain.findings import Citation
from baton_server.ledger.domain.marks import Mark
from baton_server.ledger.domain.results import Result
from baton_server.ledger.domain.titles import ResultLabel
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.references import ReferenceBook, References
from baton_server.shared.kernel.text import frame

type Body = dict[str, Any]

SUMMARY_LIMIT = 2_000
REASON_LIMIT = 2_000
STATEMENT_LIMIT = 2_000


def _id(prefix: str, value: uuid.UUID | None) -> str | None:
    return encode(prefix, value) if value is not None else None


def _authored(text: TextField | None, book: ReferenceBook, limit: int) -> Body | None:
    if text is None:
        return None
    author = book.member(text.author_member_id)
    name = str(author["display_name"]) if author is not None else "unknown"
    return {"text": text.text, "author": author, "framed": frame(text.text, name, None, limit)}


def details_body(result: Result) -> Body:
    """The kind's fields as the contract names them: repository, author, inputs and decision as TypeIDs."""
    return result.details.to_wire()


def evidence_body(check: Check) -> Body:
    """The kind's evidence as its schema reads it: a fact check's citations by ``cit_`` TypeID, with the hash of the
    passage found now (never the passage)."""
    if check.kind != "fact_check":
        return dict(check.evidence)
    rows = cast("list[Mapping[str, Any]]", check.evidence.get("citations") or [])
    citations: list[Body] = []
    for row in rows:
        entry: Body = {"citation": encode("cit", uuid.UUID(str(row["citation"]))), "outcome": row["outcome"]}
        if row.get("observed_sha256") is not None:
            entry["observed_quote_sha256"] = row["observed_sha256"]
        if row.get("http_status") is not None:
            entry["http_status"] = row["http_status"]
        citations.append(entry)
    return {"citations": citations}


def mark_body(mark: Mark) -> Body:
    """``ResultMark``, with the record whose own mark it is."""
    return {
        "mark": mark.kind.value,
        "because": mark.because,
        "since": format_time(mark.since),
        "result": result_ref_body(mark.on),
    }


def result_ref_body(label: ResultLabel) -> Body:
    """``ResultRef``: a result's id, kind and title."""
    return {"id": encode("res", label.id), "kind": label.kind.value, "title": label.title}


def approver_inputs_body(found: ApproverInputs) -> Body:
    """``ApproverInputs`` without ``member``, which the request names."""
    return {
        "inputs": found.inputs,
        "wrote_count": found.wrote_count,
        "wrote": [result_ref_body(written.label) for written in found.wrote],
        "produced": [result_ref_body(label) for label in found.produced],
    }


def citation_body(citation: Citation) -> Body:
    """``Citation``: the target, the client's retrieval report, the quote as erasable texts (null once erased or when
    the organization keeps hashes only), the hash baton computed and the latest fact check."""
    quote: Body | None = None
    if citation.exact is not None:
        quote = {"type": "TextQuoteSelector", "exact": citation.exact.text}
        if citation.prefix is not None:
            quote["prefix"] = citation.prefix.text
        if citation.suffix is not None:
            quote["suffix"] = citation.suffix.text
    target = citation.target
    return {
        "id": encode("cit", citation.id),
        "ordinal": citation.ordinal,
        "uri": target.uri,
        "doi": target.doi,
        "result": _id("res", target.result_id),
        "part": dict(citation.part) if citation.part is not None else None,
        "retrieved_at": format_time(citation.retrieved_at),
        "etag": citation.etag,
        "last_modified": citation.last_modified,
        "quote": quote,
        "quote_sha256": citation.quote_sha256,
        "archive_url": citation.archive_url,
        "archive_datetime": format_time(citation.archive_at) if citation.archive_at is not None else None,
        "latest_check": citation.latest_outcome.value if citation.latest_outcome is not None else None,
        "latest_check_at": format_time(citation.latest_checked_at) if citation.latest_checked_at is not None else None,
    }


def check_body(check: Check, book: ReferenceBook) -> Body:
    return {
        "id": encode("chk", check.id),
        "result": encode("res", check.result_id),
        "command": check.command,
        "outcome": check.outcome.value,
        "output_sha256": check.output_sha256,
        "summary": _authored(check.summary, book, SUMMARY_LIMIT),
        "ran_by": book.attribution(_ran_by(check), check.ran_at),
        "ran_at": format_time(check.ran_at),
        "kind": check.kind,
        **({"kind_ref": check.kind_ref} if check.kind_ref is not None else {}),
        "evidence": evidence_body(check),
        "independent": check.independent,
    }


def _ran_by(check: Check) -> Attribution:
    if check.ran_by is not None:
        return check.ran_by
    raise ValueError("a stored check names who ran it")


def approver_wrote_body(wrote: ApproverWrote | None, labels: Mapping[uuid.UUID, ResultLabel]) -> Body | None:
    """``ApproverWrote``: the kept inputs, each named as people name it now beside the version the approval saw. A
    result is never deleted, so each kept input has its label."""
    if wrote is None:
        return None
    return {
        "count": wrote.count,
        "inputs": [
            {"result": result_ref_body(labels[result]), "version": version}
            for result, version in wrote.inputs
            if result in labels
        ],
    }


def approval_body(
    approval: Approval, target_ref: str, book: ReferenceBook, labels: Mapping[uuid.UUID, ResultLabel] | None = None
) -> Body:
    """``labels``: the inputs ``approval.approver_wrote`` names, read with the approval."""
    return {
        "id": encode("apr", approval.id),
        "target_kind": approval.target_kind.value,
        "target": target_ref,
        "verdict": approval.verdict.value,
        "covers_version": approval.covers_version,
        "evidence": [
            encode("res" if approval.evidence_kind is EvidenceKind.RESULT else "chk", record)
            for record in approval.evidence
        ],
        "reason": _authored(approval.reason, book, REASON_LIMIT),
        "approver": book.attribution(approval.approver, approval.created_at),
        "self_approved_single_member": approval.self_approved_single_member,
        "approver_wrote": approver_wrote_body(approval.approver_wrote, labels or {}),
        "created_at": format_time(approval.created_at),
    }


def _figure(figure: Figure) -> Body:
    return {
        "wall_minutes": figure.wall_minutes,
        "agent_minutes": figure.agent_minutes,
        "suppressed": figure.suppressed,
    }


def _attributions(views: Iterable[ResultView]) -> list[Attribution]:
    found: list[Attribution] = []
    for view in views:
        if view.result.producer is not None:
            found.append(view.result.producer)
        found.extend(check.ran_by for check in view.checks if check.ran_by is not None)
        found.extend(approval.approval.approver for approval in view.approvals)
    return found


def _authors(views: Iterable[ResultView]) -> list[uuid.UUID]:
    authors: list[uuid.UUID] = []
    for view in views:
        texts = [check.summary for check in view.checks] + [approval.approval.reason for approval in view.approvals]
        authors.extend(text.author_member_id for text in texts if text is not None and text.author_member_id)
    return authors


@service
class LedgerBodies:
    def __init__(self, references: References, execution: Execution) -> None:
        """``execution`` answers the run of each result's step (``Result.run``), once per answer."""
        self._references = references
        self._execution = execution

    async def _runs(self, org_id: uuid.UUID, views: Iterable[ResultView]) -> Mapping[uuid.UUID, uuid.UUID]:
        steps = {view.result.step_id for view in views if view.result.step_id is not None}
        return await self._execution.step_runs(org_id, steps) if steps else {}

    async def results(self, org_id: uuid.UUID, views: Sequence[ResultView]) -> list[Body]:
        book = await self._references.book(org_id, attributions=_attributions(views), members=_authors(views))
        runs = await self._runs(org_id, views)
        return [self._result(view, book, runs) for view in views]

    def _result(self, view: ResultView, book: ReferenceBook, runs: Mapping[uuid.UUID, uuid.UUID]) -> Body:
        result = view.result
        run = runs.get(result.step_id) if result.step_id is not None else None
        return {
            "id": encode("res", result.id),
            "kind": result.kind.value,
            "natural_key": result.natural_key,
            "source": result.source.value,
            "state": result.state.value,
            "details": details_body(result),
            "project": _id("prj", result.project_id),
            "activity": _id("act", result.activity_id),
            "step": _id("stp", result.step_id),
            "run": _id("run", run),
            "item": view.item_human_id,
            "attribution": book.attribution(result.producer, result.recorded_at)
            if result.producer is not None
            else None,
            "unattributed": result.session_id is None,
            "checks": [check_body(check, book) for check in view.checks],
            "approvals": [approval_body(a.approval, a.target_ref, book, a.labels) for a in view.approvals],
            "superseded_by": _id("res", result.superseded_by_result_id),
            "self_approved_single_member": result.self_approved_single_member,
            "recorded_at": format_time(result.recorded_at),
            "version": result.version,
            **({"kind_ref": result.kind_ref} if result.kind_ref is not None else {}),
            "marks": [mark_body(mark) for mark in view.marks],
        }

    async def findings(self, org_id: uuid.UUID, views: Sequence[FindingView]) -> list[Body]:
        """``Finding``: its result, the statement as authored text, and its citations in ordinal order."""
        authors = [v.finding.statement.author_member_id for v in views if v.finding.statement is not None]
        book = await self._references.book(
            org_id,
            attributions=_attributions([v.result for v in views]),
            members=[*_authors([v.result for v in views]), *(a for a in authors if a)],
        )
        runs = await self._runs(org_id, [v.result for v in views])
        bodies: list[Body] = []
        for view in views:
            finding = view.finding
            statement = _authored(finding.statement, book, STATEMENT_LIMIT)
            bodies.append(
                {
                    "result": self._result(view.result, book, runs),
                    "statement": statement or {"text": "", "author": None},
                    "confidence": finding.confidence.value if finding.confidence is not None else None,
                    "topic": finding.topic,
                    "citations": [citation_body(c) for c in sorted(finding.citations, key=lambda c: c.ordinal)],
                    "used_by": [encode("res", result_id) for result_id in view.used_by],
                }
            )
        return bodies

    async def finding(self, view: FindingView) -> Body:
        return (await self.findings(view.finding.org_id, [view]))[0]

    async def finding_page(self, org_id: uuid.UUID, page: Page[FindingView]) -> Body:
        return {"items": await self.findings(org_id, page.items), "next_cursor": page.next_cursor}

    async def result(self, view: ResultView) -> Body:
        return (await self.results(view.result.org_id, [view]))[0]

    async def result_page(self, org_id: uuid.UUID, page: Page[ResultView]) -> Body:
        return {"items": await self.results(org_id, page.items), "next_cursor": page.next_cursor}

    async def check(self, view: CheckView) -> Body:
        check = view.check
        authors = [check.summary.author_member_id] if check.summary and check.summary.author_member_id else []
        attributions = [check.ran_by] if check.ran_by is not None else []
        book = await self._references.book(check.org_id, attributions=attributions, members=authors)
        return check_body(check, book)

    async def approval(self, view: ApprovalView) -> Body:
        approval = view.approval
        reason = approval.reason
        authors = [reason.author_member_id] if reason is not None and reason.author_member_id else []
        book = await self._references.book(approval.org_id, attributions=[approval.approver], members=authors)
        return approval_body(approval, view.target_ref, book, view.labels)

    @staticmethod
    def edge(view: EdgeView) -> Body:
        edge = view.edge
        return {
            "id": encode("tre", edge.id),
            "from": str(edge.from_ref),
            "relation": edge.relation.value,
            "to": str(edge.to_ref),
            "plan": edge.plan_ref,
            "depth": view.depth,
            "created_at": format_time(edge.created_at),
        }

    async def trace(self, org_id: uuid.UUID, view: TraceView) -> Body:
        nodes = [view.start, *view.nodes]
        attributions = [n.facts.attribution for n in nodes if n.facts is not None and n.facts.attribution is not None]
        book = await self._references.book(org_id, attributions=attributions)
        return {
            "start": self._node(view.start, book),
            "nodes": [self._node(node, book) for node in view.nodes],
            "edges": [self.edge(edge) for edge in view.edges],
            "next_cursor": view.next_cursor,
        }

    @staticmethod
    def _node(node: NodeView, book: ReferenceBook) -> Body:
        facts = node.facts
        attribution = None
        if facts is not None and facts.attribution is not None and facts.at is not None and not node.restricted:
            attribution = book.attribution(facts.attribution, facts.at)
        return {
            "ref": str(node.ref),
            "type": node.ref.type.value,
            "label": node.label,
            "state": node.state,
            "attribution": attribution,
            "unattributed": node.unattributed,
            "restricted": node.restricted,
            "imported_checks": {"hash_checked": node.imported_checks[0], "link_checked": node.imported_checks[1]}
            if node.imported_checks is not None
            else None,
        }

    @staticmethod
    def time(view: TimeView) -> Body:
        body: Body = {
            "scope": {"kind": view.scope.value, "id": view.scope_id},
            "from": format_time(view.start),
            "to": format_time(view.end),
            "month": view.month,
            "wall_minutes": view.total.wall_minutes,
            "agent_minutes": view.total.agent_minutes,
            "contributors": view.total.contributors,
            "suppressed": view.total.suppressed,
        }
        if view.groups:
            body["groups"] = [{"key": group.key, **_figure(group.figure)} for group in view.groups]
        return body

    @staticmethod
    def estimates(view: EstimatesView) -> Body:
        return {
            "scope": view.scope,
            "rows": [
                {
                    "ref": row.ref,
                    "kind_of_work": row.kind_of_work,
                    "estimate_minutes": row.estimate_minutes,
                    "actual_minutes": row.actual_minutes,
                    "ratio": row.ratio,
                    "suppressed": row.suppressed,
                }
                for row in view.rows
            ],
            "month": view.month,
            **({"final_from": format_time(view.final_from)} if view.final_from is not None else {}),
        }

    @staticmethod
    def export(view: ExportView) -> Body:
        return {"rows": [dict(row) for row in view.rows]}
