"""Findings with their citations (R44.1, R44.2, R44.6, ADR 0032): the use cases behind recordFinding, getFinding
and listFindings.

A finding is recorded as a result of kind ``finding`` (attribution, state, checks and approvals are the result's) and
its finding row with one citation per source, in one unit. The kind's registry version validates the statement and
citations as sent; baton computes each quote's hash, stores the statement and quotes as erasable texts unless the
organization keeps hashes only (``store_quotes``), never fetches a source (D87), and links the finding in the trace:
``baton:cites`` to each citation, ``wasQuotedFrom`` from each citation to its source, ``hadPrimarySource`` to the first.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from pyfly.container import Provider, service

from baton_protocol.ids import decode, is_typeid
from baton_server.journal.application.api import AsOf, Journal
from baton_server.ledger.application.access import LedgerAccess, require_scope
from baton_server.ledger.application.commands import GetFinding, ListFindings, RecordFinding
from baton_server.ledger.application.ports import (
    FindingMark,
    FindingQuery,
    FindingRepository,
    ResultRepository,
    TraceGraph,
    WalkQuery,
)
from baton_server.ledger.application.results import ResultService
from baton_server.ledger.application.views import FindingView
from baton_server.ledger.domain.findings import (
    AFFIX_LIMIT,
    QUOTE_LIMIT,
    STATEMENT_LIMIT,
    Finding,
    StoredQuote,
    require_cited,
)
from baton_server.ledger.domain.refs import Direction, NodeRef, Relation, source_key
from baton_server.ledger.domain.results import Result, ResultDetails, ResultKind
from baton_server.ledger.domain.values import parse_enum
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.work.application.api import ItemDirectory

USED_BY_LIMIT = 500


def registry_details(command: RecordFinding) -> dict[str, Any]:
    """The finding as its kind's schema reads it (``baton:result-kind/finding@1``): each citation's target and archive
    as objects; a document part is the contract's alone and is checked by the request's model."""
    citations: list[dict[str, Any]] = []
    for sent in command.citation_wire:
        target = {name: sent[name] for name in ("uri", "doi", "result") if sent.get(name) is not None}
        names = ("retrieved_at", "etag", "last_modified", "selector", "quote_sha256")
        cited = {name: sent[name] for name in names if sent.get(name) is not None}
        if sent.get("archive_url") is not None:
            archive = {"url": sent["archive_url"]}
            if sent.get("archive_datetime") is not None:
                archive["datetime"] = sent["archive_datetime"]
            cited["archive"] = archive
        citations.append({"target": target, **cited})
    details: dict[str, Any] = {"statement": command.statement, "citations": citations}
    if command.confidence is not None:
        details["confidence"] = command.confidence
    if command.topic is not None:
        details["topic"] = command.topic
    return details


def cites_key(value: str) -> str:
    """``listFindings``' ``cites``: a result's TypeID, a DOI, or a source URI, as ``citations.target_key`` holds it."""
    if is_typeid(value, "res"):
        return f"result:{decode(value, 'res')}"
    try:
        return source_key(doi=value) if value.startswith("10.") else source_key(uri=value)
    except ValueError as error:
        raise ValidationFailed(
            "cites is a res_ id, a DOI or an absolute URI.", errors=[("/query/cites", "not a source")]
        ) from error


@service
class FindingService:
    def __init__(
        self,
        results: ResultService,
        result_rows: ResultRepository,
        findings: Provider[FindingRepository],
        graph: TraceGraph,
        access: LedgerAccess,
        journal: Journal,
        clock: DatabaseClock,
        portfolio: PortfolioApi,
        items: ItemDirectory,
    ) -> None:
        self._results = results
        self._rows = result_rows
        self._findings = findings
        self._graph = graph
        self._access = access
        self._journal = journal
        self._clock = clock
        self._portfolio = portfolio
        self._items = items

    async def _text(self, principal: Principal, field: str, text: str | None, limit: int) -> TextField | None:
        if not text:
            return None
        return await self._journal.store_text(
            principal.org_id, field, text, author_member_id=principal.member_id, limit=limit
        )

    async def _cited_results(self, principal: Principal, command: RecordFinding) -> dict[uuid.UUID, NodeRef]:
        """The node of each result a citation names: a result of the organization the caller may see."""
        wanted = [c.target.result_id for c in command.citations if c.target.result_id is not None]
        if not wanted:
            return {}
        found = await self._rows.many(principal.org_id, wanted)
        roles = await self._access.roles(principal)
        nodes: dict[uuid.UUID, NodeRef] = {}
        for index, citation in enumerate(command.citations):
            result_id = citation.target.result_id
            if result_id is None:
                continue
            row = found.get(result_id)
            if row is None or (row.project_id is not None and row.project_id not in roles):
                raise ValidationFailed(
                    "The citation names a result you may not see.",
                    errors=[(f"/citations/{index}/result", "not a result you may see")],
                )
            nodes[result_id] = row.node
        return nodes

    async def _quotes(self, principal: Principal, command: RecordFinding, keep: bool) -> list[StoredQuote]:
        if not keep:
            return [StoredQuote() for _ in command.citations]
        stored: list[StoredQuote] = []
        for citation in command.citations:
            quote = citation.quote
            stored.append(
                StoredQuote(
                    await self._text(principal, "quote_exact", quote.exact, QUOTE_LIMIT),
                    await self._text(principal, "quote_prefix", quote.prefix, AFFIX_LIMIT),
                    await self._text(principal, "quote_suffix", quote.suffix, AFFIX_LIMIT),
                )
            )
        return stored

    async def record_finding(self, command: RecordFinding) -> FindingView:
        principal = command.principal
        require_scope(principal, Scope.LEDGER)
        producer = await self._results.acting(principal, command.session_id)
        links, _ = await self._results.links_of(
            principal,
            project_id=command.project_id,
            item=command.item,
            activity_id=command.activity_id,
            step_id=command.step_id,
        )
        await self._access.require_contributor(principal, links.project_id, "project")
        require_cited(command.citations)
        version = await self._results.definition_of_finding(
            principal.org_id, command.kind_ref, registry_details(command)
        )
        nodes = await self._cited_results(principal, command)
        policy = (await self._portfolio.effective_policy(principal.org_id, links.project_id)).values
        statement = await self._text(principal, "statement", command.statement, STATEMENT_LIMIT)
        if statement is None:
            raise ValidationFailed("A finding states what it found.", errors=[("/statement", "required")])
        result_id = uuid7()
        finding, drafts = Finding.record(
            result_id=result_id,
            org_id=principal.org_id,
            project_id=links.project_id,
            statement=statement,
            confidence=command.confidence,
            topic=command.topic,
            citations=command.citations,
            ids=iter(uuid7, None),
            quotes=await self._quotes(principal, command, bool(policy.get("store_quotes", True))),
        )
        result, events = Result.record(
            id=result_id,
            org_id=principal.org_id,
            kind=ResultKind.FINDING,
            definition=version,
            details=ResultDetails(),
            producer=producer,
            links=links,
            now=await self._clock.now(),
        )
        stored = await self._results.record(
            principal, result, [*events, *drafts], producer, fact_edges={"finding.recorded": finding.edges(nodes)}
        )
        await self._findings.get().add(finding)
        view = (await self._results.views(principal, [stored]))[0]
        return FindingView(view, finding, ())

    async def _used_by(self, principal: Principal, finding: Finding, moment: AsOf | None) -> list[uuid.UUID]:
        """Results derived from the finding (``wasDerivedFrom`` to it), the ones the reader may see, by id; as of
        ``moment``, those derived by then."""
        roles = frozenset(await self._access.roles(principal))
        query = WalkQuery((finding.node,), Direction.DOWN, 1, frozenset({Relation.WAS_DERIVED_FROM}), roles)
        page = await self._graph.walk(principal.org_id, query, PageRequest.of(USED_BY_LIMIT, None), moment=moment)
        derived = await self._rows.by_nodes(
            principal.org_id, {step.edge.from_ref for step in page.items}, moment=moment
        )
        return sorted({result.id for result in derived.values()}, key=str)

    async def _views(
        self, principal: Principal, findings: Sequence[Finding], moment: AsOf | None = None
    ) -> list[FindingView]:
        rows = await self._rows.many(principal.org_id, [f.id for f in findings], moment=moment)
        results = await self._results.views(principal, [rows[f.id] for f in findings if f.id in rows], moment=moment)
        by_id = {view.result.id: view for view in results}
        return [
            FindingView(by_id[f.id], f, await self._used_by(principal, f, moment)) for f in findings if f.id in by_id
        ]

    async def get_finding(self, query: GetFinding) -> FindingView:
        """``getFinding``; as of ``query.moment``, the finding with its citations, checks and marks as they stood
        then (404 ``did_not_exist_as_of`` when it was recorded later and the caller sees it now)."""
        principal = query.principal
        require_scope(principal, Scope.READ)
        moment = query.moment
        result = await self._rows.get(principal.org_id, query.result_id, moment=moment)
        if result is None and moment is not None:
            present = await self._rows.get(principal.org_id, query.result_id)
            if present is not None and present.kind is ResultKind.FINDING:
                await self._access.require_visible(principal, present.project_id, "finding")
                raise NotFound.did_not_exist("finding", moment.committed_at)
        if result is None or result.kind is not ResultKind.FINDING:
            raise NotFound("finding")
        await self._access.require_visible(principal, result.project_id, "finding")
        finding = await self._findings.get().get(principal.org_id, result.id, moment=moment)
        if finding is None:
            raise NotFound("finding")
        return (await self._views(principal, [finding], moment))[0]

    async def list_findings(self, query: ListFindings) -> Page[FindingView]:
        principal = query.principal
        require_scope(principal, Scope.READ)
        roles = await self._access.roles(principal)
        if query.project_id is not None and query.project_id not in roles:
            raise NotFound("project")
        item_id: uuid.UUID | None = None
        if query.item is not None:
            found = (await self._items.items_by_human_id(principal.org_id, [query.item])).get(query.item)
            if found is None or (found.project_id is not None and found.project_id not in roles):
                raise NotFound("item")
            item_id = found.id
        page = await self._findings.get().list(
            principal.org_id,
            FindingQuery(
                visible_projects=frozenset(roles),
                projectless=principal.member_id is not None or principal.service_account_id is not None,
                project_id=query.project_id,
                item_id=item_id,
                step_id=query.step_id,
                topic=query.topic,
                cites=cites_key(query.cites) if query.cites is not None else None,
                mark=parse_enum(FindingMark, query.mark, "/query/mark") if query.mark is not None else None,
            ),
            query.page,
            moment=query.moment,
        )
        return Page(await self._views(principal, list(page.items), query.moment), page.next_cursor)

    async def findings_of(self, principal: Principal, result_ids: Sequence[uuid.UUID]) -> Mapping[uuid.UUID, Finding]:
        return await self._findings.get().many(principal.org_id, result_ids)
