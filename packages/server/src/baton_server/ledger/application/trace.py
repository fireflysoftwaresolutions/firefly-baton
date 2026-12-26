"""The trace graph (R34, ADR 0012): walking it from a node, and the links a person adds by hand.

Nodes are described for the reader: the ledger's own records from its repositories, items, plans and requirements
from the work context, initiatives and projects from the portfolio, and the rest (sessions, activities, steps,
runs, agents, devices, members, decisions, handoffs, claims) from the execution side. Another member's session that
ended more than 24 hours ago is shown restricted: a generic label and no state or attribution, while the walk still
passes through it (D51).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection

from pyfly.container import service

from baton_server.journal.application.api import Journal
from baton_server.ledger.application.access import LedgerAccess, require_scope
from baton_server.ledger.application.commands import CreateTraceLink, WalkTrace
from baton_server.ledger.application.ports import (
    ApprovalRepository,
    CheckRepository,
    ExecutionNodes,
    ImportedChecks,
    NodeFacts,
    ResultRepository,
    TraceEdge,
    TraceGraph,
    WalkQuery,
)
from baton_server.ledger.application.results import chain_of, entry_of
from baton_server.ledger.application.views import EdgeView, NodeView, TraceView
from baton_server.ledger.domain.approvals import SELF_APPROVED_LABEL
from baton_server.ledger.domain.refs import (
    EXPLICIT_RELATIONS,
    RESULT_NODES,
    Direction,
    NodeRef,
    NodeType,
    Relation,
    WalkStart,
    check_edge,
)
from baton_server.ledger.domain.values import parse_enum
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft
from baton_server.shared.kernel.ids import decode, uuid7
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.work.application.api import ItemDirectory

MAX_HOPS = 5
START_MATCHES = 20
REASON_LIMIT = 500
RESTRICTED_AFTER = dt.timedelta(hours=24)
RESTRICTED_LABEL = "Session of another member"
_WORK_NODES = frozenset({NodeType.ITEM, NodeType.PLAN, NodeType.REQUIREMENT})
_PORTFOLIO_NODES = frozenset({NodeType.INITIATIVE, NodeType.PROJECT})
_LEDGER_NODES = RESULT_NODES | {NodeType.CHECK, NodeType.APPROVAL}
_SEEN_NODES = _WORK_NODES | _PORTFOLIO_NODES
"""The records a walk shows only to a reader who may see them: a node of these that ``describe`` leaves out is left
out of the walk too, never shown by its id."""
_IMPORTED_NODES = frozenset({NodeType.ITEM, NodeType.PLAN})
"""The nodes an imported devkit audit record names by its target (imported.audit_record.target)."""


def restricted(facts: NodeFacts, reader_member_id: uuid.UUID | None, now: dt.datetime) -> bool:
    """D51: another member's session that ended more than 24 hours ago."""
    return (
        facts.member_id is not None
        and facts.member_id != reader_member_id
        and facts.ended_at is not None
        and now - facts.ended_at > RESTRICTED_AFTER
    )


def _seen(
    project_id: uuid.UUID | None,
    initiative_id: uuid.UUID | None,
    visible: frozenset[uuid.UUID],
    readable: frozenset[uuid.UUID],
) -> bool:
    """An item or a plan the reader may see: of a project it sees, or with no project, of an initiative it may read
    (R1.5); anything else is described as an unknown node is, not at all."""
    if project_id is not None:
        return project_id in visible
    return initiative_id is not None and initiative_id in readable


@service
class TraceService:
    def __init__(
        self,
        graph: TraceGraph,
        results: ResultRepository,
        checks: CheckRepository,
        approvals: ApprovalRepository,
        access: LedgerAccess,
        journal: Journal,
        clock: DatabaseClock,
        items: ItemDirectory,
        portfolio: PortfolioApi,
        nodes: ExecutionNodes,
        imported: ImportedChecks | None = None,
    ) -> None:
        self._graph = graph
        self._results = results
        self._checks = checks
        self._approvals = approvals
        self._access = access
        self._journal = journal
        self._clock = clock
        self._items = items
        self._portfolio = portfolio
        self._nodes = nodes
        self._imported = imported

    async def _ledger_facts(
        self, principal: Principal, refs: Collection[NodeRef], visible: frozenset[uuid.UUID]
    ) -> dict[NodeRef, NodeFacts]:
        org_id = principal.org_id
        out: dict[NodeRef, NodeFacts] = {}
        for ref, result in (await self._results.by_nodes(org_id, [r for r in refs if r.is_result])).items():
            if result.project_id is None or result.project_id in visible:
                label = result.details.sha or result.details.tag or result.details.path or result.natural_key
                out[ref] = NodeFacts(
                    label,
                    result.state.value,
                    result.id,
                    result.project_id,
                    attribution=result.producer,
                    at=result.recorded_at,
                    member_id=result.member_id,
                    unattributed=result.unattributed,
                )
        typed = {r: decode(r.id, r.id.split("_", 1)[0]) for r in refs if r.type in (NodeType.CHECK, NodeType.APPROVAL)}
        checks = await self._checks.many(org_id, [v for r, v in typed.items() if r.type is NodeType.CHECK])
        approvals = await self._approvals.many(org_id, [v for r, v in typed.items() if r.type is NodeType.APPROVAL])
        parents = await self._results.many(
            org_id, {c.result_id for c in checks.values()} | {a.target_id for a in approvals.values()}
        )
        for ref, record_id in typed.items():
            if ref.type is NodeType.CHECK and record_id in checks:
                check = checks[record_id]
                parent = parents.get(check.result_id)
                if parent is not None and (parent.project_id is None or parent.project_id in visible):
                    out[ref] = NodeFacts(
                        check.command,
                        check.outcome.value,
                        check.id,
                        parent.project_id,
                        attribution=check.ran_by,
                        at=check.ran_at,
                    )
            elif ref.type is NodeType.APPROVAL and record_id in approvals:
                approval = approvals[record_id]
                parent = parents.get(approval.target_id)
                project = parent.project_id if parent is not None else None
                if project is None or project in visible:
                    label = SELF_APPROVED_LABEL if approval.self_approved_single_member else approval.verdict.value
                    out[ref] = NodeFacts(
                        label,
                        approval.verdict.value,
                        approval.id,
                        project,
                        attribution=approval.approver,
                        at=approval.created_at,
                    )
        return out

    async def _work_facts(
        self, principal: Principal, refs: Collection[NodeRef], visible: frozenset[uuid.UUID]
    ) -> dict[NodeRef, NodeFacts]:
        org_id = principal.org_id
        out: dict[NodeRef, NodeFacts] = {}
        items = await self._items.items_by_human_id(org_id, {r.id for r in refs if r.type is NodeType.ITEM})
        plan_ids = {r.id.split("#", 1)[0] for r in refs if r.type in (NodeType.PLAN, NodeType.REQUIREMENT)}
        plans = await self._items.plans_by_human_id(org_id, plan_ids)
        found = [*items.values(), *plans.values()]
        readable = (
            frozenset(await self._portfolio.initiatives(principal))
            if any(summary.project_id is None for summary in found)
            else frozenset[uuid.UUID]()
        )
        for ref in refs:
            if ref.type is NodeType.ITEM and ref.id in items:
                item = items[ref.id]
                if _seen(item.project_id, item.initiative_id, visible, readable):
                    out[ref] = NodeFacts(item.title, item.state.value, item.id, item.project_id)
        for ref in refs:
            if ref.type not in (NodeType.PLAN, NodeType.REQUIREMENT):
                continue
            human_id, _, anchor = ref.id.partition("#")
            plan = plans.get(human_id)
            if plan is None or not _seen(plan.project_id, plan.initiative_id, visible, readable):
                continue
            if ref.type is NodeType.REQUIREMENT and anchor not in plan.anchors:
                continue  # an id the plan's body never carried is no requirement of it (R26.5)
            label = f"{anchor} of {plan.title}" if anchor else plan.title
            out[ref] = NodeFacts(label, plan.state, plan.id, plan.project_id)
        return out

    async def _portfolio_facts(
        self, principal: Principal, refs: Collection[NodeRef], visible: frozenset[uuid.UUID]
    ) -> dict[NodeRef, NodeFacts]:
        org_id = principal.org_id
        out: dict[NodeRef, NodeFacts] = {}
        ids = {r: decode(r.id, r.id.split("_", 1)[0]) for r in refs}
        projects = await self._portfolio.projects(org_id, [v for r, v in ids.items() if r.type is NodeType.PROJECT])
        readable = await self._portfolio.initiatives(principal)
        summaries = await self._portfolio.initiative_summaries(
            org_id, [v for r, v in ids.items() if r.type is NodeType.INITIATIVE and v in readable]
        )
        for ref, record_id in ids.items():
            if ref.type is NodeType.PROJECT and record_id in projects and record_id in visible:
                project = projects[record_id]
                out[ref] = NodeFacts(project.key, project.status.value, project.id, project.id)
            elif ref.type is NodeType.INITIATIVE and record_id in summaries:
                initiative = summaries[record_id]
                out[ref] = NodeFacts(initiative.name, initiative.status, initiative.id)
        return out

    async def describe(self, principal: Principal, refs: Collection[NodeRef]) -> dict[NodeRef, NodeView]:
        """The nodes the reader may see, described; unknown or invisible nodes are absent."""
        visible = frozenset(await self._access.roles(principal))
        wanted = set(refs)
        facts: dict[NodeRef, NodeFacts] = {}
        facts.update(await self._ledger_facts(principal, [r for r in wanted if r.type in _LEDGER_NODES], visible))
        facts.update(await self._work_facts(principal, [r for r in wanted if r.type in _WORK_NODES], visible))
        facts.update(await self._portfolio_facts(principal, [r for r in wanted if r.type in _PORTFOLIO_NODES], visible))
        others = [r for r in wanted if r.type not in _LEDGER_NODES | _WORK_NODES | _PORTFOLIO_NODES]
        if others:
            facts.update(await self._nodes.describe(principal, others))
        now = await self._clock.now()
        checks = await self._imported_checks(principal, facts)
        views: dict[NodeRef, NodeView] = {}
        for ref, fact in facts.items():
            if ref.type is NodeType.SESSION and restricted(fact, principal.member_id, now):
                views[ref] = NodeView(ref, RESTRICTED_LABEL, restricted=True)
            else:
                views[ref] = NodeView(
                    ref, fact.label, fact.state, fact, unattributed=fact.unattributed, imported_checks=checks.get(ref)
                )
        return views

    async def _imported_checks(
        self, principal: Principal, refs: Collection[NodeRef]
    ) -> dict[NodeRef, tuple[bool, bool]]:
        """For the visible item and plan nodes that imported devkit audit records name, whether baton verified all
        of them (D364); nothing while no reader of the imported records is bound."""
        targets = {ref: ref.id for ref in refs if ref.type in _IMPORTED_NODES}
        if self._imported is None or not targets:
            return {}
        found = await self._imported.imported_checks(principal.org_id, set(targets.values()))
        return {ref: found[target] for ref, target in targets.items() if target in found}

    async def _names(self, org_id: uuid.UUID, node: NodeRef) -> tuple[NodeRef, ...]:
        """The node, and when it names a result by its id (``result:res_…``, the id the API shows) the node that
        result is in the graph (``commit:<sha>``, ``finding:res_…``), under which the ledger writes its edges."""
        if not node.is_result or node.type in (NodeType.COMMIT, NodeType.FILE):
            return (node,)
        found = (await self._results.by_nodes(org_id, [node])).get(node)
        if found is None or found.node == node:
            return (node,)
        return (node, found.node)

    async def _starts(self, principal: Principal, start: WalkStart) -> tuple[NodeRef, ...]:
        org_id = principal.org_id
        if start.node is not None:
            return await self._names(org_id, start.node)
        if start.commit_prefix is not None:
            found = await self._results.by_commit(org_id, start.commit_prefix, START_MATCHES)
        else:
            found = await self._results.by_file(org_id, path=start.path, content_hash=None, limit=START_MATCHES)
        visible = frozenset(await self._access.roles(principal))
        nodes = tuple(dict.fromkeys(r.node for r in found if r.project_id is None or r.project_id in visible))
        if not nodes:
            raise NotFound("node")
        return nodes

    async def _cited_sources(
        self, org_id: uuid.UUID, starts: Collection[NodeRef], visible: frozenset[uuid.UUID], query: WalkTrace
    ) -> dict[NodeRef, NodeView]:
        """A source outside baton (a ``uri`` node) has no record to describe: a walk starts there when an edge the
        reader may see leads to it, a citation of a finding the reader may see quoted from it (R44.6). It is shown
        by its id, as a walk that reaches it shows it. The project filter alone is enough because the endpoint table
        (``refs._ENDPOINTS``) lets only a citation or a finding lead to a ``uri`` node: a new relation into one from
        a record the reader may not see (an item, a plan, an initiative) needs ``describe`` of that other end here."""
        found: dict[NodeRef, NodeView] = {}
        for ref in starts:
            if ref.type is not NodeType.URI:
                continue
            into = WalkQuery((ref,), Direction.DOWN, 1, visible_projects=visible)
            if (await self._graph.walk(org_id, into, PageRequest.of(1, None), moment=query.moment)).items:
                found[ref] = NodeView(ref, ref.id)
        return found

    async def walk(self, query: WalkTrace) -> TraceView:
        principal = query.principal
        require_scope(principal, Scope.READ)
        if not 1 <= query.hops <= MAX_HOPS:
            raise ValidationFailed("hops is 1 to 5.", errors=[("/hops", "out of range")])
        direction = parse_enum(Direction, query.direction, "/direction")
        relations = frozenset(parse_enum(Relation, value, "/relation") for value in query.relations)
        starts = await self._starts(principal, WalkStart.parse(query.node))
        visible = frozenset(await self._access.roles(principal))
        start_views = await self.describe(principal, starts)
        start_views.update(await self._cited_sources(principal.org_id, starts, visible, query))
        if starts[0] not in start_views:
            raise NotFound("node")

        async def unseen(reached: frozenset[NodeRef]) -> frozenset[NodeRef]:
            """The records of ``reached`` the reader may not see: the walk goes no further through them."""
            records = [ref for ref in reached if ref.type in _SEEN_NODES]
            seen = await self.describe(principal, records) if records else {}
            return frozenset(ref for ref in records if ref not in seen)

        page = await self._graph.walk(
            principal.org_id,
            WalkQuery(starts, direction, query.hops, relations, visible, stop=unseen),
            query.page,
            moment=query.moment,
        )
        reached = {ref for step in page.items for ref in (step.edge.from_ref, step.edge.to_ref)} - set(starts)
        described = await self.describe(principal, reached)
        # A record of work or of the portfolio the reader may not see (a plan of an initiative it may not read,
        # reached through an edge with no project) is left out with the edges that reach it: its id is never shown.
        hidden = {ref for ref in reached if ref.type in _SEEN_NODES and ref not in described}
        nodes = [described.get(ref, NodeView(ref, ref.id)) for ref in sorted(reached - hidden, key=str)]
        nodes.extend(start_views[ref] for ref in starts[1:] if ref in start_views)
        edges = [
            EdgeView(step.edge, step.depth)
            for step in page.items
            if step.edge.from_ref not in hidden and step.edge.to_ref not in hidden
        ]
        return TraceView(start_views[starts[0]], nodes, edges, page.next_cursor)

    async def link(self, command: CreateTraceLink) -> EdgeView:
        principal = command.principal
        require_scope(principal, Scope.LEDGER)
        from_ref = NodeRef.parse(command.from_ref, pointer="/from")
        to_ref = NodeRef.parse(command.to_ref, pointer="/to")
        relation = parse_enum(Relation, command.relation, "/relation")
        if relation not in EXPLICIT_RELATIONS:
            raise ValidationFailed(
                f"{relation.value} is written by the fact that makes it, not by hand.",
                errors=[("/relation", "not a link a person adds")],
            )
        check_edge(from_ref, relation, to_ref)
        if command.reason is not None and len(command.reason) > REASON_LIMIT:
            raise ValidationFailed("A reason is at most 500 characters.", errors=[("/reason", "too long")])
        # The facts (project, subject) are those of the nodes the caller named: a commit's node can stand for
        # results of other projects, a result's id for that result alone.
        found = await self.describe(principal, [from_ref, to_ref])
        source = found[from_ref].facts if from_ref in found else None
        target = found[to_ref].facts if to_ref in found else None
        if source is None or target is None:
            raise NotFound("node")
        # D405: a result named by its id is stored under its graph node, where the ledger writes its own edges, so
        # every walk reaches the link from either name; the answer names the nodes as stored.
        from_ref = (await self._names(principal.org_id, from_ref))[-1]
        to_ref = (await self._names(principal.org_id, to_ref))[-1]
        project_id = source.project_id or target.project_id
        await self._access.require_contributor(principal, project_id, "node")
        subject = source.record_id
        if subject is None:
            raise NotFound("node")
        reason = None
        if command.reason:
            reason = await self._journal.store_text(
                principal.org_id, "reason", command.reason, author_member_id=principal.member_id, limit=REASON_LIMIT
            )
        draft = EntryDraft(
            "trace.linked",
            from_ref.type.value,
            subject,
            {"relation": relation.value, "to_type": to_ref.type.value, "to_id": to_ref.id},
            (reason,) if reason is not None else (),
        )
        attribution = principal.attribution()
        entries = await self._journal.record(
            principal.org_id, chain_of(principal.org_id, project_id), [draft], attribution, project_id=project_id
        )
        edge = TraceEdge(
            uuid7(),
            principal.org_id,
            from_ref,
            relation,
            to_ref,
            entry_of(entries, "trace.linked", subject),
            await self._clock.now(),
            project_id,
        )
        await self._graph.add([edge])
        return EdgeView(edge, 1)
