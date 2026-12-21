"""Results, checks and approvals (R33): the use cases behind recordResult, recordCheck, approveResult,
rejectResult, getResult and listResults, and what other contexts record through the ledger's API.

Every method runs in the handler's ``@transactional`` unit: it checks the caller, changes the records, appends one
journal entry per entry draft on the project's chain (the organization's for a result without a project) and
writes the trace edges of the fact with that entry's id (ADR 0012).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Sequence

from pyfly.container import service

from baton_protocol.ids import encode
from baton_server.journal.application.api import Entry, Journal
from baton_server.ledger.application.access import LedgerAccess, require_scope
from baton_server.ledger.application.commands import (
    ApproveResult,
    GetResult,
    ListResults,
    RecordCheck,
    RecordResult,
    RejectResult,
)
from baton_server.ledger.application.ports import (
    ApprovalRepository,
    CheckRepository,
    Directory,
    Execution,
    ResultQuery,
    ResultRepository,
    TraceEdge,
    TraceGraph,
)
from baton_server.ledger.application.views import ApprovalView, CheckView, Contribution, ResultView
from baton_server.ledger.domain.approvals import Approval, ApprovalRules, Producer, TargetKind, Verdict, self_approved
from baton_server.ledger.domain.checks import Check
from baton_server.ledger.domain.refs import NodeRef, NodeType, Relation, check_edge
from baton_server.ledger.domain.results import (
    Result,
    ResultDetails,
    ResultKind,
    ResultLinks,
    ResultState,
    SupersedeReason,
)
from baton_server.ledger.domain.values import REASON_LIMIT, parse_enum
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.work.application.api import ItemDirectory

SUMMARY_LIMIT = 2_000
TEAM_VIEW_LIMIT = 5_000


def chain_of(org_id: uuid.UUID, project_id: uuid.UUID | None) -> ChainRef:
    return ChainRef.project(project_id) if project_id is not None else ChainRef.organization(org_id)


def entry_of(entries: Sequence[Entry], entry_type: str, subject_id: uuid.UUID) -> uuid.UUID:
    """The id of the entry a fact's trace edges ride on (events.md: "implicit edges ride on the fact's entry")."""
    return next(e.id for e in entries if e.type == entry_type and e.subject_id == str(subject_id))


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

    async def _result(self, principal: Principal, result_id: uuid.UUID) -> Result:
        result = await self._results.get(principal.org_id, result_id)
        if result is None:
            raise NotFound("result")
        await self._access.require_visible(principal, result.project_id, "result")
        return result

    async def views(self, principal: Principal, results: Sequence[Result]) -> list[ResultView]:
        """Results with their checks, approvals and item ids, in one query per kind of record."""
        if not results:
            return []
        org_id = principal.org_id
        ids = [result.id for result in results]
        checks = await self._checks.for_results(org_id, ids)
        approvals = await self._approvals.for_targets(org_id, TargetKind.RESULT, ids)
        items = await self._items.item_summaries(org_id, {r.item_id for r in results if r.item_id is not None})
        return [
            ResultView(
                result,
                checks.get(result.id, []),
                [ApprovalView(a, encode("res", result.id)) for a in approvals.get(result.id, [])],
                items[result.item_id].human_id if result.item_id is not None and result.item_id in items else None,
            )
            for result in results
        ]

    # -- results -------------------------------------------------------------------------------------------------

    async def _links(self, principal: Principal, command: RecordResult) -> tuple[ResultLinks, str | None]:
        project_id = command.project_id
        item_id: uuid.UUID | None = None
        if command.item is not None:
            found = (await self._items.items_by_human_id(principal.org_id, [command.item])).get(command.item)
            if found is None:
                raise NotFound("item")
            item_id = found.id
            project_id = self._same_project(project_id, found.project_id, "/item")
        if command.activity_id is not None or command.step_id is not None:
            site = await self._execution.site(principal, activity_id=command.activity_id, step_id=command.step_id)
            if site is None:
                raise NotFound("activity" if command.step_id is None else "step")
            project_id = self._same_project(project_id, site.project_id, "/activity")
            item_id = item_id or site.item_id
        links = ResultLinks(project_id, command.activity_id, command.step_id, item_id)
        return links, command.item

    @staticmethod
    def _same_project(chosen: uuid.UUID | None, found: uuid.UUID | None, pointer: str) -> uuid.UUID | None:
        if chosen is not None and found is not None and chosen != found:
            raise ValidationFailed("The result names work of another project.", errors=[(pointer, "another project")])
        return chosen or found

    async def record_result(self, command: RecordResult) -> ResultView:
        principal = command.principal
        require_scope(principal, Scope.LEDGER)
        producer = await self.acting(principal, command.session_id)
        links, item_human_id = await self._links(principal, command)
        await self._access.require_contributor(principal, links.project_id, "project")
        result, events = Result.record(
            id=uuid7(),
            org_id=principal.org_id,
            kind=command.kind,
            details=command.details,
            producer=producer,
            links=links,
            now=await self._clock.now(),
            claim=command.claim,
        )
        recorded = await self.record(principal, result, events, producer, supersedes=command.supersedes)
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
    ) -> Result:
        """Store a new result, or answer the live one with its natural key (a hook and an agent reporting one commit
        record it once). ``items`` are further work items it is part of (a merge closes several)."""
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
        if not await self._results.add_unless_live(result):
            winner = await self._results.get_live(org_id, result.natural_key)
            if winner is None:
                raise NotFound("result")
            return winner
        entries = await self._record(org_id, result.project_id, drafts, producer)
        entry_id = entry_of(entries, "result.recorded", result.id)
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
        return result

    async def get(self, query: GetResult) -> ResultView:
        require_scope(query.principal, Scope.READ)
        result = await self._result(query.principal, query.result_id)
        return (await self.views(query.principal, [result]))[0]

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
        )
        return Page(await self.views(principal, list(page.items)), page.next_cursor)

    # -- checks --------------------------------------------------------------------------------------------------

    async def record_check(self, command: RecordCheck) -> CheckView:
        principal = command.principal
        require_scope(principal, Scope.LEDGER)
        result = await self._result(principal, command.result_id)
        ran_by = await self.acting(principal, command.session_id)
        summary = await self._text(principal, "summary", command.summary, SUMMARY_LIMIT)
        check, drafts = Check.record(
            id=uuid7(),
            org_id=principal.org_id,
            result_id=result.id,
            command=command.command,
            outcome=command.outcome,
            output_sha256=command.output_sha256,
            summary=summary,
            ran_by=ran_by,
            now=await self._clock.now(),
        )
        stored = result.version
        changed = result.apply_check(check.id, check.outcome)
        await self._checks.add(check)
        if changed:
            await self._results.save(result, based_on=stored)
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
            approver, Producer(result.member_id, result.session_id), await self._rules(principal, result)
        )
        result.require_version(command.covers_version)
        reason = await self._text(principal, "reason", command.reason, REASON_LIMIT)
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
        return ApprovalView(approval, encode("res", result.id))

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
    ) -> ApprovalView:
        """Execution's ``approveStep``: R33.6 and R33.8 with the project's policy and the step's kind of work, then the
        approval and its ``approval.recorded`` entry, with the approver's whole attribution."""
        require_scope(principal, Scope.LEDGER)
        approver = await self.acting(principal, session_id)
        flagged = self_approved(approver, producer, await self._policy_rules(principal, project_id, kind_of_work))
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
        return ApprovalView(approval, encode("stp", step_id))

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
            candidates.append((ResultKind.PULL_REQUEST, ResultDetails(url=pull_request, pr_state="merged")))
        for kind, details in candidates:
            result, events = Result.record(
                id=uuid7(), org_id=principal.org_id, kind=kind, details=details, producer=producer, links=links, now=now
            )
            stored = await self.record(principal, result, events, producer, items=item_ids)
            recorded.append(stored.id)
        return recorded

    async def results_since(
        self, principal: Principal, since: dt.datetime, project_ids: Collection[uuid.UUID], member_id: uuid.UUID | None
    ) -> list[Contribution]:
        """Results recorded since a time in projects the caller may see, oldest page first (R31)."""
        roles = await self._access.roles(principal)
        query = ResultQuery(
            visible_projects=frozenset(p for p in project_ids if p in roles),
            projectless=False,
            member_id=member_id,
            since=since,
        )
        found: list[Contribution] = []
        cursor: str | None = None
        while len(found) < TEAM_VIEW_LIMIT:
            page = await self._results.list(principal.org_id, query, PageRequest.of(500, cursor))
            found.extend(Contribution(r.id, r.member_id, r.project_id) for r in page.items)
            if page.next_cursor is None:
                break
            cursor = page.next_cursor
        return found[:TEAM_VIEW_LIMIT]

    async def latest_commits(self, org_id: uuid.UUID, project_id: uuid.UUID, limit: int) -> list[str]:
        """The SHAs of the project's latest commit results, newest first (the note's generated part, R21.4)."""
        page = await self._results.list(
            org_id,
            ResultQuery(
                visible_projects=frozenset({project_id}),
                projectless=False,
                project_id=project_id,
                kind=ResultKind.COMMIT,
            ),
            PageRequest.of(limit, None),
        )
        return [r.details.sha for r in page.items if r.details.sha is not None]
