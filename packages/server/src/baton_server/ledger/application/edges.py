"""The trace edges of other contexts' facts (ADR 0012, "Edges"; the context map: "ledger (trace), published events").

Execution, handoffs and runs journal their facts; the ledger reads those entries instead of reaching into the
contexts: ``FactEdges`` is an ``EntryObserver`` that sees each sealed batch inside the appending transaction and
writes the edges of its facts there, on the fact's own entry, so an edge commits or rolls back with its fact.

- ``session.started``: the session ``wasAssociatedWith`` its agent and ``baton:ranOn`` its device; the agent, and a
  service account, ``actedOnBehalfOf`` the member.
- ``activity.started``, ``activity.ended``: the activity ``used`` its item and ``wasAssociatedWith`` its agent, with
  the item as the association's plan.
- ``handoff.proposed``: the handoff ``baton:carries`` each claim, item and run.
- ``handoff.accepted``: the session that got the claims, or else the accepting caller's, ``wasInformedBy`` it.
- ``run.started``: the run is ``baton:partOf`` its item and its plan (R26.9).
- ``decision.opened``: the decision ``baton:decides`` its run and that run's plan, or else its project, so a walk up
  from a commit reaches a decision taken in the run of its item or on its plan (D1014).

One edge per fact: ``trace_edges_uq`` keeps the first of an edge, so an entry seen twice, or an activity's end after
its start, writes nothing more; the end writes the edges of an activity whose start came before the ledger wrote
them.

An edge is filed under the project of the work it points to, never under its entry's alone (D463, D497): the entry
of an activity names the session's project, and a member's handoff across projects has none, while the item, claim
or run belongs to one. An activity's edges take its item's project; a handoff's carried edges take each claim's,
item's and run's own; a run's edges take its item's and its plan's, or the run's own for a plan of no project; a
decision's edges take its run's project and its plan's, or the decision's own when it names no run; a
session's ``wasInformedBy`` takes the handoff's project, or the session's own when the handoff has none. Who an
agent or a service account acts for is the same in every project, so that edge has no project; a session's edges to
its agent and device have their entry's, the session's own.

A node the ledger cannot name or place (an item it cannot find or name, a claim, run or session coordination or
execution does not know, an activity whose agent nobody knows) gets no edge, with a warning for an unnameable item;
the fact's other edges are written. The edges are written in the fact's transaction: a failed read or insert fails the
write and rolls the fact back with them, so a fact never commits without its edges.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pyfly.container import component
from pyfly.logging import get_logger

from baton_server.journal.application.api import Entry, EntryObserver
from baton_server.ledger.application.ports import ActivityAgents, CarriedProjects, RunPlanSource, TraceEdge, TraceGraph
from baton_server.ledger.domain.refs import NodeRef, NodeType, Relation, check_edge
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.ids import uuid7
from baton_server.work.application.api import ItemDirectory

type Link = tuple[NodeRef, Relation, NodeRef, uuid.UUID | None, str | None]
"""From, relation, to, project and plan of one edge."""

type Placed = Mapping[uuid.UUID, tuple[NodeRef, uuid.UUID | None]]
"""Each work record and session the batch names, by id: its node and its project."""

_log = get_logger(__name__)

ACTIVITY_FACTS = frozenset({"activity.started", "activity.ended"})
FACTS = ACTIVITY_FACTS | {"session.started", "handoff.proposed", "handoff.accepted", "run.started", "decision.opened"}


def _uuid(value: object) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _uuids(value: object) -> list[uuid.UUID]:
    if not isinstance(value, list | tuple):
        return []
    found = (_uuid(v) for v in value)
    return [v for v in found if v is not None]


def _node(node_type: NodeType, record_id: uuid.UUID | None) -> NodeRef | None:
    return NodeRef.of(node_type, record_id) if record_id is not None else None


@component
class FactEdges(EntryObserver):
    """One edge per fact of the sessions, activities, handoffs and decisions a batch journals."""

    def __init__(
        self,
        graph: TraceGraph,
        items: ItemDirectory,
        carried: CarriedProjects,
        agents: ActivityAgents | None = None,
        plans: RunPlanSource | None = None,
    ) -> None:
        self._graph = graph
        self._items = items
        self._carried = carried
        self._agents = agents
        self._plans = plans

    async def observe(self, entries: Sequence[Entry]) -> None:
        facts = [entry for entry in entries if entry.type in FACTS]
        if not facts:
            return
        by_org: dict[uuid.UUID, list[Entry]] = {}
        for entry in facts:
            by_org.setdefault(entry.org_id, []).append(entry)
        for org_id, own in by_org.items():
            await self._write(org_id, own)

    async def _write(self, org_id: uuid.UUID, entries: Sequence[Entry]) -> None:
        run_plans = await self._decided_run_plans(org_id, entries)
        work = await self._work_nodes(org_id, entries, run_plans.values())
        agents = await self._activity_agents(org_id, entries)
        edges: list[TraceEdge] = []
        for entry in entries:
            for from_ref, relation, to_ref, project_id, plan_ref in self._links(entry, work, agents, run_plans):
                check_edge(from_ref, relation, to_ref)
                edges.append(
                    TraceEdge(
                        uuid7(),
                        org_id,
                        from_ref,
                        relation,
                        to_ref,
                        entry.id,
                        entry.recorded_at,
                        project_id,
                        plan_ref,
                    )
                )
        if edges:
            await self._graph.add(edges)

    async def _decided_run_plans(self, org_id: uuid.UUID, entries: Sequence[Entry]) -> Mapping[uuid.UUID, uuid.UUID]:
        """The plan of each run a decision of the batch was taken in (one read for the batch)."""
        runs = {
            run
            for entry in entries
            if entry.type == "decision.opened" and (run := _uuid(entry.payload.get("run"))) is not None
        }
        if not runs or self._plans is None:
            return {}
        return await self._plans.run_plans(org_id, runs)

    async def _work_nodes(self, org_id: uuid.UUID, entries: Sequence[Entry], decided: Iterable[uuid.UUID]) -> Placed:
        """The items, plans, claims, runs and sessions the batch's entries name, and the plans of the runs its
        decisions were taken in (``decided``), with their projects: one read of each kind. A session is read only
        when it was informed by a handoff of no project."""
        items: set[uuid.UUID] = set()
        plans: set[uuid.UUID] = set(decided)
        claims: set[uuid.UUID] = set()
        runs: set[uuid.UUID] = set()
        sessions: set[uuid.UUID] = set()
        for entry in entries:
            if entry.type in ACTIVITY_FACTS and (item := _uuid(entry.payload.get("item"))) is not None:
                items.add(item)
            elif entry.type == "run.started":
                items.update(found for found in (_uuid(entry.payload.get("item")),) if found is not None)
                plans.update(found for found in (_uuid(entry.payload.get("plan")),) if found is not None)
            elif entry.type == "handoff.proposed":
                items.update(_uuids(entry.payload.get("items")))
                claims.update(_uuids(entry.payload.get("claims")))
                runs.update(_uuids(entry.payload.get("runs")))
            elif entry.type == "decision.opened" and (run := _uuid(entry.payload.get("run"))) is not None:
                runs.add(run)
            elif (
                entry.type == "handoff.accepted"
                and entry.project_id is None
                and (session := _informed_session(entry)) is not None
            ):
                sessions.add(session)
        placed: dict[uuid.UUID, tuple[NodeRef, uuid.UUID | None]] = {}
        if items:
            for item_id, summary in (await self._items.item_summaries(org_id, items)).items():
                try:
                    placed[item_id] = (NodeRef.item(summary.human_id), summary.project_id)
                except ValidationFailed:
                    _log.warning(
                        "trace edges skip an item without a human id", org_id=str(org_id), item_id=str(item_id)
                    )
        if plans:
            for plan_id, plan in (await self._items.plan_summaries(org_id, plans)).items():
                try:
                    placed[plan_id] = (NodeRef.plan(plan.human_id), plan.project_id)
                except ValidationFailed:
                    _log.warning("trace edges skip a plan without a human id", org_id=str(org_id), plan_id=str(plan_id))
        if claims:
            for claim_id, project_id in (await self._carried.claim_projects(org_id, claims)).items():
                placed[claim_id] = (NodeRef.of(NodeType.CLAIM, claim_id), project_id)
        if runs:
            for run_id, project_id in (await self._carried.run_projects(org_id, runs)).items():
                placed[run_id] = (NodeRef.of(NodeType.RUN, run_id), project_id)
        if sessions:
            for session_id, project_id in (await self._carried.session_projects(org_id, sessions)).items():
                placed[session_id] = (NodeRef.of(NodeType.SESSION, session_id), project_id)
        return placed

    async def _activity_agents(self, org_id: uuid.UUID, entries: Sequence[Entry]) -> Mapping[uuid.UUID, uuid.UUID]:
        """The agent of each activity whose entry names none, from its session (one read for the batch)."""
        unnamed = {
            activity
            for entry in entries
            if entry.type in ACTIVITY_FACTS
            and entry.attribution.agent_id is None
            and (activity := _uuid(entry.subject_id)) is not None
        }
        if not unnamed or self._agents is None:
            return {}
        return await self._agents.activity_agents(org_id, unnamed)

    def _links(
        self,
        entry: Entry,
        work: Placed,
        agents: Mapping[uuid.UUID, uuid.UUID],
        run_plans: Mapping[uuid.UUID, uuid.UUID],
    ) -> list[Link]:
        subject = _uuid(entry.subject_id)
        if subject is None:
            return []
        payload: Mapping[str, Any] = entry.payload
        project = entry.project_id
        if entry.type == "session.started":
            return _session_links(entry, subject)
        if entry.type == "run.started":
            run = NodeRef.of(NodeType.RUN, subject)
            wholes = [
                placed
                for key, node_type in (("item", NodeType.ITEM), ("plan", NodeType.PLAN))
                if (placed := _placed(work, payload.get(key), node_type)) is not None
            ]
            return [(run, Relation.PART_OF, whole, whole_project or project, None) for whole, whole_project in wholes]
        if entry.type in ACTIVITY_FACTS:
            node = NodeRef.of(NodeType.ACTIVITY, subject)
            placed = _placed(work, payload.get("item"), NodeType.ITEM)
            links: list[Link] = []
            if placed is not None:
                item, project = placed
                links.append((node, Relation.USED, item, project, None))
            agent = _node(NodeType.AGENT, entry.attribution.agent_id or agents.get(subject))
            if agent is not None:
                plan = str(placed[0]) if placed is not None else None
                links.append((node, Relation.WAS_ASSOCIATED_WITH, agent, project, plan))
            return links
        if entry.type == "handoff.proposed":
            handoff = NodeRef.of(NodeType.HANDOFF, subject)
            carried: list[tuple[NodeRef, uuid.UUID | None]] = []
            for key, node_type in (("claims", NodeType.CLAIM), ("items", NodeType.ITEM), ("runs", NodeType.RUN)):
                carried += [p for v in _uuids(payload.get(key)) if (p := _placed(work, v, node_type)) is not None]
            return [(handoff, Relation.CARRIES, node, node_project, None) for node, node_project in carried]
        if entry.type == "handoff.accepted":
            # The handoff's entry has the handoff's project; one of no project files the edge under the session's.
            informed = _informed_session(entry)
            if project is not None:
                session = _node(NodeType.SESSION, informed)
            else:
                placed = _placed(work, informed, NodeType.SESSION)
                session, project = placed if placed is not None else (None, None)
            if session is None:
                return []
            return [(session, Relation.WAS_INFORMED_BY, NodeRef.of(NodeType.HANDOFF, subject), project, None)]
        # decision.opened: the decision's entry has the decision's own project, which decides when it names no run
        decision = NodeRef.of(NodeType.DECISION, subject)
        if (run_id := _uuid(payload.get("run"))) is not None:
            placed = _placed(work, run_id, NodeType.RUN)
            if placed is None:
                return []
            links = [(decision, Relation.DECIDES, placed[0], placed[1], None)]
            plan = _placed(work, run_plans.get(run_id), NodeType.PLAN)
            if plan is not None:
                links.append((decision, Relation.DECIDES, plan[0], plan[1] or placed[1], None))
            return links
        if project is None:
            return []
        return [(decision, Relation.DECIDES, NodeRef.of(NodeType.PROJECT, project), project, None)]


def _informed_session(entry: Entry) -> uuid.UUID | None:
    """The session an accepted handoff informed: the one that got its claims, or else the accepting caller's."""
    return _uuid(entry.payload.get("session")) or entry.attribution.session_id


def _placed(work: Placed, value: object, node_type: NodeType) -> tuple[NodeRef, uuid.UUID | None] | None:
    """The node and project of the record an entry names, when it is of that type and the ledger placed it."""
    record_id = _uuid(value)
    found = work.get(record_id) if record_id is not None else None
    return found if found is not None and found[0].type is node_type else None


def _session_links(entry: Entry, session_id: uuid.UUID) -> list[Link]:
    attribution, project = entry.attribution, entry.project_id
    session = NodeRef.of(NodeType.SESSION, session_id)
    agent = _node(NodeType.AGENT, attribution.agent_id)
    device = _node(NodeType.DEVICE, attribution.device_id)
    person = _node(NodeType.MEMBER, attribution.on_behalf_of or attribution.member_id)
    links: list[Link] = []
    if agent is not None:
        links.append((session, Relation.WAS_ASSOCIATED_WITH, agent, project, None))
    if device is not None:
        links.append((session, Relation.RAN_ON, device, project, None))
    if agent is not None and person is not None:
        links.append((agent, Relation.ACTED_ON_BEHALF_OF, person, None, None))
    service_account = _node(NodeType.SERVICE_ACCOUNT, attribution.service_account_id)
    if service_account is not None and person is not None:
        links.append((service_account, Relation.ACTED_ON_BEHALF_OF, person, None, None))
    return links
