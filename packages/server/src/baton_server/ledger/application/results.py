"""Results, checks and approvals (R33, R44): the use cases behind recordResult, recordCheck, approveResult,
rejectResult, getResult and listResults, and what other contexts record through the ledger's API.

Result and check kinds are registry data: each write names, or resolves to, the exact version of its kind, whose
schema validates the details or the evidence (ADR 0032, ADR 0033). A fact check re-checks a finding's citations as its
client observed them, and an independent one becomes each citation's latest outcome, which the marks are read from.

Every method runs in the handler's ``@transactional`` unit: it checks the caller, changes the records, appends one
journal entry per entry draft on the project's chain (the organization's for a result without a project) and
writes the trace edges of the fact with that entry's id (ADR 0012).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any, cast

from pyfly.container import Provider, service

from baton_protocol.ids import decode, encode, is_typeid
from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import AsOf, Entry, Journal
from baton_server.ledger.application.access import LedgerAccess, require_scope
from baton_server.ledger.application.commands import (
    ApproveResult,
    GetResult,
    ListResults,
    RecordCheck,
    RecordResult,
    RejectResult,
)
from baton_server.ledger.application.inputs import ApproverInputs, InputsReader
from baton_server.ledger.application.marks import MarkReader
from baton_server.ledger.application.ports import (
    ApprovalRepository,
    CheckRepository,
    Directory,
    Execution,
    FindingRepository,
    ResultQuery,
    ResultRepository,
    TraceEdge,
    TraceGraph,
    WalkQuery,
)
from baton_server.ledger.application.views import (
    ApprovalView,
    CheckView,
    Contribution,
    EvidenceApproval,
    EvidenceCheck,
    EvidenceResult,
    ResultView,
    StepEvidence,
)
from baton_server.ledger.domain.approvals import (
    Approval,
    ApprovalRules,
    ApproverWrote,
    EvidenceKind,
    Producer,
    TargetKind,
    Verdict,
    self_approved,
)
from baton_server.ledger.domain.checks import COMMAND_KINDS, Check, CheckKind, independent_of, safe_command
from baton_server.ledger.domain.findings import Citation, CitationCheck, CitationOutcome, fact_check_outcome, observe
from baton_server.ledger.domain.marks import Mark, merged
from baton_server.ledger.domain.refs import Direction, NodeRef, NodeType, Relation, check_edge
from baton_server.ledger.domain.results import (
    CheckOutcome,
    KindDefinition,
    Result,
    ResultDetails,
    ResultKind,
    ResultLinks,
    ResultState,
    SupersedeReason,
    pull_request_number,
)
from baton_server.ledger.domain.titles import ResultLabel, result_title
from baton_server.ledger.domain.values import REASON_LIMIT, parse_enum
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.registry.application.api import RegistryApi
from baton_server.shared.kernel.assignment import Channel, channel_of
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.work.application.api import ItemDirectory

SUMMARY_LIMIT = 2_000
TEAM_VIEW_LIMIT = 5_000
STEP_RESULTS_LIMIT = 500
ITEM_RESULT_PAGE = 500
ITEM_RESULT_PAGES = 4  # at most 2,000 live results for one board page's items


def _bad(pointer: str, message: str) -> ValidationFailed:
    return ValidationFailed(message, errors=[(pointer, message)])


def _required_checks(kinds: Sequence[str]) -> ValidationFailed:
    """An approval of a step that requires checks names one of them, and the refusal names the kinds (R37.10)."""
    named = " or ".join(sorted(set(kinds)))
    return _bad("/evidence", f"this step requires a {named} check: name the checks it relies on")


def wire_id(value: Any, prefix: str, pointer: str) -> uuid.UUID:
    """A TypeID the registry already checked the pattern of, as its UUID."""
    if not isinstance(value, str) or not is_typeid(value, prefix):
        raise _bad(pointer, f"a {prefix}_ id")
    return decode(value, prefix)


def chain_of(org_id: uuid.UUID, project_id: uuid.UUID | None) -> ChainRef:
    return ChainRef.project(project_id) if project_id is not None else ChainRef.organization(org_id)


def entry_of(entries: Sequence[Entry], entry_type: str, subject_id: uuid.UUID) -> uuid.UUID:
    """The id of the entry a fact's trace edges ride on (events.md: "implicit edges ride on the fact's entry")."""
    return next(e.id for e in entries if e.type == entry_type and e.subject_id == str(subject_id))


def acts_as_person(principal: Principal, approver: Attribution) -> bool:
    """Whether an approval is the person's own: the call acts as the person (``channel_of``: the console, an admin
    token, or the device token with a used person confirmation) and names no agent's session. A device token
    without a confirmation and every token an agent holds are agents, though a device token names no agent."""
    return approver.agent_id is None and channel_of(principal) is not Channel.AGENT


@service
class ResultService:
    def __init__(
        self,
        results: ResultRepository,
        checks: CheckRepository,
        approvals: ApprovalRepository,
        graph: TraceGraph,
        access: LedgerAccess,
        journal: Journal,
        clock: DatabaseClock,
        portfolio: PortfolioApi,
        items: ItemDirectory,
        execution: Execution,
        directory: Directory,
        registry: RegistryApi,
        findings: Provider[FindingRepository],
        marks: MarkReader,
    ) -> None:
        self._results = results
        self._checks = checks
        self._approvals = approvals
        self._graph = graph
        self._access = access
        self._journal = journal
        self._clock = clock
        self._portfolio = portfolio
        self._items = items
        self._execution = execution
        self._directory = directory
        self._registry = registry
        self._findings = findings
        self._marks = marks
        self._input_reader = InputsReader(results, findings, marks)

    # -- shared steps --------------------------------------------------------------------------------------------

    async def _text(self, principal: Principal, field: str, text: str | None, limit: int) -> TextField | None:
        if not text:
            return None
        return await self._journal.store_text(
            principal.org_id, field, text, author_member_id=principal.member_id, limit=limit
        )

    async def acting(self, principal: Principal, session_id: uuid.UUID | None) -> Attribution:
        """The caller's attribution, with the session it names when that session is the caller's own (else 404)."""
        attribution = principal.attribution()
        if session_id is None or session_id == principal.session_id:
            return attribution
        session = await self._execution.session(principal, session_id)
        if session is None:
            raise NotFound("session")
        return dataclasses.replace(
            attribution,
            session_id=session.session_id,
            agent_id=session.agent_id or attribution.agent_id,
            device_id=session.device_id or attribution.device_id,
        )

    async def _record(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, events: Sequence[EntryDraft], attribution: Attribution
    ) -> list[Entry]:
        return await self._journal.record(
            org_id, chain_of(org_id, project_id), events, attribution, project_id=project_id
        )

    async def _edges(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID | None,
        entry_id: uuid.UUID,
        links: Sequence[tuple[NodeRef, Relation, NodeRef]],
    ) -> None:
        if not links:
            return
        now = await self._clock.now()
        edges: list[TraceEdge] = []
        for from_ref, relation, to_ref in links:
            check_edge(from_ref, relation, to_ref)
            edges.append(TraceEdge(uuid7(), org_id, from_ref, relation, to_ref, entry_id, now, project_id))
        await self._graph.add(edges)

    async def _result(self, principal: Principal, result_id: uuid.UUID, moment: AsOf | None = None) -> Result:
        """The result the caller may see; as of ``moment``, as it stood then (404 ``did_not_exist_as_of`` when it was
        recorded later and the caller sees it now)."""
        result = await self._results.get(principal.org_id, result_id, moment=moment)
        if result is None:
            if moment is not None:
                present = await self._results.get(principal.org_id, result_id)
                if present is not None:
                    await self._access.require_visible(principal, present.project_id, "result")
                    raise NotFound.did_not_exist("result", moment.committed_at)
            raise NotFound("result")
        await self._access.require_visible(principal, result.project_id, "result")
        return result

    async def views(
        self, principal: Principal, results: Sequence[Result], *, moment: AsOf | None = None
    ) -> list[ResultView]:
        """Results with their checks, approvals and item ids, in one query per kind of record; as of ``moment``,
        the checks, approvals and marks as they stood then."""
        if not results:
            return []
        org_id = principal.org_id
        ids = [result.id for result in results]
        checks = await self._checks.for_results(org_id, ids, moment=moment)
        approvals = await self._approvals.for_targets(org_id, TargetKind.RESULT, ids, moment=moment)
        items = await self._items.item_summaries(org_id, {r.item_id for r in results if r.item_id is not None})
        marks = await self._marks.marks(org_id, results, frozenset(await self._access.roles(principal)), moment=moment)
        labels = await self.approval_labels(org_id, [a for found in approvals.values() for a in found])
        return [
            ResultView(
                result,
                checks.get(result.id, []),
                [ApprovalView(a, encode("res", result.id), labels) for a in approvals.get(result.id, [])],
                items[result.item_id].human_id if result.item_id is not None and result.item_id in items else None,
                marks.get(result.id, ()),
            )
            for result in results
        ]

    # -- results -------------------------------------------------------------------------------------------------

    async def links_of(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID | None,
        item: str | None,
        activity_id: uuid.UUID | None,
        step_id: uuid.UUID | None,
    ) -> tuple[ResultLinks, str | None]:
        """The work a new result belongs to (R33.2): its project from the item, activity or step it names."""
        item_id: uuid.UUID | None = None
        if item is not None:
            found = (await self._items.items_by_human_id(principal.org_id, [item])).get(item)
            if found is None:
                raise NotFound("item")
            item_id = found.id
            project_id = self._same_project(project_id, found.project_id, "/item")
        if activity_id is not None or step_id is not None:
            site = await self._execution.site(principal, activity_id=activity_id, step_id=step_id)
            if site is None:
                raise NotFound("activity" if step_id is None else "step")
            project_id = self._same_project(project_id, site.project_id, "/activity")
            item_id = item_id or site.item_id
        return ResultLinks(project_id, activity_id, step_id, item_id), item

    @staticmethod
    def _same_project(chosen: uuid.UUID | None, found: uuid.UUID | None, pointer: str) -> uuid.UUID | None:
        if chosen is not None and found is not None and chosen != found:
            raise ValidationFailed("The result names work of another project.", errors=[(pointer, "another project")])
        return chosen or found

    async def definition(
        self, org_id: uuid.UUID, kind: str, kind_ref: str | None, details: ResultDetails
    ) -> KindDefinition:
        """The kind's version the details follow (``kind_ref`` exactly, else the newest of ``kind``), validated by the
        registry against that version's schema (422 ``schema-version-unknown``, ``schema-withdrawn`` or
        ``validation``)."""
        version = await self._registry.result_kind(org_id, kind=kind, kind_ref=kind_ref, details=details.to_wire())
        return KindDefinition(version.ref, version.natural_key, version.document_like)

    async def definition_of_finding(
        self, org_id: uuid.UUID, kind_ref: str | None, details: Mapping[str, Any]
    ) -> KindDefinition:
        """The finding kind's version, with the statement and citations as sent validated against its schema."""
        version = await self._registry.result_kind(
            org_id, kind=ResultKind.FINDING.value, kind_ref=kind_ref, details=details
        )
        return KindDefinition(version.ref, version.natural_key, version.document_like)

    async def _inputs(self, principal: Principal, result: Result) -> list[Result]:
        """An analysis's inputs: results of the organization the caller may see (422 at the input otherwise)."""
        if not result.details.inputs:
            return []
        found = await self._results.many(principal.org_id, result.details.inputs)
        roles = await self._access.roles(principal)
        inputs: list[Result] = []
        for index, input_id in enumerate(result.details.inputs):
            row = found.get(input_id)
            if row is None or (row.project_id is not None and row.project_id not in roles):
                raise _bad(f"/details/inputs/{index}", "not a result you may see")
            inputs.append(row)
        return inputs

    async def record_result(self, command: RecordResult) -> ResultView:
        principal = command.principal
        require_scope(principal, Scope.LEDGER)
        if command.kind == ResultKind.FINDING.value:
            raise _bad("/kind", "record a finding with its citations through recordFinding")
        producer = await self.acting(principal, command.session_id)
        links, item_human_id = await self.links_of(
            principal,
            project_id=command.project_id,
            item=command.item,
            activity_id=command.activity_id,
            step_id=command.step_id,
        )
        await self._access.require_contributor(principal, links.project_id, "project")
        definition = await self.definition(principal.org_id, command.kind, command.kind_ref, command.details)
        result, events = Result.record(
            id=uuid7(),
            org_id=principal.org_id,
            kind=command.kind,
            definition=definition,
            details=command.details,
            producer=producer,
            links=links,
            now=await self._clock.now(),
            claim=command.claim,
            committed=command.paths,
        )
        inputs = await self._inputs(principal, result)
        recorded = await self.record(
            principal, result, events, producer, supersedes=command.supersedes, derived_from=inputs
        )
        if recorded is result:
            return ResultView(result, (), (), item_human_id)
        return (await self.views(principal, [recorded]))[0]  # the live result of this natural key

    async def record(
        self,
        principal: Principal,
        result: Result,
        events: list[EntryDraft],
        producer: Attribution,
        *,
        supersedes: uuid.UUID | None = None,
        items: Collection[uuid.UUID] = (),
        derived_from: Sequence[Result] = (),
        entry_type: str = "result.recorded",
        fact_edges: Mapping[str, Sequence[tuple[NodeRef, Relation, NodeRef]]] | None = None,
    ) -> Result:
        """Store a new result, or answer the live one with its natural key (a hook and an agent reporting one commit
        record it once). ``items`` are further work items it is part of (a merge closes several); ``derived_from`` the
        results it was made from (an analysis's inputs, ``wasDerivedFrom``); ``fact_edges`` further edges by the type of
        the entry of ``events`` they ride on (a finding's citations on ``finding.recorded``)."""
        org_id = principal.org_id
        existing = await self._results.get_live(org_id, result.natural_key)
        if existing is not None:
            return existing
        drafts = list(events)
        links: list[tuple[NodeRef, Relation, NodeRef]] = []
        if supersedes is not None:
            old = await self._results.get(org_id, supersedes)
            if old is None or old.org_id != org_id:
                raise NotFound("result")
            stored = old.version
            drafts.extend(old.supersede(result.id, SupersedeReason.NEWER, actor=producer))
            await self._results.save(old, based_on=stored)
            links.append((result.node, Relation.WAS_DERIVED_FROM, old.node))
        links.extend((result.node, Relation.WAS_DERIVED_FROM, source.node) for source in derived_from)
        if not await self._results.add_unless_live(result):
            winner = await self._results.get_live(org_id, result.natural_key)
            if winner is None:
                raise NotFound("result")
            return winner
        entries = await self._record(org_id, result.project_id, drafts, producer)
        entry_id = entry_of(entries, entry_type, result.id)
        node = result.node
        for step_id, node_type in (
            (result.step_id, NodeType.STEP),
            (result.activity_id, NodeType.ACTIVITY),
            (result.session_id, NodeType.SESSION),
        ):
            if step_id is not None:
                links.append((node, Relation.WAS_GENERATED_BY, NodeRef.of(node_type, step_id)))
        if result.member_id is not None:
            links.append((node, Relation.WAS_ATTRIBUTED_TO, NodeRef.of(NodeType.MEMBER, result.member_id)))
        part_of = set(items) | (
            {result.item_id} if result.item_id is not None and result.activity_id is None else set()
        )
        if part_of:
            summaries = await self._items.item_summaries(org_id, part_of)
            links.extend((node, Relation.PART_OF, NodeRef.item(s.human_id)) for s in summaries.values())
        await self._edges(org_id, result.project_id, entry_id, links)
        for fact, edges in (fact_edges or {}).items():
            await self._edges(org_id, result.project_id, entry_of(entries, fact, result.id), edges)
        return result

    async def record_many(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID | None,
        producer: Attribution,
        made: Sequence[tuple[Result, list[EntryDraft]]],
    ) -> list[Result]:
        """Store many new results of one project and producer, as ``record`` stores each with no superseded result,
        no inputs and no further items: a result whose natural key has a live result is skipped, and the others are
        recorded with their entries in one journal call and their trace edges in one write. Answers those recorded."""
        if any(result.item_id is not None and result.activity_id is None for result, _ in made):
            raise ValueError("a result of a work item is recorded one at a time, with its item's edge")
        added = await self._results.add_many_unless_live([result for result, _ in made])
        kept = [(result, events) for result, events in made if result.id in added]
        if not kept:
            return []
        entries = await self._record(org_id, project_id, [event for _, events in kept for event in events], producer)
        now = await self._clock.now()
        recorded = {entry.subject_id: entry.id for entry in entries if entry.type == "result.recorded"}
        edges: list[TraceEdge] = []
        for result, _ in kept:
            entry_id = recorded[str(result.id)]
            node = result.node
            links = [
                (node, Relation.WAS_GENERATED_BY, NodeRef.of(node_type, linked))
                for linked, node_type in (
                    (result.step_id, NodeType.STEP),
                    (result.activity_id, NodeType.ACTIVITY),
                    (result.session_id, NodeType.SESSION),
                )
                if linked is not None
            ]
            if result.member_id is not None:
                links.append((node, Relation.WAS_ATTRIBUTED_TO, NodeRef.of(NodeType.MEMBER, result.member_id)))
            for from_ref, relation, to_ref in links:
                check_edge(from_ref, relation, to_ref)
                edges.append(TraceEdge(uuid7(), org_id, from_ref, relation, to_ref, entry_id, now, project_id))
        if edges:
            await self._graph.add(edges)
        return [result for result, _ in kept]

    async def get(self, query: GetResult) -> ResultView:
        require_scope(query.principal, Scope.READ)
        result = await self._result(query.principal, query.result_id, query.moment)
        return (await self.views(query.principal, [result], moment=query.moment))[0]

    async def list_results(self, query: ListResults) -> Page[ResultView]:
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
        page = await self._results.list(
            principal.org_id,
            ResultQuery(
                visible_projects=frozenset(roles),
                projectless=principal.member_id is not None or principal.service_account_id is not None,
                project_id=query.project_id,
                item_id=item_id,
                activity_id=query.activity_id,
                kind=parse_enum(ResultKind, query.kind, "/kind") if query.kind is not None else None,
                state=parse_enum(ResultState, query.state, "/state") if query.state is not None else None,
                unattributed=query.unattributed,
                sha=query.sha,
            ),
            query.page,
            moment=query.moment,
        )
        return Page(await self.views(principal, list(page.items), moment=query.moment), page.next_cursor)

    # -- checks --------------------------------------------------------------------------------------------------

    async def _checked_findings(self, principal: Principal, result: Result) -> list[uuid.UUID]:
        """The findings a fact check of ``result`` covers: the finding itself, or those a report, deck or document
        version was derived from (``wasDerivedFrom``, one hop)."""
        if result.kind is ResultKind.FINDING:
            return [result.id]
        visible = frozenset(await self._access.roles(principal))
        query = WalkQuery((result.node,), Direction.UP, 1, frozenset({Relation.WAS_DERIVED_FROM}), visible)
        page = await self._graph.walk(principal.org_id, query, PageRequest.of(500, None))
        return [decode(step.edge.to_ref.id, "res") for step in page.items if step.edge.to_ref.type is NodeType.FINDING]

    async def _fact_check(
        self, principal: Principal, result: Result, evidence: Mapping[str, Any]
    ) -> tuple[list[CitationCheck], list[Citation], bool]:
        """Each citation the client re-checked, against the passage it cited (``observe``); which citations they were;
        and whether they are every citation of the findings the check covers."""
        entries = cast("list[Mapping[str, Any]]", evidence.get("citations") or [])
        covered = await self._checked_findings(principal, result)
        ids = [wire_id(e.get("citation"), "cit", f"/evidence/citations/{i}/citation") for i, e in enumerate(entries)]
        if len(set(ids)) != len(ids):
            raise _bad("/evidence/citations", "each citation once")
        found = await self._findings.get().citations(principal.org_id, ids)
        observed: list[CitationCheck] = []
        cited: list[Citation] = []
        for index, (citation_id, entry) in enumerate(zip(ids, entries, strict=True)):
            pointer = f"/evidence/citations/{index}"
            citation = found.get(citation_id)
            if citation is None or citation.finding_result_id not in covered:
                raise _bad(f"{pointer}/citation", "not a citation of the finding this check covers")
            observed.append(
                observe(
                    citation,
                    str(entry.get("outcome")),
                    observed_quote=cast("str | None", entry.get("observed_quote")),
                    observed_sha256=cast("str | None", entry.get("observed_quote_sha256")),
                    http_status=cast("int | None", entry.get("http_status")),
                    pointer=pointer,
                )
            )
            cited.append(citation)
        everything = await self._findings.get().many(principal.org_id, covered)
        total = {c.id for finding in everything.values() for c in finding.citations}
        return observed, cited, total <= set(ids)

    async def record_check(self, command: RecordCheck) -> CheckView:
        """A check of any kind (R44.3): its version validates the evidence; a tests check keeps its command as safe
        words, a peer review's comments become the check's erasable summary, and a fact check's outcome follows from
        the citations it re-checked (R44.4). Whether the runner is independent of the producer is recorded (D10)."""
        principal = command.principal
        require_scope(principal, Scope.LEDGER)
        result = await self._result(principal, command.result_id)
        ran_by = await self.acting(principal, command.session_id)
        sent = dict(command.evidence or {})
        if command.kind == "tests" and command.command is not None:
            sent = {"command": command.command, **sent}
            if command.output_sha256 is not None:
                sent.setdefault("output_sha256", command.output_sha256)
        if command.kind in COMMAND_KINDS and not command.command:
            raise _bad("/command", "a tests or ci check names its command")
        version = await self._registry.check_kind(
            principal.org_id, kind=command.kind, kind_ref=command.kind_ref, evidence=sent
        )
        kind = CheckKind(version.name, version.ref, version.independent, version.applies_to)
        kind.require_applies(result.kind.value)
        stored = dict(sent)
        if kind.name == "tests":
            stored["command"] = safe_command(str(sent["command"]))
        summary_text = command.summary
        if "comments" in stored and kind.name == "peer_review":
            if summary_text:
                raise _bad("/evidence/comments", "send the review's comments as evidence.comments or summary, once")
            summary_text = str(stored.pop("comments"))
        outcome: CheckOutcome | str | None = command.outcome
        observed: list[CitationCheck] = []
        cited: list[Citation] = []
        if kind.name == "fact_check":
            observed, cited, covered_all = await self._fact_check(principal, result, sent)
            outcome = fact_check_outcome(outcome, [o.outcome for o in observed], covered_all=covered_all)
            stored = {"citations": [o.to_json() for o in observed]}
        elif outcome is None:
            raise _bad("/outcome", "passed, partial or failed")
        independent = independent_of(ran_by, result.member_id, result.session_id)
        summary = await self._text(principal, "summary", summary_text, SUMMARY_LIMIT)
        now = await self._clock.now()
        check, drafts = Check.record(
            id=uuid7(),
            org_id=principal.org_id,
            result_id=result.id,
            command=command.command or "",
            outcome=outcome,
            output_sha256=command.output_sha256,
            summary=summary,
            ran_by=ran_by,
            now=now,
            kind=kind,
            evidence=stored,
            independent=independent,
            citations=[{k: v for k, v in o.to_json().items() if k != "http_status"} for o in observed],
        )
        based_on = result.version
        changed = result.apply_check(check.id, check.outcome)
        await self._checks.add(check)
        if observed:
            latest: list[Citation] = []
            if independent:  # a producer's own fact check neither sets nor clears a mark (D10)
                for citation, outcome_of in zip(cited, observed, strict=True):
                    citation.checked(outcome_of, check_id=check.id, at=now)
                    latest.append(citation)
            await self._findings.get().record_check(principal.org_id, check.id, observed, latest)
        if changed:
            await self._results.save(result, based_on=based_on)
        entries = await self._record(principal.org_id, result.project_id, [*drafts, *changed], ran_by)
        await self._edges(
            principal.org_id,
            result.project_id,
            entry_of(entries, "check.recorded", check.id),
            [(NodeRef.of(NodeType.CHECK, check.id), Relation.CHECKS, result.node)],
        )
        return CheckView(check)

    # -- approvals -----------------------------------------------------------------------------------------------

    async def _rules(self, principal: Principal, result: Result) -> ApprovalRules:
        kind_of_work: str | None = None
        if result.step_id is not None or result.activity_id is not None:
            site = await self._execution.site(principal, activity_id=result.activity_id, step_id=result.step_id)
            kind_of_work = site.kind_of_work if site is not None else None
        return await self._policy_rules(principal, result.project_id, kind_of_work)

    async def _policy_rules(
        self, principal: Principal, project_id: uuid.UUID | None, kind_of_work: str | None
    ) -> ApprovalRules:
        policy = (await self._portfolio.effective_policy(principal.org_id, project_id)).values
        approvals = policy.get("approvals", {})
        return ApprovalRules(
            single_member_organization=await self._directory.active_members(principal.org_id) == 1,
            single_member_self_approval=bool(approvals.get("single_member_self_approval", True)),
            agent_approvals_for=frozenset(approvals.get("agent_approvals_for", ())),
            kind_of_work=kind_of_work,
        )

    async def decide(self, command: ApproveResult | RejectResult) -> ApprovalView:
        principal = command.principal
        require_scope(principal, Scope.LEDGER)
        verdict = Verdict.APPROVED if isinstance(command, ApproveResult) else Verdict.REJECTED
        result = await self._result(principal, command.result_id)
        await self._access.require_contributor(principal, result.project_id, "result")
        approver = await self.acting(principal, command.session_id)
        flagged = self_approved(
            approver,
            Producer(result.member_id, result.session_id),
            await self._rules(principal, result),
            as_person=acts_as_person(principal, approver),
        )
        result.require_version(command.covers_version)
        reason = await self._text(principal, "reason", command.reason, REASON_LIMIT)
        wrote = (
            await self._approver_wrote(principal.org_id, [result], result.project_id, approver)
            if verdict is Verdict.APPROVED
            else None
        )
        approval, drafts = Approval.record(
            id=uuid7(),
            org_id=principal.org_id,
            target_kind=TargetKind.RESULT,
            target_id=result.id,
            verdict=verdict,
            approver=approver,
            now=await self._clock.now(),
            self_approved_single_member=flagged,
            covers_version=command.covers_version,
            evidence=list(command.evidence),
            reason=reason,
            approver_wrote=wrote,
        )
        stored = result.version
        if verdict is Verdict.APPROVED:
            checks = (await self._checks.for_results(principal.org_id, [result.id])).get(result.id, [])
            result.approve(
                evidence=list(command.evidence),
                checks=frozenset(check.id for check in checks),
                self_approved_single_member=flagged,
            )
        else:
            result.reject(approval_id=approval.id, by_member_id=approval.approver_member_id)
        await self._approvals.add(approval)
        await self._results.save(result, based_on=stored)
        entries = await self._record(principal.org_id, result.project_id, drafts, approver)
        await self._edges(
            principal.org_id,
            result.project_id,
            entry_of(entries, "approval.recorded", approval.id),
            [(NodeRef.of(NodeType.APPROVAL, approval.id), Relation.APPROVES, result.node)],
        )
        return ApprovalView(
            approval, encode("res", result.id), await self.approval_labels(principal.org_id, [approval])
        )

    async def _approver_wrote(
        self, org_id: uuid.UUID, approved: Sequence[Result], project_id: uuid.UUID | None, approver: Attribution
    ) -> ApproverWrote | None:
        """The inputs of ``approved`` that the approver wrote, as they are now, to keep with the approval (D454): the
        same walk an approver's inputs are read with (``ApproverInputs``)."""
        if approver.member_id is None:
            return None
        found = await self._input_reader.of(org_id, approved, (), project_id, approver.member_id)
        return ApproverWrote(found.wrote_count, tuple((written.label.id, written.version) for written in found.wrote))

    async def named(self, org_id: uuid.UUID, result_id: uuid.UUID) -> tuple[ResultLabel, uuid.UUID | None] | None:
        """A result as people name it (``ResultRef``) and its project; None for an id that names no result."""
        found = (await self._results.many(org_id, [result_id])).get(result_id)
        if found is None:
            return None
        labels = await self._input_reader.labels(org_id, [found])
        return labels[found.id], found.project_id

    async def named_checks(
        self, org_id: uuid.UUID, check_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[Check, ResultLabel, uuid.UUID | None]]:
        """Each check with the result it checks as people name it and that result's project, in three reads; ids
        that name no check are absent."""
        checks = await self._checks.many(org_id, check_ids) if check_ids else {}
        results = await self._results.many(org_id, {check.result_id for check in checks.values()}) if checks else {}
        labels = await self._input_reader.labels(org_id, list(results.values())) if results else {}
        return {
            check.id: (check, labels[check.result_id], results[check.result_id].project_id)
            for check in checks.values()
            if check.result_id in labels
        }

    async def approval_labels(self, org_id: uuid.UUID, approvals: Sequence[Approval]) -> dict[uuid.UUID, ResultLabel]:
        """The inputs these approvals kept (``approver_wrote``), as people name them, in one read."""
        ids = {result for a in approvals if a.approver_wrote is not None for result, _ in a.approver_wrote.inputs}
        found = await self._results.many(org_id, ids) if ids else {}
        return await self._input_reader.labels(org_id, list(found.values())) if found else {}

    async def record_approval(
        self,
        principal: Principal,
        *,
        target_kind: TargetKind,
        target_id: uuid.UUID,
        target_ref: NodeRef,
        project_id: uuid.UUID | None,
        verdict: Verdict = Verdict.APPROVED,
        covers_version: int | None = None,
        reason: TextField | None = None,
        self_approved_single_member: bool = False,
    ) -> Approval:
        """An approval of a plan or a step whose own context decided who may give it (``approval.recorded``)."""
        approval, drafts = Approval.record(
            id=uuid7(),
            org_id=principal.org_id,
            target_kind=target_kind,
            target_id=target_id,
            verdict=verdict,
            approver=principal.attribution(),
            now=await self._clock.now(),
            self_approved_single_member=self_approved_single_member,
            covers_version=covers_version,
            reason=reason,
        )
        await self._approvals.add(approval)
        entries = await self._record(principal.org_id, project_id, drafts, principal.attribution())
        await self._edges(
            principal.org_id,
            project_id,
            entry_of(entries, "approval.recorded", approval.id),
            [(NodeRef.of(NodeType.APPROVAL, approval.id), Relation.APPROVES, target_ref)],
        )
        return approval

    async def step_producers(
        self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> tuple[list[Result], list[Check]]:
        """The step's live results in its run's project and the checks on them: who produced them never approves the
        step (R33.6, D127)."""
        visible = frozenset({project_id}) if project_id is not None else frozenset[uuid.UUID]()
        page = await self._results.list(
            org_id,
            ResultQuery(visible_projects=visible, projectless=project_id is None, step_id=step_id),
            PageRequest.of(STEP_RESULTS_LIMIT, None),
        )
        results = [r for r in page.items if r.state is not ResultState.SUPERSEDED]
        checks = await self._checks.for_results(org_id, [r.id for r in results])
        return results, [check for found in checks.values() for check in found]

    async def step_evidence(self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None) -> StepEvidence:
        """A step's live results, the checks on them, its approvals newest first, and its findings without a
        citation whose latest fact check found the passage unchanged (``findings_cited``)."""
        results, checks = await self.step_producers(org_id, step_id, project_id)
        approvals = (await self._approvals.for_targets(org_id, TargetKind.STEP, [step_id])).get(step_id, [])
        finding_ids = [r.id for r in results if r.kind is ResultKind.FINDING]
        findings = await self._findings.get().many(org_id, finding_ids) if finding_ids else {}
        uncited = tuple(
            result_id
            for result_id in sorted(finding_ids)
            if not any(
                citation.latest_outcome is CitationOutcome.UNCHANGED
                for citation in (findings[result_id].citations if result_id in findings else ())
            )
        )
        return StepEvidence(
            results=tuple(EvidenceResult(r.id, r.kind.value, r.state.value) for r in results),
            checks=tuple(
                EvidenceCheck(c.id, c.kind, c.result_id, c.outcome is CheckOutcome.PASSED, c.independent)
                for c in checks
            ),
            approvals=tuple(
                EvidenceApproval(a.id, a.verdict.value, a.approver.member_id or a.approver.on_behalf_of, a.created_at)
                for a in approvals
            ),
            uncited_findings=uncited,
        )

    async def item_evidence(self, org_id: uuid.UUID, item_id: uuid.UUID, project_id: uuid.UUID | None) -> StepEvidence:
        """What an item's done is decided from (R41.4, R49.5): its live results in its project, the checks on them,
        and the approvals and rejections of each of them, newest first."""
        visible = frozenset({project_id}) if project_id is not None else frozenset[uuid.UUID]()
        page = await self._results.list(
            org_id,
            ResultQuery(visible_projects=visible, projectless=project_id is None, item_id=item_id),
            PageRequest.of(STEP_RESULTS_LIMIT, None),
        )
        results = [r for r in page.items if r.state is not ResultState.SUPERSEDED]
        ids = [r.id for r in results]
        checks = await self._checks.for_results(org_id, ids) if ids else {}
        approvals = await self._approvals.for_targets(org_id, TargetKind.RESULT, ids) if ids else {}
        return StepEvidence(
            results=tuple(EvidenceResult(r.id, r.kind.value, r.state.value) for r in results),
            checks=tuple(
                EvidenceCheck(c.id, c.kind, c.result_id, c.outcome is CheckOutcome.PASSED, c.independent)
                for found in checks.values()
                for c in found
            ),
            approvals=tuple(
                EvidenceApproval(
                    a.id, a.verdict.value, a.approver.member_id or a.approver.on_behalf_of, a.created_at, result_id
                )
                for result_id in ids
                for a in approvals.get(result_id, [])
            ),
        )

    async def approver_inputs(
        self, reader: Principal, step_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID
    ) -> ApproverInputs | None:
        """What the step uses that ``member_id`` wrote and what it approves that they produced (ADR 0032 decision 5,
        R37.9): from the step's live results, the same ones its marks come from, computed when read. None when
        ``reader`` cannot see the run's project now: its request stays readable to them, its results do not (R1.5)."""
        if project_id is not None and project_id not in await self._access.roles(reader):
            return None
        results, checks = await self.step_producers(reader.org_id, step_id, project_id)
        return await self._input_reader.of(reader.org_id, results, checks, project_id, member_id)

    async def step_marks(self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None) -> list[Mark]:
        """``Step.marks`` (OQ-81): the marks of the results the step produced and of what they were derived from, as
        an approver reads them before approving, each once."""
        results, _ = await self.step_producers(org_id, step_id, project_id)
        visible = frozenset({project_id}) if project_id is not None else frozenset[uuid.UUID]()
        found = await self._marks.marks(org_id, results, visible)
        return merged(*found.values())

    async def steps_marks(
        self, org_id: uuid.UUID, steps: Mapping[uuid.UUID, uuid.UUID | None]
    ) -> dict[uuid.UUID, list[Mark]]:
        """``Step.marks`` of many run steps, each as ``step_marks`` answers it, read at once: one read of the steps'
        live results and one of their marks per run project the steps are in (an inbox page names a few)."""
        found: dict[uuid.UUID, list[Mark]] = {step: [] for step in steps}
        by_project: dict[uuid.UUID | None, set[uuid.UUID]] = {}
        for step, project in steps.items():
            by_project.setdefault(project, set()).add(step)
        for project, wanted in by_project.items():
            visible = frozenset({project}) if project is not None else frozenset[uuid.UUID]()
            query = ResultQuery(visible_projects=visible, projectless=project is None, step_ids=frozenset(wanted))
            results: list[Result] = []
            cursor: str | None = None
            for _ in range(ITEM_RESULT_PAGES):
                page = await self._results.list(org_id, query, PageRequest.of(STEP_RESULTS_LIMIT, cursor))
                results.extend(r for r in page.items if r.state is not ResultState.SUPERSEDED and r.step_id in wanted)
                cursor = page.next_cursor
                if cursor is None:
                    break
            marks = await self._marks.marks(org_id, results, visible)
            by_step: dict[uuid.UUID, list[list[Mark]]] = {}
            for result in results:
                by_step.setdefault(cast("uuid.UUID", result.step_id), []).append(marks.get(result.id, []))
            for step, lists in by_step.items():
                found[step] = merged(*lists)
        return found

    async def item_marks(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID], visible: frozenset[uuid.UUID]
    ) -> dict[uuid.UUID, list[Mark]]:
        """``BoardCard.marks``: for each item, the marks of its live results and of what they were derived from, each
        once, read for a whole board page at once (an item's results in the projects the reader may see)."""
        wanted = frozenset(item_ids)
        found: dict[uuid.UUID, list[Mark]] = {item: [] for item in wanted}
        if not wanted or not visible:
            return found
        query = ResultQuery(visible_projects=visible, projectless=False, item_ids=wanted)
        results: list[Result] = []
        cursor: str | None = None
        for _ in range(ITEM_RESULT_PAGES):
            page = await self._results.list(org_id, query, PageRequest.of(ITEM_RESULT_PAGE, cursor))
            results.extend(r for r in page.items if r.state is not ResultState.SUPERSEDED and r.item_id in wanted)
            cursor = page.next_cursor
            if cursor is None:
                break
        marks = await self._marks.marks(org_id, results, visible)
        by_item: dict[uuid.UUID, list[list[Mark]]] = {}
        for result in results:
            by_item.setdefault(cast("uuid.UUID", result.item_id), []).append(marks.get(result.id, []))
        for item, lists in by_item.items():
            found[item] = merged(*lists)
        return found

    @staticmethod
    def _require_not_producer(approver: Attribution, results: Sequence[Result], checks: Sequence[Check]) -> None:
        members = {r.member_id for r in results} | {c.ran_by_member_id for c in checks}
        sessions = {r.session_id for r in results} | {c.ran_by_session_id for c in checks}
        if approver.member_id in members - {None} or approver.session_id in sessions - {None}:
            raise Conflict(
                ProblemType.SELF_APPROVAL,
                "You produced some of the results or checks this step approves; another member approves it.",
            )

    async def _step_evidence(
        self,
        principal: Principal,
        evidence: Sequence[uuid.UUID],
        kind: EvidenceKind,
        requires_checks: bool | None,
        results: Sequence[Result],
        checks: Sequence[Check],
        required_checks: Sequence[str] = (),
    ) -> None:
        """D124: checks of the step's results, of which those of a kind that asks for it independent (D10), and one
        of a kind the step requires, when it requires any (R37.10); or, for a step that requires no check, the step's
        own results."""
        if kind is EvidenceKind.RESULT:
            if requires_checks is not False:
                raise _bad("/evidence", "this step requires checks: name the checks it relies on")
            own = {r.id for r in results}
            for index, result_id in enumerate(evidence):
                if result_id not in own:
                    raise _bad(f"/evidence/{index}", "not a result of this step")
            return
        by_id = {c.id: c for c in checks}
        kinds: dict[str, bool] = {}
        for index, check_id in enumerate(evidence):
            check = by_id.get(check_id)
            if check is None:
                raise _bad(f"/evidence/{index}", "not a check of this step's results")
            if check.kind not in kinds:
                version = await self._registry.check_kind(
                    principal.org_id, kind=check.kind, kind_ref=check.kind_ref, evidence=None
                )
                kinds[check.kind] = version.independent
            if kinds[check.kind] and not check.independent:
                raise _bad(f"/evidence/{index}", "a check its producer ran does not count toward an approval (D10)")
        if required_checks and not {by_id[check_id].kind for check_id in evidence} & set(required_checks):
            raise _required_checks(required_checks)

    async def approve_step(
        self,
        principal: Principal,
        *,
        step_id: uuid.UUID,
        project_id: uuid.UUID | None,
        kind_of_work: str | None,
        producer: Producer,
        verdict: Verdict,
        evidence: Sequence[uuid.UUID],
        reason: str | None,
        covers_version: int | None,
        session_id: uuid.UUID | None,
        evidence_kind: EvidenceKind = EvidenceKind.CHECK,
        requires_checks: bool | None = None,
        as_person: bool = False,
        required_checks: Sequence[str] = (),
    ) -> ApprovalView:
        """A run step's approval or rejection (``approveStep``, an answered step approval request): R33.6 and R33.8
        with the project's policy and the step's kind of work, never by a producer of the step's results or checks
        nor their sessions (409 ``self-approval``, D127), against the evidence D124 allows, then the approval and its
        ``approval.recorded`` entry with the approver's whole attribution. ``as_person``: a person's answer from their
        own chat or Cowork session through the host-confirmed tool counts as theirs (ADR 0043 decision 5).
        ``required_checks``: the kinds of check the step's definition requires; an approval names one of them."""
        require_scope(principal, Scope.LEDGER)
        approver = await self.acting(principal, session_id)
        flagged = self_approved(
            approver,
            producer,
            await self._policy_rules(principal, project_id, kind_of_work),
            as_person=as_person or acts_as_person(principal, approver),
        )
        results, checks = await self.step_producers(principal.org_id, step_id, project_id)
        self._require_not_producer(approver, results, checks)
        if evidence:
            await self._step_evidence(
                principal, evidence, evidence_kind, requires_checks, results, checks, required_checks
            )
        elif verdict is Verdict.APPROVED and required_checks:
            raise _required_checks(required_checks)
        wrote = (
            await self._approver_wrote(principal.org_id, results, project_id, approver)
            if verdict is Verdict.APPROVED
            else None
        )
        approval, drafts = Approval.record(
            id=uuid7(),
            org_id=principal.org_id,
            target_kind=TargetKind.STEP,
            target_id=step_id,
            verdict=verdict,
            approver=approver,
            now=await self._clock.now(),
            self_approved_single_member=flagged,
            covers_version=covers_version,
            evidence=list(evidence),
            reason=await self._text(principal, "reason", reason, REASON_LIMIT),
            evidence_kind=evidence_kind,
            approver_wrote=wrote,
        )
        await self._approvals.add(approval)
        entries = await self._record(principal.org_id, project_id, drafts, approver)
        step = NodeRef.of(NodeType.STEP, step_id)
        await self._edges(
            principal.org_id,
            project_id,
            entry_of(entries, "approval.recorded", approval.id),
            [(NodeRef.of(NodeType.APPROVAL, approval.id), Relation.APPROVES, step)],
        )
        return ApprovalView(approval, encode("stp", step_id), await self.approval_labels(principal.org_id, [approval]))

    async def commits_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int) -> list[str]:
        return list(await self._results.commit_shas_of_session(org_id, session_id, limit))

    # -- merges and team views -----------------------------------------------------------------------------------

    async def record_merge(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        branch: str,
        merge_commit: str,
        pull_request: str | None,
        item_ids: Sequence[uuid.UUID],
    ) -> list[uuid.UUID]:
        """A reported merge (R24.7): the merge commit in the project's first git repository, and the pull request
        when one is named, each part of every item the merge closes."""
        producer = principal.attribution()
        now = await self._clock.now()
        links = ResultLinks(project_id=project_id)
        recorded: list[uuid.UUID] = []
        candidates: list[tuple[ResultKind, ResultDetails]] = []
        sources = await self._portfolio.git_sources(principal.org_id, project_id)
        if sources:
            candidates.append(
                (ResultKind.COMMIT, ResultDetails(repository=sources[0], sha=merge_commit, branch=branch))
            )
        if pull_request is not None:
            number = pull_request_number(pull_request)
            if number is None:
                raise _bad("/pull_request", "a pull or merge request URL that ends with its number")
            details = ResultDetails(url=pull_request, number=number, pr_state="merged")
            candidates.append((ResultKind.PULL_REQUEST, details))
        for kind, details in candidates:
            definition = await self.definition(principal.org_id, kind.value, None, details)
            result, events = Result.record(
                id=uuid7(),
                org_id=principal.org_id,
                kind=kind,
                definition=definition,
                details=details,
                producer=producer,
                links=links,
                now=now,
            )
            stored = await self.record(principal, result, events, producer, items=item_ids)
            recorded.append(stored.id)
        return recorded

    async def results_since(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None,
        *,
        member_ids: Collection[uuid.UUID] | None = None,
        moment: AsOf | None = None,
    ) -> list[Contribution]:
        """Results recorded since a time in projects the caller may see, newest first (R31); with ``member_ids``, only
        those members' (a team's); as of ``moment``, those recorded by then. A commit only a push brought
        (``Result.brought_by_push``) is nobody's work: no member, and never one of ``member_id``'s results or a team's.
        The query leaves out what is not asked for before the ``TEAM_VIEW_LIMIT`` cap, so a push of thousands of
        commits, or other people's work, cannot crowd the member's or the team's own work out."""
        roles = await self._access.roles(principal)
        query = ResultQuery(
            visible_projects=frozenset(p for p in project_ids if p in roles),
            projectless=False,
            member_id=member_id,
            member_ids=frozenset(member_ids) if member_ids is not None else None,
            since=since,
            brought_by_push=False if member_id is not None or member_ids is not None else None,
        )
        found: list[Result] = []
        cursor: str | None = None
        while len(found) < TEAM_VIEW_LIMIT:
            page = await self._results.list(principal.org_id, query, PageRequest.of(500, cursor), moment=moment)
            found.extend(page.items)
            if page.next_cursor is None:
                break
            cursor = page.next_cursor
        kept = found[:TEAM_VIEW_LIMIT]
        finding_ids = [r.id for r in kept if r.kind is ResultKind.FINDING]
        findings = await self._findings.get().many(principal.org_id, finding_ids, moment=moment) if finding_ids else {}
        return [
            Contribution(
                r.id,
                None if r.brought_by_push else r.member_id,
                r.project_id,
                r.kind.value,
                result_title(r.kind, r.details, findings[r.id].topic if r.id in findings else None),
            )
            for r in kept
        ]

    async def commit_coverage(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        *,
        moment: AsOf | None = None,
    ) -> tuple[int, int]:
        """The journal coverage metric (R13.7, R34.5): the live commits recorded since a time in the projects the
        caller may see, and those a session made; as of ``moment``, those recorded by then."""
        roles = await self._access.roles(principal)
        visible = [project_id for project_id in project_ids if project_id in roles]
        return await self._results.commit_coverage(principal.org_id, visible, since, moment=moment)

    async def latest_commits(
        self, org_id: uuid.UUID, project_id: uuid.UUID, limit: int, *, moment: AsOf | None = None
    ) -> list[str]:
        """The SHAs of the project's latest commit results, newest first (the note's generated part, R21.4); as of
        ``moment``, of those recorded by then."""
        page = await self._results.list(
            org_id,
            ResultQuery(
                visible_projects=frozenset({project_id}),
                projectless=False,
                project_id=project_id,
                kind=ResultKind.COMMIT,
            ),
            PageRequest.of(limit, None),
            moment=moment,
        )
        return [r.details.sha for r in page.items if r.details.sha is not None]
