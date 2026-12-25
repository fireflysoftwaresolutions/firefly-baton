"""The ledger's bindings to identity and execution, and the shared ``References`` every context renders with.

Each class names its port as a base so the pyfly container injects it wherever the port is asked for:

- ``ReferenceBodies`` is ``shared.kernel.references.References``: one batch read of identity's people, agents,
  devices and service accounts and of execution's sessions and lanes per answer; an attribution that kept a
  session but no agent or device takes them from the session, which has exactly one of each.
- ``ExecutionGateway`` is the ledger's ``Execution``: producing sessions, sites of activities and steps, runs and
  their estimates, from ``ExecutionApi``.
- ``ExecutionNodeFacts`` is the ledger's ``ExecutionNodes``: sessions, activities, steps, runs and decisions from
  execution, agents, devices, members and service accounts from identity. Handoffs and claims are described by
  their own contexts once they publish a description; until then the walk shows them by reference only.
- ``ExecutionActivityAgents`` is the ledger's ``ActivityAgents``: the agent of each activity's session, from
  ``ExecutionApi.activity_sessions``, for the trace edge of an activity whose entry names no agent.
- ``CarriedWorkProjects`` is the ledger's ``CarriedProjects``: each claim's project from
  ``CoordinationApi.claim_project_ids``, each run's from ``ExecutionApi.run_projects`` and each session's from
  ``ExecutionApi.session_projects``, one read of each, for the trace edges of a handoff and a decision (D463, D497).
- ``IdentityDirectory`` is the ledger's ``Directory``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pyfly.container import Provider, service

from baton_protocol.ids import InvalidTypeIdError, decode
from baton_server.coordination.application.api import CoordinationApi
from baton_server.execution.application.api import ExecutionApi, PlannedWork, SessionRefFacts
from baton_server.identity.application.api import IdentityApi
from baton_server.ledger.application.ports import (
    ActivityAgents,
    CarriedProjects,
    Directory,
    Execution,
    ExecutionNodes,
    NodeFacts,
    Planned,
    ProducingSession,
    RunPlanSource,
    WorkSite,
)
from baton_server.ledger.domain.refs import NodeRef, NodeType
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.references import ReferenceBook, References

_EXECUTION_KINDS = {
    NodeType.SESSION: ("session", "ses"),
    NodeType.ACTIVITY: ("activity", "act"),
    NodeType.STEP: ("step", "stp"),
    NodeType.RUN: ("run", "run"),
    NodeType.DECISION: ("decision", "dec"),
}
_IDENTITY_KINDS = {
    NodeType.MEMBER: "mbr",
    NodeType.AGENT: "agt",
    NodeType.DEVICE: "dev",
    NodeType.SERVICE_ACCOUNT: "sva",
}


class Book(ReferenceBook):
    def __init__(
        self,
        people: Any,
        sessions: Mapping[uuid.UUID, SessionRefFacts],
        lanes: Mapping[uuid.UUID, dict[str, Any]],
    ) -> None:
        self._people = people
        self._sessions = sessions
        self._lanes = lanes

    def member(self, member_id: uuid.UUID | None) -> dict[str, Any] | None:
        return self._people.member(member_id)

    def agent(self, agent_id: uuid.UUID | None) -> dict[str, Any] | None:
        return self._people.agent(agent_id)

    def attribution(self, attribution: Attribution, at: dt.datetime) -> dict[str, Any]:
        session = self._sessions.get(attribution.session_id) if attribution.session_id is not None else None
        lane = self._lanes.get(attribution.lane_id) if attribution.lane_id is not None else None
        return self._people.attribution_body(
            _filled(attribution, session), at=at, session=session.body if session is not None else None, lane=lane
        )


def _filled(attribution: Attribution, session: SessionRefFacts | None) -> Attribution:
    if session is None or (attribution.agent_id is not None and attribution.device_id is not None):
        return attribution
    return dataclasses.replace(
        attribution,
        agent_id=attribution.agent_id or session.agent_id,
        device_id=attribution.device_id or session.device_id,
    )


def _planned(planned: PlannedWork) -> Planned:
    return Planned(
        NodeRef.of(NodeType.STEP if planned.kind == "step" else NodeType.RUN, planned.id),
        planned.estimate_minutes,
        planned.kind_of_work,
        planned.step_ids,
        planned.item_id,
        planned.calibrates,
        planned.closed_at,
        planned.project_id,
        planned.run_started_at,
    )


@service
class ReferenceBodies(References):
    """Execution is looked up when first used: it renders references itself (claims, sessions), so resolving it
    while the container builds this bean is a cycle."""

    def __init__(self, identity: IdentityApi, execution: Provider[ExecutionApi]) -> None:
        self._identity = identity
        self._execution = execution

    async def book(
        self,
        org_id: uuid.UUID,
        *,
        attributions: Collection[Attribution] = (),
        members: Collection[uuid.UUID] = (),
        agents: Collection[uuid.UUID] = (),
    ) -> ReferenceBook:
        execution = self._execution.get()
        sessions = await execution.session_refs(
            org_id, {a.session_id for a in attributions if a.session_id is not None}
        )
        lanes = await execution.lane_refs(org_id, {a.lane_id for a in attributions if a.lane_id is not None})
        filled = [_filled(a, sessions.get(a.session_id) if a.session_id else None) for a in attributions]
        people = await self._identity.references(
            org_id,
            members={
                *members,
                *(a.member_id for a in filled if a.member_id),
                *(a.on_behalf_of for a in filled if a.on_behalf_of),
            },
            agents={*agents, *(a.agent_id for a in filled if a.agent_id)},
            devices={a.device_id for a in filled if a.device_id is not None},
            service_accounts={a.service_account_id for a in filled if a.service_account_id is not None},
        )
        return Book(people, sessions, lanes)


@service
class ExecutionGateway(Execution):
    def __init__(self, execution: Provider[ExecutionApi]) -> None:
        self._execution = execution

    async def session(self, principal: Principal, session_id: uuid.UUID) -> ProducingSession | None:
        own = await self._execution.get().own_session(principal, session_id)
        if own is None:
            return None
        return ProducingSession(own.session_id, own.member_id, own.agent_id, own.device_id, own.project_id)

    async def site(
        self, principal: Principal, *, activity_id: uuid.UUID | None, step_id: uuid.UUID | None
    ) -> WorkSite | None:
        site = await self._execution.get().site(principal, activity_id=activity_id, step_id=step_id)
        if site is None:
            return None
        return WorkSite(site.project_id, site.item_id, site.kind_of_work, site.activity_id)

    async def run_steps(self, org_id: uuid.UUID, run_id: uuid.UUID) -> frozenset[uuid.UUID]:
        return await self._execution.get().run_steps(org_id, run_id)

    async def kinds_of_work(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return await self._execution.get().kinds_of_work(org_id, step_ids)

    async def step_runs(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]:
        return await self._execution.get().step_runs(org_id, step_ids)

    async def run_starts(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, dt.datetime]:
        return await self._execution.get().run_starts(org_id, step_ids)

    async def planned(
        self,
        principal: Principal,
        *,
        project_ids: Collection[uuid.UUID],
        run_id: uuid.UUID | None,
        kind_of_work: str | None,
        start: dt.datetime,
        end: dt.datetime,
    ) -> Sequence[Planned]:
        work = await self._execution.get().planned(
            principal, project_ids=project_ids, run_id=run_id, kind_of_work=kind_of_work, start=start, end=end
        )
        return [_planned(planned) for planned in work]

    async def calibration_blocks(
        self, principal: Principal, kinds: Collection[tuple[uuid.UUID | None, str]], *, end: dt.datetime
    ) -> Mapping[tuple[uuid.UUID | None, str], Sequence[Planned]]:
        in_projects = [(project, kind) for project, kind in kinds if project is not None]
        blocks = await self._execution.get().calibration_blocks(principal, in_projects, end=end)
        return {key: [_planned(planned) for planned in block] for key, block in blocks.items()}


@service
class ExecutionActivityAgents(ActivityAgents):
    def __init__(self, execution: Provider[ExecutionApi]) -> None:
        self._execution = execution

    async def activity_agents(
        self, org_id: uuid.UUID, activity_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, uuid.UUID]:
        if not activity_ids:
            return {}
        found = await self._execution.get().activity_sessions(org_id, activity_ids)
        return {activity_id: session.agent_id for activity_id, session in found.items()}


@service
class ExecutionRunPlans(RunPlanSource):
    def __init__(self, execution: Provider[ExecutionApi]) -> None:
        self._execution = execution

    async def run_plans(self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]:
        return await self._execution.get().run_plans(org_id, run_ids) if run_ids else {}


@service
class CarriedWorkProjects(CarriedProjects):
    def __init__(self, coordination: Provider[CoordinationApi], execution: Provider[ExecutionApi]) -> None:
        self._coordination = coordination
        self._execution = execution

    async def claim_projects(
        self, org_id: uuid.UUID, claim_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, uuid.UUID | None]:
        return await self._coordination.get().claim_project_ids(org_id, claim_ids) if claim_ids else {}

    async def run_projects(
        self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, uuid.UUID | None]:
        return await self._execution.get().run_projects(org_id, run_ids) if run_ids else {}

    async def session_projects(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, uuid.UUID | None]:
        return await self._execution.get().session_projects(org_id, session_ids) if session_ids else {}


def _ids(refs: Collection[NodeRef], node_type: NodeType, prefix: str) -> dict[uuid.UUID, NodeRef]:
    found: dict[uuid.UUID, NodeRef] = {}
    for ref in refs:
        if ref.type is node_type:
            try:
                found[decode(ref.id, prefix)] = ref
            except InvalidTypeIdError:
                continue
    return found


@service
class ExecutionNodeFacts(ExecutionNodes):
    def __init__(self, identity: IdentityApi, execution: Provider[ExecutionApi]) -> None:
        self._identity = identity
        self._execution = execution

    async def describe(self, principal: Principal, refs: Collection[NodeRef]) -> Mapping[NodeRef, NodeFacts]:
        facts: dict[NodeRef, NodeFacts] = {}
        for node_type, (kind, prefix) in _EXECUTION_KINDS.items():
            wanted = _ids(refs, node_type, prefix)
            if not wanted:
                continue
            for record_id, view in (await self._execution.get().describe(principal, kind, wanted.keys())).items():
                facts[wanted[record_id]] = NodeFacts(
                    label=view.label,
                    state=view.state,
                    record_id=record_id,
                    project_id=view.project_id,
                    at=view.at,
                    member_id=view.member_id,
                    ended_at=view.ended_at,
                )
        wanted = {node_type: _ids(refs, node_type, prefix) for node_type, prefix in _IDENTITY_KINDS.items()}
        if any(wanted.values()):
            people = await self._identity.references(
                principal.org_id,
                members=wanted[NodeType.MEMBER].keys(),
                agents=wanted[NodeType.AGENT].keys(),
                devices=wanted[NodeType.DEVICE].keys(),
                service_accounts=wanted[NodeType.SERVICE_ACCOUNT].keys(),
            )
            for record_id, ref in wanted[NodeType.MEMBER].items():
                if (body := people.member(record_id)) is not None:
                    facts[ref] = NodeFacts(label=str(body["display_name"]), record_id=record_id, member_id=record_id)
            for record_id, ref in wanted[NodeType.AGENT].items():
                if (body := people.agent(record_id)) is not None:
                    facts[ref] = NodeFacts(label=str(body.get("label") or body["host_kind"]), record_id=record_id)
            for record_id, ref in wanted[NodeType.DEVICE].items():
                if (body := people.device(record_id)) is not None:
                    facts[ref] = NodeFacts(label=str(body["name"]), record_id=record_id)
            for record_id, ref in wanted[NodeType.SERVICE_ACCOUNT].items():
                if (body := people.service_account(record_id)) is not None:
                    facts[ref] = NodeFacts(label=str(body["name"]), record_id=record_id)
        return facts


@service
class IdentityDirectory(Directory):
    def __init__(self, identity: IdentityApi) -> None:
        self._identity = identity

    async def active_members(self, org_id: uuid.UUID) -> int:
        return await self._identity.active_member_count(org_id)

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return await self._identity.team_members(org_id, team_id)

    async def agent_member(self, org_id: uuid.UUID, agent_id: uuid.UUID) -> uuid.UUID | None:
        return (await self._identity.agent_members(org_id, [agent_id])).get(agent_id)

    async def agent_kinds(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {
            agent_id: agent.host_kind for agent_id, agent in (await self._identity.agents(org_id, agent_ids)).items()
        }

    async def time_zone(self, org_id: uuid.UUID) -> str | None:
        return (await self._identity.organization(org_id)).time_zone

    async def retention_months(self, org_id: uuid.UUID) -> int | None:
        organization = await self._identity.organization(org_id)
        return None if organization.legal_hold else organization.retention_months
