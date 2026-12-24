"""Who does a work item: the facts the one assignment rule needs, read for an item (ADR 0044 decisions 4, 5 and 7).

``ItemAssignments`` reads the acting person's rights (organization role, project role, teams), the item as a
``Unit`` (its roles, its plan's owner, whether it is open to take, the lock and its holder) and every holder a change
names as a ``Candidate`` (an agent's person, whether that person may work in the item's project, the agent's
capabilities, whether a person is a teammate, the responsible's open work and capacity), then
``shared.kernel.assignment.decide`` answers. Every item path calls it: ``assignItem``, the deprecated assignee fields
of ``createItem`` and ``updateItem``, ``delegateItem``, ``watchItem``, ``takeItem``, an accepted take request,
``takeInboxItem``, a board move and a distribution.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field

from pyfly.container import service

from baton_protocol.ids import encode
from baton_server.portfolio.application.api import PortfolioApi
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
    channel_of,
    decide,
)
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.principal import Principal, ProjectRole
from baton_server.work.application.load import seen_by
from baton_server.work.application.ports import Directory, ItemLocks, PlanRepository, WorkLoad
from baton_server.work.domain.items import WorkItem

VIEWER_ROLE = "viewer"
"""Identity's team role of a person who only views the team's projects (ADR 0048)."""


@dataclass(frozen=True, slots=True)
class AssigneeSpec:
    """Exactly one holder a request names (openapi ``AssigneeWrite``); items take no lane. ``pointer``: where the
    request named it, when its contract names the holder in a field of its own (``createWorkItem``'s
    ``assignee_member``); otherwise an unknown holder is refused at ``/member``, ``/team`` or ``/agent``. It is no part
    of the holder: two specs of one holder are equal."""

    member_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    pointer: str | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if sum(value is not None for value in (self.member_id, self.team_id, self.agent_id)) != 1:
            raise ValidationFailed("Name exactly one of member, team or agent.", errors=[("", "exactly one")])


@dataclass(frozen=True, slots=True)
class RoleChange:
    """A request to change an item's roles (openapi ``AssignmentChange``), before its holders are resolved."""

    responsible: AssigneeSpec | Unchanged | None = UNCHANGED
    accountable: uuid.UUID | Unchanged | None = UNCHANGED
    consulted_add: tuple[AssigneeSpec, ...] = ()
    consulted_remove: tuple[AssigneeSpec, ...] = ()
    informed_add: tuple[AssigneeSpec, ...] = ()
    informed_remove: tuple[AssigneeSpec, ...] = ()
    reason: str | None = None
    via: Via = Via.ASSIGN

    @property
    def names_roles(self) -> bool:
        """Something besides the responsible changes."""
        return not isinstance(self.accountable, Unchanged) or any(
            (self.consulted_add, self.consulted_remove, self.informed_add, self.informed_remove)
        )


def how_for(item: WorkItem) -> How:
    """The console page and the CLI command the person uses for a change their agent may not make."""
    return How(
        console_path=f"/items/{item.human_id}",
        command=f'baton work assign {item.human_id} --to <who> --reason "…"',
    )


@service
class ItemAssignments:
    def __init__(
        self,
        directory: Directory,
        portfolio: PortfolioApi,
        plans: PlanRepository,
        locks: ItemLocks,
        load: WorkLoad,
    ) -> None:
        self._directory = directory
        self._portfolio = portfolio
        self._plans = plans
        self._locks = locks
        self._load = load

    async def decide(
        self,
        principal: Principal,
        item: WorkItem,
        change: RoleChange,
        *,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
        creator: bool = False,
    ) -> Assignment:
        """The item's roles after ``change`` by ``principal``, or the rule's refusal. ``creator``: the item is being
        created by the caller, who answers for the work it creates."""
        actor = await self.actor(
            principal, item.project_id, confirmed_tool=confirmed_tool, session_is_own_chat=session_is_own_chat
        )
        unit = await self.unit(principal, item, creator=creator and not actor.is_agent)
        resolved = await self.change(principal, item.project_id, change, actor=actor)
        return decide(actor, unit, resolved)

    async def decide_as(self, org_id: uuid.UUID, actor: Actor, item: WorkItem, change: RoleChange) -> Assignment:
        """The item's roles after ``change`` by an actor no request carries (the receiver of an accepted handoff):
        the same rule, with no over-capacity warning, since nobody's view of the load is asked for."""
        unit = await self._unit(item, creator=False)
        resolved = await self._resolve(org_id, item.project_id, change, actor=actor, loads=None)
        return decide(actor, unit, resolved)

    async def receiver(self, org_id: uuid.UUID, member_id: uuid.UUID, *, principal: Principal | None) -> Actor:
        """Who accepted a handoff (R35.6): the receiving person, or their agent accepting for them, which the rule
        lets take nothing but the work handed to its person. ``principal`` is the call that accepted it: its channel
        is ``channel_of``'s, so a device token without a used person confirmation, which names no agent, accepts as
        an agent too. None is baton's own handover of a removed member's work, which acts as the receiving person."""
        roles = await self._directory.teams_of(org_id, member_id)
        teams = frozenset(team for team, role in roles.items() if role != VIEWER_ROLE)
        if principal is None:
            return Actor(member_id=member_id, channel=Channel.PERSON, team_ids=teams)
        return Actor(member_id=member_id, channel=channel_of(principal), agent_id=principal.agent_id, team_ids=teams)

    async def actor(
        self,
        principal: Principal,
        project_id: uuid.UUID | None,
        *,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
    ) -> Actor:
        roles = await self._portfolio.roles(principal) if project_id is not None else {}
        role = roles.get(project_id) if project_id is not None else None
        roles = await self._directory.teams_of(principal.org_id, principal.member_id) if principal.member_id else {}
        # A team where the person only views is not one they work in: a viewer never takes its work (ADR 0048).
        teams = frozenset(team for team, role in roles.items() if role != VIEWER_ROLE)
        return Actor.of(
            principal,
            maintainer=role is not None and role.at_least(ProjectRole.MAINTAINER),
            team_ids=teams,
            confirmed_tool=confirmed_tool,
            session_is_own_chat=session_is_own_chat,
        )

    async def unit(self, principal: Principal, item: WorkItem, *, creator: bool = False) -> Unit:
        """An item under a lock is work in progress for anyone but its holder (R54.7); unassigned work is taken at
        once when it is in no plan or its plan is open to take (R56.1). ``creator``: the caller creates the item and
        answers for it."""
        return await self._unit(item, creator=creator, creator_id=principal.member_id)

    async def _unit(self, item: WorkItem, *, creator: bool, creator_id: uuid.UUID | None = None) -> Unit:
        plan = await self._plans.get(item.org_id, item.plan_id) if item.plan_id is not None else None
        lock = (await self._locks.item_locks(item.org_id, [item.id])).get(item.id)
        holder_ref = None
        if lock is not None:
            people = await self._directory.members(item.org_id, [lock.holder_member_id])
            person = people.get(lock.holder_member_id)
            holder_ref = {
                "member": member_ref(lock.holder_member_id, person.display_name if person else None, person),
                "your_other_session": False,
            }
        takeable = item.responsible is None and item.state.open and (plan is None or plan.open_to_take)
        return Unit(
            UnitKind.ITEM,
            how_for(item),
            responsible=item.responsible,
            accountable=creator_id if creator else item.accountable_member_id,
            consulted=item.consulted,
            informed=item.informed,
            capability=item.capability,
            plan_owner=plan.owner_member_id if plan is not None else None,
            takeable=takeable,
            lock_holder=lock.holder_member_id if lock is not None else None,
            lock_holder_ref=holder_ref,
        )

    async def change(
        self, principal: Principal, project_id: uuid.UUID | None, change: RoleChange, *, actor: Actor
    ) -> Change:
        return await self._resolve(principal.org_id, project_id, change, actor=actor, loads=principal)

    async def _resolve(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID | None,
        change: RoleChange,
        *,
        actor: Actor,
        loads: Principal | None,
    ) -> Change:
        """Every holder ``change`` names as a ``Candidate``; ``loads``: whose visible projects count the new
        responsible's load for the over-capacity warning (none without a reader)."""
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
        responsible_spec = change.responsible if isinstance(change.responsible, AssigneeSpec) else None
        candidates = await self._candidates(
            org_id, project_id, named, actor=actor, responsible=responsible_spec, loads=loads
        )
        removed = await self.holders(org_id, [*change.consulted_remove, *change.informed_remove])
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

    async def holders(self, org_id: uuid.UUID, specs: Sequence[AssigneeSpec]) -> dict[AssigneeSpec, Holder]:
        """Each holder a request names, with an agent's person; an unknown agent is 422."""
        agents = await self._directory.agents(org_id, {s.agent_id for s in specs if s.agent_id is not None})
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
        return holders

    async def _candidates(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID | None,
        specs: Sequence[AssigneeSpec],
        *,
        actor: Actor,
        responsible: AssigneeSpec | None,
        loads: Principal | None,
    ) -> dict[AssigneeSpec, Candidate]:
        holders = await self.holders(org_id, specs)
        teams = await self._directory.team_names(org_id, {h.team_id for h in holders.values() if h.team_id})
        for spec, holder in holders.items():
            if holder.kind is HolderKind.TEAM and holder.team_id not in teams:
                raise ValidationFailed("No such team.", errors=[(spec.pointer or "/team", "unknown team")])
        people = {h.member_id for h in holders.values() if h.member_id is not None}
        known = await self._directory.members(org_id, people)
        working = await self._may_work(org_id, project_id, people)
        agents = await self._directory.agents(org_id, {h.agent_id for h in holders.values() if h.agent_id})
        mates = await self._teammates(org_id, actor, people)
        load = (
            await self._loads(loads, holders.get(responsible) if responsible is not None else None)
            if loads is not None
            else (None, None)
        )
        candidates: dict[AssigneeSpec, Candidate] = {}
        for spec, holder in holders.items():
            person = holder.member_id
            summary = known.get(person) if person is not None else None
            if holder.kind is HolderKind.PERSON and summary is None:
                raise ValidationFailed("No such member.", errors=[(spec.pointer or "/member", "unknown member")])
            agent = agents.get(holder.agent_id) if holder.agent_id is not None else None
            open_units, capacity = load if spec == responsible else (None, None)
            candidates[spec] = Candidate(
                holder,
                may_work=holder.team_id is not None or (person is not None and person in working),
                capabilities=frozenset(agent.capabilities) if agent is not None else None,
                teammate=person in mates,
                person_ref=member_ref(person, summary.display_name, summary) if person and summary else None,
                open_units=open_units,
                capacity=capacity,
                direct=holder.kind is HolderKind.AGENT and agent is not None and agent.host_kind == DIRECT_HOST,
            )
        return candidates

    async def _loads(self, principal: Principal, holder: Holder | None) -> tuple[int | None, int | None]:
        """The new responsible's open work and capacity, for the over-capacity warning (R59.5): a person's own, an
        agent's the lower of its own and its person's (H4); none for a team."""
        if holder is None or holder.member_id is None or holder.kind is HolderKind.TEAM:
            return None, None
        person = holder.member_id
        load = (await self._load.load(principal.org_id, [person], seen=await seen_by(self._portfolio, principal))).get(
            person
        )
        facts = (await self._directory.work_facts(principal.org_id, [person])).get(person)
        if facts is None:
            return None, None
        capacity = facts.capacity
        if holder.agent_id is not None:
            agent = (await self._directory.agents(principal.org_id, [holder.agent_id])).get(holder.agent_id)
            if agent is not None:
                capacity = min(capacity, agent.capacity)
        return (load.open if load is not None else 0), capacity

    async def _may_work(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, people: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        """Active members who may work in the project: a contributor or more; any active member for an item of an
        initiative only."""
        if not people:
            return frozenset()
        if project_id is None:
            members = await self._directory.members(org_id, people)
            return frozenset(member for member, summary in members.items() if not summary.former)
        return await self._portfolio.members_with_role(org_id, project_id, ProjectRole.CONTRIBUTOR, among=people)

    async def _teammates(self, org_id: uuid.UUID, actor: Actor, people: Collection[uuid.UUID]) -> frozenset[uuid.UUID]:
        """The people who work in one of the actor's teams: one read per team of the actor, never one per person."""
        if not actor.team_ids or not people:
            return frozenset()
        working: set[uuid.UUID] = set()
        for team in sorted(actor.team_ids, key=str):
            working.update(await self._directory.team_members(org_id, team, working=True))
        return frozenset(person for person in people if person != actor.member_id and person in working)


def member_ref(member_id: uuid.UUID, name: str | None, summary: object | None) -> dict[str, object]:
    """The member's ``MemberRef`` body; one the directory no longer knows reads as a former member."""
    former = bool(getattr(summary, "former", False)) if summary is not None else True
    return {"id": encode("mbr", member_id), "display_name": name or "former member", "former": former}
