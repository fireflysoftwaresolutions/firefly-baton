"""Who does a run step: the facts the one assignment rule needs, read for a step (ADR 0044 decisions 4, 5 and 7).

``StepAssignments`` reads the acting person's rights (organization role, project role, teams), the step as a
``Unit`` (its roles, its run's owner and owning session, the live session that runs it) and every holder a change
names as a ``Candidate`` (an agent's or a lane's person, whether that person may work in the run's project, the
agent's capabilities, whether a person is a teammate), then ``shared.kernel.assignment.decide`` answers. Every step
path calls it: ``assignStep``, the deprecated assignee fields of ``updateStep`` and ``addSteps``.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field

from pyfly.container import service

from baton_protocol.ids import encode
from baton_server.execution.application.ports import (
    IdentityGateway,
    LaneRepository,
    PlanTakeFacts,
    ProjectResolver,
    SessionRepository,
)
from baton_server.execution.application.views import session_ref
from baton_server.execution.domain.work import ProgressRun, Step, StepState
from baton_server.identity.application.api import MemberStatus
from baton_server.shared.kernel.assignment import (
    DIRECT_HOST,
    UNCHANGED,
    Actor,
    Assignment,
    Candidate,
    Change,
    Channel,
    Holder,
    HolderKind,
    How,
    Unchanged,
    Unit,
    UnitKind,
    Via,
    decide,
    require_may_work,
)
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.principal import Principal, ProjectRole


@dataclass(frozen=True, slots=True)
class AssigneeSpec:
    """Exactly one holder a request names (openapi ``AssigneeWrite``). ``pointer``: where the request named it, when
    its contract names the holder in a field of its own (``StepCreate``'s ``assignee_member``, ``StepReassign``'s
    ``assignee_team``); otherwise an unknown holder is refused at ``/member``, ``/team``, ``/agent`` or ``/lane``. It
    is no part of the holder: two specs of one holder are equal."""

    member_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    lane_id: uuid.UUID | None = None
    pointer: str | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if sum(value is not None for value in (self.member_id, self.team_id, self.agent_id, self.lane_id)) != 1:
            raise ValidationFailed("Name exactly one of member, team, agent or lane.", errors=[("", "exactly one")])


@dataclass(frozen=True, slots=True)
class RoleChange:
    """A request to change a step's roles (openapi ``AssignmentChange``), before its holders are resolved."""

    responsible: AssigneeSpec | Unchanged | None = UNCHANGED
    accountable: uuid.UUID | Unchanged | None = UNCHANGED
    consulted_add: tuple[AssigneeSpec, ...] = ()
    consulted_remove: tuple[AssigneeSpec, ...] = ()
    informed_add: tuple[AssigneeSpec, ...] = ()
    informed_remove: tuple[AssigneeSpec, ...] = ()
    reason: str | None = None
    via: Via = Via.ASSIGN


@service
class StepAssignments:
    def __init__(
        self,
        identity: IdentityGateway,
        projects: ProjectResolver,
        sessions: SessionRepository,
        lanes: LaneRepository,
    ) -> None:
        self._identity = identity
        self._projects = projects
        self._sessions = sessions
        self._lanes = lanes

    async def decide(
        self,
        principal: Principal,
        run: ProgressRun,
        step: Step,
        change: RoleChange,
        *,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
        plan: PlanTakeFacts | None = None,
    ) -> Assignment:
        """The step's roles after ``change`` by ``principal``, or the rule's refusal; ``plan`` is the run's plan when
        the change is a take, which reads its owner and whether it is open to take (R56.1)."""
        actor = await self.actor(
            principal, run.project_id, confirmed_tool=confirmed_tool, session_is_own_chat=session_is_own_chat
        )
        unit = await self.unit(principal.org_id, run, step, plan=plan)
        resolved = await self.change(principal, run.project_id, change, actor=actor)
        return decide(actor, unit, resolved)

    async def decide_as(
        self,
        org_id: uuid.UUID,
        actor: Actor,
        run: ProgressRun,
        step: Step,
        change: RoleChange,
        *,
        plan: PlanTakeFacts | None = None,
    ) -> Assignment:
        """The rule for a change baton makes on someone's behalf (a removal's handover, a plan's default accountable
        when a run joins the plan): ``actor`` is given; ``plan`` is the run's plan, whose owner answers for it."""
        unit = await self.unit(org_id, run, step, plan=plan)
        resolved = await self.change_in(org_id, run.project_id, change, actor=actor)
        return decide(actor, unit, resolved)

    async def require_accountable(
        self, principal: Principal, project_id: uuid.UUID | None, member_id: uuid.UUID, pointer: str
    ) -> None:
        """The accountable a new step names (``StepCreate``'s ``accountable``): a known member who may work in the
        run's project, as the rule checks every new accountable (R54.2); 422 at ``pointer`` otherwise, naming the
        person. Only the run's owner adds its steps, and the run's owner answers for them, so naming one needs no
        other right."""
        actor = await self.actor(principal, project_id)
        spec = AssigneeSpec(member_id=member_id, pointer=pointer)
        require_may_work(pointer, (await self._candidates(principal.org_id, project_id, [spec], actor=actor))[spec])

    async def receiver(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Actor:
        """Who takes a removed member's work, acting as the person (a handover is never an agent's change)."""
        teams = frozenset(await self._identity.teams_of(org_id, member_id))
        return Actor(member_id=member_id, channel=Channel.PERSON, team_ids=teams)

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return await self._identity.team_members(org_id, team_id)

    async def actor(
        self,
        principal: Principal,
        project_id: uuid.UUID | None,
        *,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
    ) -> Actor:
        role = await self._projects.role_of(principal, project_id) if project_id is not None else None
        teams = await self._identity.teams_of(principal.org_id, principal.member_id) if principal.member_id else ()
        return Actor.of(
            principal,
            maintainer=role is ProjectRole.MAINTAINER,
            team_ids=teams,
            confirmed_tool=confirmed_tool,
            session_is_own_chat=session_is_own_chat,
        )

    async def unit(self, org_id: uuid.UUID, run: ProgressRun, step: Step, *, plan: PlanTakeFacts | None = None) -> Unit:
        """A step a live session runs is work in progress (R54.7): the session it was started in, else the run's,
        while the step runs. A playbook step that names a capability is given only to an agent with it (R46.2).
        An unassigned open step may be taken at once in a run of no plan or of a plan open to take, as items are
        (R56.1); ``plan`` names the run's plan and its owner when the caller read them."""
        running = None
        if step.state is StepState.RUNNING:
            runner = step.session_id or run.session_id
            session = (await self._sessions.many(org_id, [runner])).get(runner) if runner is not None else None
            if session is not None and session.live:
                running = session
        return Unit(
            UnitKind.STEP,
            How(
                console_path=f"/runs/{encode('run', run.id)}",
                command=f'baton work assign {encode("stp", step.id)} --to <who> --reason "…"',
            ),
            responsible=step.responsible,
            accountable=run.accountable_of(step),
            consulted=step.consulted,
            informed=step.informed,
            capability=step.performer.capability if step.performer is not None else None,
            plan_owner=plan.owner_member_id if plan is not None else None,
            takeable=step.responsible is None
            and not step.state.closed
            and (run.plan_id is None or (plan is not None and plan.open_to_take and not plan.superseded)),
            run_owner=run.owner_member_id,
            run_session=run.session_id,
            running_session=running.id if running is not None else None,
            running_session_ref=session_ref(running) if running is not None else None,
        )

    async def change(
        self, principal: Principal, project_id: uuid.UUID | None, change: RoleChange, *, actor: Actor
    ) -> Change:
        return await self.change_in(principal.org_id, project_id, change, actor=actor)

    async def change_in(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, change: RoleChange, *, actor: Actor
    ) -> Change:
        named = [
            spec
            for spec in (
                change.responsible if isinstance(change.responsible, AssigneeSpec) else None,
                *change.consulted_add,
                *change.informed_add,
            )
            if spec is not None
        ]
        if not isinstance(change.accountable, Unchanged) and change.accountable is not None:
            named.append(AssigneeSpec(member_id=change.accountable))
        candidates = await self._candidates(org_id, project_id, named, actor=actor)
        removed = await self._holders(org_id, [*change.consulted_remove, *change.informed_remove])
        responsible: Candidate | Unchanged | None = UNCHANGED
        if change.responsible is None or isinstance(change.responsible, AssigneeSpec):
            responsible = candidates[change.responsible] if change.responsible is not None else None
        accountable: Candidate | Unchanged | None = UNCHANGED
        if not isinstance(change.accountable, Unchanged):
            accountable = (
                candidates[AssigneeSpec(member_id=change.accountable)] if change.accountable is not None else None
            )
        return Change(
            responsible=responsible,
            accountable=accountable,
            consulted_add=tuple(candidates[spec] for spec in change.consulted_add),
            consulted_remove=tuple(removed[spec] for spec in change.consulted_remove),
            informed_add=tuple(candidates[spec] for spec in change.informed_add),
            informed_remove=tuple(removed[spec] for spec in change.informed_remove),
            reason=change.reason,
            via=change.via,
        )

    async def _holders(self, org_id: uuid.UUID, specs: Sequence[AssigneeSpec]) -> dict[AssigneeSpec, Holder]:
        """Each holder a request names, with an agent's or a lane's person; an unknown agent or lane is 422."""
        agents = await self._identity.agents(org_id, {s.agent_id for s in specs if s.agent_id is not None})
        lanes = await self._lanes.many(org_id, {s.lane_id for s in specs if s.lane_id is not None})
        lane_sessions = await self._sessions.many(org_id, {lane.session_id for lane in lanes.values()})
        holders: dict[AssigneeSpec, Holder] = {}
        for spec in specs:
            if spec.member_id is not None:
                holders[spec] = Holder.person(spec.member_id)
            elif spec.team_id is not None:
                holders[spec] = Holder.team(spec.team_id)
            elif spec.agent_id is not None:
                agent = agents.get(spec.agent_id)
                if agent is None:
                    raise ValidationFailed("No such agent.", errors=[(spec.pointer or "/agent", "unknown agent")])
                holders[spec] = Holder.agent(agent.id, person=agent.member_id)
            elif spec.lane_id is not None:
                lane = lanes.get(spec.lane_id)
                session = lane_sessions.get(lane.session_id) if lane is not None else None
                if lane is None or session is None or lane.ended_at is not None:
                    raise ValidationFailed("No such live lane.", errors=[(spec.pointer or "/lane", "unknown lane")])
                holders[spec] = Holder.lane(lane.id, agent=session.agent_id, person=session.member_id)
        return holders

    async def _candidates(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, specs: Sequence[AssigneeSpec], *, actor: Actor
    ) -> dict[AssigneeSpec, Candidate]:
        holders = await self._holders(org_id, specs)
        teams = await self._identity.team_names(org_id, {h.team_id for h in holders.values() if h.team_id})
        for spec, holder in holders.items():
            if holder.kind is HolderKind.TEAM and holder.team_id not in teams:
                raise ValidationFailed("No such team.", errors=[(spec.pointer or "/team", "unknown team")])
        people = {h.member_id for h in holders.values() if h.member_id is not None}
        known = await self._identity.members(org_id, people)
        working = await self._may_work(org_id, project_id, people)
        agents = await self._identity.agents(org_id, {h.agent_id for h in holders.values() if h.agent_id})
        mates = await self._teammates(org_id, actor, people)
        candidates: dict[AssigneeSpec, Candidate] = {}
        for spec, holder in holders.items():
            person = holder.member_id
            summary = known.get(person) if person is not None else None
            if holder.kind is HolderKind.PERSON and summary is None:
                raise ValidationFailed("No such member.", errors=[(spec.pointer or "/member", "unknown member")])
            agent = agents.get(holder.agent_id) if holder.agent_id is not None else None
            candidates[spec] = Candidate(
                holder,
                may_work=holder.team_id is not None or (person is not None and person in working),
                capabilities=frozenset(agent.capabilities) if agent is not None else None,
                teammate=person in mates,
                person_ref=(
                    {"id": encode("mbr", person), "display_name": summary.display_name, "former": summary.former}
                    if person is not None and summary is not None
                    else None
                ),
                direct=holder.kind is HolderKind.AGENT and agent is not None and agent.host_kind == DIRECT_HOST,
            )
        return candidates

    async def _may_work(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, people: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        """Active members who may work in the project: a contributor or more; any active member for a run in no
        project."""
        if not people:
            return frozenset()
        if project_id is None:
            known = await self._identity.members(org_id, people)
            return frozenset(member for member, summary in known.items() if summary.status is MemberStatus.ACTIVE)
        return await self._projects.members_with_role(org_id, project_id, ProjectRole.CONTRIBUTOR, among=people)

    async def _teammates(self, org_id: uuid.UUID, actor: Actor, people: Collection[uuid.UUID]) -> frozenset[uuid.UUID]:
        if not actor.team_ids or not people:
            return frozenset()
        working = await self._identity.working_members(org_id, actor.team_ids)
        members = {member for team in working.values() for member in team}
        return frozenset(person for person in people if person != actor.member_id and person in members)
