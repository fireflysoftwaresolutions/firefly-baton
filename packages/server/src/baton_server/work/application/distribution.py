"""Distribution (ADR 0044 decision 6, R55): a deterministic read of who could take a plan's open work, then an apply
of exactly that read.

The preview changes and stores nothing. It takes the plan's units in rank order (at most the organization's
``distribution_units``), offers only open work nobody has started (items in backlog, ready or blocked, steps pending
or blocked; assigned ones too with ``reassign_not_started``) and never work under a lock, and proposes for each
offered unit the candidate with the most free capacity: by capability among the people and agents who list the
unit's capability (people for a unit that names none), by load among everyone who may work in the project and is
not away today. An agent counts the lower of its own and its person's free capacity (H4). Each proposal adds to its
candidate's load before the next unit; ties break by fewer open units, then member id, then agent id (EC-122).

The basis carries the journal position and the SHA-256 of the RFC 8785 form of every input read; the apply
recomputes the inputs for the same reader and refuses with 412 and a fresh preview when their digest differs, so it
applies exactly what the person saw, as one change set ``dst_…`` (R55.4).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from pyfly.container import component, service
from pyfly.data.transaction import Isolation, Propagation, TransactionTemplate, is_transaction_active

from baton_protocol.canonical import canonical_json
from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import AsOf, Journal
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.assignment import Assignment, Channel, Holder, HolderKind, Via, channel_of
from baton_server.shared.kernel.errors import (
    DomainError,
    Forbidden,
    PersonRequired,
    StaleVersion,
    ValidationFailed,
)
from baton_server.shared.kernel.events import DomainEvent
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.work.application.assignments import AssigneeSpec, ItemAssignments, RoleChange
from baton_server.work.application.load import seen_by
from baton_server.work.application.plan_work import PlanWorkService, Unit, order_units
from baton_server.work.application.plans import PlanService
from baton_server.work.application.ports import Directory, ItemQuery, PlanRuns, WorkItemRepository, WorkLoad
from baton_server.work.application.services import WorkService
from baton_server.work.application.views import ItemView, StepFacts
from baton_server.work.domain.items import ItemState
from baton_server.work.domain.plans import Plan

BY_HAND: Final = "hand"
BY_CAPABILITY: Final = "capability"
BY_LOAD: Final = "load"
CANDIDATES_SHOWN: Final = 20
NOT_STARTED_ITEMS: Final = frozenset({ItemState.BACKLOG, ItemState.READY, ItemState.BLOCKED})
OPEN_WORK: Final = frozenset({ItemState.READY, ItemState.IN_PROGRESS, ItemState.BLOCKED, ItemState.IN_REVIEW})
"""An agent's own open items, as a load counts them (R59.6): not the backlog."""
NOT_STARTED_STEPS: Final = frozenset({"pending", "blocked"})
NO_WORK: Final = "This plan has no work to assign."


@component
@dataclass(slots=True)
class DistributionDeps:
    plans: PlanService
    plan_work: PlanWorkService
    work: WorkService
    items: WorkItemRepository
    assignments: ItemAssignments
    portfolio: PortfolioApi
    directory: Directory
    journal: Journal
    runs: PlanRuns | None = None
    load: WorkLoad | None = None


@dataclass(slots=True)
class Candidate:
    """A person or one of their agents who may take work, with what a preview counts for them."""

    holder: Holder
    capacity: int
    open: int
    capabilities: frozenset[str]
    person_capacity: int
    person_open: int

    @property
    def free(self) -> int:
        """Capacity minus load; an agent the lower of its own and its person's (H4)."""
        own = self.capacity - self.open
        if self.holder.kind is HolderKind.AGENT:
            return min(own, self.person_capacity - self.person_open)
        return own

    def order(self) -> tuple[int, int, str, str]:
        return (-self.free, self.open, str(self.holder.member_id), str(self.holder.agent_id or ""))


@dataclass(frozen=True, slots=True)
class Away:
    """Someone who may work in the project but is away today: until when, and the capabilities they and their agents
    list, so a unit nobody can take names only who is away with what it needs."""

    until: dt.date | None
    capabilities: frozenset[str]


@dataclass(frozen=True, slots=True)
class Proposal:
    unit: Unit
    offered: bool
    proposed: Holder | None
    why: str
    candidates: tuple[tuple[Holder, int, int, int], ...]
    """(holder, free capacity, open, capacity) in the order R55.3 gives."""


@dataclass(frozen=True, slots=True)
class Preview:
    plan: Plan
    by: tuple[str, ...]
    reassign_not_started: bool
    position: int
    inputs_sha256: str
    proposals: list[Proposal]
    remaining: int
    can_apply: bool
    names: dict[uuid.UUID, str] = field(default_factory=dict[uuid.UUID, str])
    step_facts: dict[uuid.UUID, StepFacts] = field(default_factory=dict[uuid.UUID, StepFacts])
    """What each proposed step's ``WorkUnit`` names beside the step: its run's item, goal and what it waits for."""
    candidates: tuple[Candidate, ...] = ()
    """The people and agents the preview read, in the order it read them: a 412 names whose capacity changed."""

    @property
    def message(self) -> str | None:
        return NO_WORK if not any(p.offered for p in self.proposals) else None


@dataclass(frozen=True, slots=True)
class Applied:
    distribution: uuid.UUID
    views: list[ItemView]
    steps: list[uuid.UUID]
    warnings: tuple[Any, ...]


def parse_by(value: str | None) -> tuple[str, ...]:
    """``hand``, or ``capability``, ``load`` or both (R55.1), in a stable order."""
    parts = tuple(sorted(set((value or BY_LOAD).split(","))))
    if parts == (BY_HAND,) or (parts and set(parts) <= {BY_CAPABILITY, BY_LOAD}):
        return parts
    raise ValidationFailed("by is hand, capability, load or capability,load.", errors=[("/query/by", "unknown")])


def _holder_entry(holder: Holder | None) -> dict[str, str] | None:
    return holder.entry() if holder is not None else None


@service
class DistributionService:
    def __init__(self, deps: DistributionDeps) -> None:
        self._d = deps

    async def _may_apply(self, principal: Principal, plan: Plan) -> bool:
        """The plan's owner, a maintainer or an admin, in person; never someone who only views the project."""
        if channel_of(principal) is Channel.AGENT:
            return False
        role = await self._d.plans.role_on(principal, plan, needed=ProjectRole.VIEWER, scope=Scope.READ)
        if not role.at_least(ProjectRole.CONTRIBUTOR):
            return False
        owner = principal.member_id is not None and principal.member_id == plan.owner_member_id
        return owner or role.at_least(ProjectRole.MAINTAINER) or principal.is_admin()

    async def _candidates(self, principal: Principal, plan: Plan) -> tuple[list[Candidate], dict[uuid.UUID, Away]]:
        """People who may work in the plan's project and are not away today, and their agents; load over the
        projects the previewing person may see (EC-110). The people away today come apart, with what they and
        their agents list."""
        org_id = principal.org_id
        if plan.project_id is None:
            return [], {}
        people = sorted(
            await self._d.portfolio.members_with_role(org_id, plan.project_id, ProjectRole.CONTRIBUTOR), key=str
        )
        facts = await self._d.directory.work_facts(org_id, people)
        seen = await seen_by(self._d.portfolio, principal)
        loads = await self._d.load.load(org_id, people, seen=seen) if self._d.load else {}
        away: dict[uuid.UUID, Away] = {}
        candidates: list[Candidate] = []
        for person in people:
            if person not in facts:
                continue
            fact = facts[person]
            agent_ids = await self._d.directory.agents_of(org_id, person)
            agents = await self._d.directory.agents(org_id, agent_ids)
            if fact.availability.away:
                listed = {*fact.capabilities, *(name for agent in agents.values() for name in agent.capabilities)}
                away[person] = Away(fact.availability.until, frozenset(listed))
                continue
            open_units = loads[person].open if person in loads else 0
            candidates.append(
                Candidate(
                    Holder.person(person),
                    fact.capacity,
                    open_units,
                    frozenset(fact.capabilities),
                    fact.capacity,
                    open_units,
                )
            )
            for agent_id in sorted(agents, key=str):
                agent = agents[agent_id]
                own = await self._d.items.count_matching(
                    org_id,
                    ItemQuery(
                        visible_projects=seen.projects,
                        visible_initiatives=seen.initiatives,
                        assignee_agent_id=agent_id,
                        states=OPEN_WORK,
                    ),
                )
                candidates.append(
                    Candidate(
                        Holder.agent(agent_id, person=person),
                        agent.capacity,
                        own,
                        frozenset(agent.capabilities),
                        fact.capacity,
                        open_units,
                    )
                )
        return candidates, away

    async def _units(self, principal: Principal, plan: Plan, moment: AsOf | None = None) -> list[Unit]:
        """The plan's units in its rank order, now or as of ``moment``."""
        items = await self._d.plan_work.plan_items(principal, plan, moment=moment)
        roles = dict(await self._d.portfolio.roles(principal))
        views = await self._d.work.views(principal, items, roles, moment=moment)
        steps, _ = await self._d.plan_work.plan_steps(principal, plan, moment=moment)
        return order_units(views, steps)

    async def preview(
        self, principal: Principal, ref: str, *, by: tuple[str, ...], reassign_not_started: bool
    ) -> Preview:
        """``previewDistribution``: deterministic, changes and stores nothing (R55.2, R55.3)."""
        plan = await self._d.plans.resolve_plan(principal.org_id, ref)
        await self._d.plans.role_on(principal, plan, needed=ProjectRole.VIEWER, scope=Scope.READ)
        org_id = principal.org_id
        limit = (await self._d.directory.work_limits(org_id)).distribution_units
        units = await self._units(principal, plan)
        shown, remaining = units[:limit], max(0, len(units) - limit)
        candidates, away = await self._candidates(principal, plan)
        names = await self._names(principal, candidates, shown, away)
        proposals = [self._propose(unit, by, reassign_not_started, candidates, names, away) for unit in shown]
        digest = self._digest(shown, candidates, away)
        return Preview(
            plan=plan,
            by=by,
            reassign_not_started=reassign_not_started,
            position=await self._d.journal.head(org_id),
            inputs_sha256=digest,
            proposals=proposals,
            remaining=remaining,
            can_apply=await self._may_apply(principal, plan),
            names=names,
            step_facts=await self._d.plan_work.step_facts(
                principal, [p.unit.step for p in proposals if p.unit.step is not None]
            ),
            candidates=tuple(candidates),
        )

    async def _names(
        self,
        principal: Principal,
        candidates: Sequence[Candidate],
        units: Sequence[Unit],
        away: Mapping[uuid.UUID, Away],
    ) -> dict[uuid.UUID, str]:
        people = {c.holder.member_id for c in candidates if c.holder.member_id is not None} | set(away)
        people |= {
            view.lock.holder_member_id for unit in units if unit.item is not None for view in [unit.item] if view.lock
        }
        found = await self._d.directory.members(principal.org_id, people)
        return {member: summary.display_name for member, summary in found.items()}

    def _propose(
        self,
        unit: Unit,
        by: tuple[str, ...],
        reassign: bool,
        candidates: list[Candidate],
        names: Mapping[uuid.UUID, str],
        away: Mapping[uuid.UUID, Away],
    ) -> Proposal:
        reason = self._not_offered(unit, reassign, names)
        capability = _capability(unit)
        eligible = [c for c in candidates if self._eligible(c, by, capability)]
        ordered = sorted(eligible, key=Candidate.order)
        shown = tuple((c.holder, c.free, c.open, c.capacity) for c in ordered[:CANDIDATES_SHOWN])
        if reason is not None:
            return Proposal(unit, False, None, reason, shown)
        if by == (BY_HAND,):
            return Proposal(unit, True, None, "Pick who takes it.", shown)
        chosen = next((c for c in ordered if c.free > 0), None)
        if chosen is None:
            needed = capability if BY_CAPABILITY in by else None
            return Proposal(unit, True, None, self._nobody(needed, names, away), shown)
        chosen.open += 1
        for other in candidates:
            if other.holder.member_id == chosen.holder.member_id:
                other.person_open += 1
                if other.holder.kind is HolderKind.PERSON:
                    other.open = other.person_open
        free = chosen.free + 1
        why = (
            f"has {capability}; free capacity {free}" if capability and BY_CAPABILITY in by else f"free capacity {free}"
        )
        return Proposal(unit, True, chosen.holder, why, shown)

    @staticmethod
    def _eligible(candidate: Candidate, by: tuple[str, ...], capability: str | None) -> bool:
        if BY_CAPABILITY not in by:
            return True
        if capability is None:
            return candidate.holder.kind is HolderKind.PERSON
        return capability in candidate.capabilities

    @staticmethod
    def _not_offered(unit: Unit, reassign: bool, names: Mapping[uuid.UUID, str]) -> str | None:
        """Why the preview leaves a unit alone, in fixed words (R55.2)."""
        if unit.item is not None:
            item = unit.item.item
            if unit.item.lock is not None:
                holder = names.get(unit.item.lock.holder_member_id, "Someone")
                return f"{holder} is working on it."
            if item.state not in NOT_STARTED_ITEMS:
                return f"It is {item.state.value.replace('_', ' ')}."
        elif unit.step is not None and unit.step.state not in NOT_STARTED_STEPS:
            return f"It is {unit.step.state.replace('_', ' ')}."
        if unit.responsible is not None and not reassign:
            return "It is assigned; reassign not started work to change it."
        return None

    @staticmethod
    def _nobody(capability: str | None, names: Mapping[uuid.UUID, str], away: Mapping[uuid.UUID, Away]) -> str:
        """Why nobody is proposed, in fixed words: by capability, who is away with it (they or one of their agents
        list it), the first by member id with the day they are back; else that nobody has free capacity."""
        if capability is None:
            return "No one available has free capacity."
        absent = [
            f"{names[member]} is away until {gone.until.strftime('%b')} {gone.until.day}."
            for member, gone in away.items()
            if member in names and gone.until is not None and capability in gone.capabilities
        ]
        lead = f"No one with {capability} has free capacity"
        return f"{lead}: {absent[0]}" if absent else f"{lead}."

    @staticmethod
    def _digest(units: Sequence[Unit], candidates: Sequence[Candidate], away: Mapping[uuid.UUID, Away]) -> str:
        """SHA-256 of the RFC 8785 form of every input the preview read."""
        body = {
            "units": [
                {
                    "unit": str(unit.id),
                    "state": unit.state,
                    "responsible": _holder_entry(unit.responsible),
                    "version": unit.item.item.version
                    if unit.item is not None
                    else (unit.step.version if unit.step else 0),
                    "locked": unit.item is not None and unit.item.lock is not None,
                }
                for unit in units
            ],
            "candidates": [
                {
                    "holder": c.holder.entry(),
                    "capacity": c.capacity,
                    "open": c.open,
                    "person_capacity": c.person_capacity,
                    "person_open": c.person_open,
                    "capabilities": sorted(c.capabilities),
                }
                for c in candidates
            ],
            "away": sorted(str(member) for member in away),
        }
        return hashlib.sha256(canonical_json(body)).hexdigest()

    # -- apply ---------------------------------------------------------------------------------------------------

    async def _differences(
        self, principal: Principal, plan: Plan, fresh: Preview, basis_position: int | None
    ) -> list[str]:
        """The differences of a 412, read in a ``REPEATABLE READ READ ONLY`` unit of their own (ADR 0036): a read as
        of the preview's position cannot run in the apply's ``READ COMMITTED`` unit, which nothing has written to."""
        if basis_position is not None and is_transaction_active():
            snapshot = TransactionTemplate(
                propagation=Propagation.REQUIRES_NEW, isolation=Isolation.REPEATABLE_READ, read_only=True
            )
            return await snapshot.execute(self._read_differences, principal, plan, fresh, basis_position)
        return await self._read_differences(principal, plan, fresh, basis_position)

    async def _read_differences(
        self, principal: Principal, plan: Plan, fresh: Preview, basis_position: int | None
    ) -> list[str]:
        """Each unit that changed since the preview, read as of the preview's position, then each person or agent
        whose capacity changed since; when nothing reads apart (or the past cannot be read), what changed is the
        people, their load or away periods."""
        found: list[str] = []
        if basis_position is not None:
            limit = (await self._d.directory.work_limits(principal.org_id)).distribution_units
            try:
                moment = await self._d.journal.resolve_as_of(principal.org_id, basis_position)
                then = (await self._units(principal, plan, moment))[:limit]
            except DomainError as refused:
                if refused.status not in (404, 422):
                    raise
                moment, then = None, None  # the position is past retention, or the past is not kept: name no unit
            if moment is not None and then is not None:
                found = differences(unit_inputs(then, locks=False), unit_inputs([p.unit for p in fresh.proposals]))
                found += await self._capacity_changes(principal, fresh, moment)
        return found or [PEOPLE_CHANGED]

    async def _capacity_changes(self, principal: Principal, fresh: Preview, moment: AsOf) -> list[str]:
        """One difference per candidate of the fresh preview whose capacity was another at ``moment``, in the
        candidates' order, in fixed words: "Ana Ruiz: capacity 3 → 2" for a person, "Ana Ruiz · Claude Cowork agent:
        capacity 4 → 1" for an agent, by its label or else its host. Who did not exist then is not named here."""
        org_id = principal.org_id
        people = sorted({c.holder.member_id for c in fresh.candidates if c.holder.member_id is not None}, key=str)
        then = await self._d.directory.capacities_as_of(org_id, people, moment=moment)
        agent_ids = [c.holder.agent_id for c in fresh.candidates if c.holder.agent_id is not None]
        agents = await self._d.directory.agents(org_id, agent_ids)
        found: list[str] = []
        for candidate in fresh.candidates:
            holder = candidate.holder
            key = holder.agent_id or holder.member_id
            if key is None or key not in then or then[key] == candidate.capacity:
                continue
            person = sanitize_inline(fresh.names.get(holder.member_id, "") if holder.member_id else "")
            who = person
            if holder.agent_id is not None:
                agent = agents.get(holder.agent_id)
                host = (agent.label or agent.host_kind) if agent is not None else "an"
                who = f"{person} · {sanitize_inline(host)} agent"
            found.append(f"{who}: capacity {then[key]} → {candidate.capacity}")
        return found

    async def apply(
        self,
        principal: Principal,
        ref: str,
        *,
        by: tuple[str, ...],
        reassign_not_started: bool,
        inputs_sha256: str,
        changes: Sequence[tuple[str, AssigneeSpec]],
        reason: str,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
        basis_position: int | None = None,
    ) -> Applied:
        """``applyDistribution``: exactly what the preview showed, as one change set, or 412 with a fresh preview
        and each difference against the units as the preview read them at ``basis_position``."""
        channel = channel_of(principal, confirmed_tool=confirmed_tool, session_is_own_chat=session_is_own_chat)
        plan = await self._d.plans.resolve_plan(principal.org_id, ref)
        await self._d.plans.require_visible(principal, plan)  # a hidden plan is unknown, to an agent too (R1.5)
        if channel is Channel.AGENT:
            refused = PersonRequired(
                "Applying a distribution needs the person; preview it here and apply it from the console.",
                console_path=f"/plans/{plan.human_id}",
                command=f'baton plan distribute {plan.human_id} --apply --reason "…"',
            )
            refused.extensions["fresh"] = await self.preview(
                principal, ref, by=by, reassign_not_started=reassign_not_started
            )  # the agent shows its person what they would apply (R55.6)
            raise refused
        await self._d.plans.role_on(principal, plan, needed=ProjectRole.CONTRIBUTOR, scope=Scope.WORK)
        if channel is Channel.PERSON and not await self._may_apply(principal, plan):
            raise Forbidden("The plan's owner, a maintainer or an admin applies a distribution.")
        text = reason.strip()
        if not 10 <= len(text) <= 500:
            raise ValidationFailed(
                "Applying a distribution needs a reason of 10 to 500 characters.",
                errors=[("/reason", "10 to 500 characters")],
                slug=ProblemType.REASON_REQUIRED,
            )
        fresh = await self.preview(principal, ref, by=by, reassign_not_started=reassign_not_started)
        if fresh.inputs_sha256 != inputs_sha256:
            stale = StaleVersion(fresh.position)
            stale.extensions["fresh"] = fresh
            stale.extensions["differences"] = await self._differences(principal, plan, fresh, basis_position)
            raise stale
        offered = {_unit_key(p.unit): p for p in fresh.proposals if p.offered}
        distribution = uuid7()
        why = await self._d.plans.text(principal, "reason", text)
        views: list[ItemView] = []
        steps: list[uuid.UUID] = []
        warnings: list[Any] = []
        told: list[tuple[str, Assignment]] = []
        roles = dict(await self._d.portfolio.roles(principal))
        for unit_key, spec in changes:
            proposal = offered.get(unit_key)
            if proposal is None:
                raise ValidationFailed("The preview did not offer this unit.", errors=[("/changes", unit_key)])
            unit = proposal.unit
            if unit.item is not None:
                item = unit.item.item
                assignment = await self._d.assignments.decide(
                    principal,
                    item,
                    RoleChange(responsible=spec, reason=text, via=Via.DISTRIBUTION),
                    confirmed_tool=confirmed_tool,
                    session_is_own_chat=session_is_own_chat,
                )
                role = roles.get(item.project_id, ProjectRole.VIEWER) if item.project_id else ProjectRole.VIEWER
                view = await self._d.work.apply_assignment(
                    principal, item, role, assignment, distribution=distribution, tell=False
                )
                views.append(view)
                told.append((item.human_id, assignment))
                warnings += list(assignment.warnings)
            elif unit.step is not None and self._d.runs is not None:
                holder = (await self._d.assignments.holders(principal.org_id, [spec]))[spec]
                step_assignment = await self._d.runs.assign_step_for_distribution(
                    principal,
                    unit.step.run_id,
                    unit.step.step_id,
                    holder,
                    reason=why,
                    distribution_id=distribution,
                    confirmed_tool=confirmed_tool,
                    session_is_own_chat=session_is_own_chat,
                    tell=False,
                )
                steps.append(unit.step.step_id)
                told.append((encode("stp", unit.step.step_id), step_assignment))
                warnings += list(step_assignment.warnings)
        payload = {
            "distribution": str(distribution),
            "by": list(by),
            "reassign_not_started": reassign_not_started,
            "units": len(views) + len(steps),
            "basis_position": fresh.position,
            "inputs_sha256": inputs_sha256,
        }
        await self._d.plans.record(
            principal, plan, [DomainEvent("distribution.applied", "plan", plan.id, payload, (why,))]
        )
        await self._d.work.tell_distribution(
            principal, plan=plan.human_id, project_id=plan.project_id, changes=told, reason=text
        )
        return Applied(distribution, views, steps, tuple(warnings))


PEOPLE_CHANGED: Final = (
    "The work's locks, the people who may take it, their capacity, load or away periods changed since the preview."
)


@dataclass(frozen=True, slots=True)
class UnitInput:
    """What the preview read of one unit, for the differences of a 412; ``locked`` is None when the read cannot
    know it (a past read shows no lock)."""

    state: str
    responsible: Mapping[str, str] | None
    version: int
    locked: bool | None


def unit_inputs(units: Sequence[Unit], *, locks: bool = True) -> dict[str, UnitInput]:
    return {
        _unit_key(unit): UnitInput(
            unit.state,
            _holder_entry(unit.responsible),
            unit.item.item.version if unit.item is not None else (unit.step.version if unit.step else 0),
            (unit.item is not None and unit.item.lock is not None) if locks else None,
        )
        for unit in units
    }


def differences(before: Mapping[str, UnitInput], after: Mapping[str, UnitInput]) -> list[str]:
    """Each unit that changed between the preview's read and now, in fixed words (``Problem.differences``), in
    the units' key order: work added to or gone from the plan, a new state, another responsible, a lock taken or
    gone, and any other change of the unit."""
    found: list[str] = []
    for key in sorted(after.keys() | before.keys()):
        label = key.split(":", 1)[1]
        old, new = before.get(key), after.get(key)
        if old is None:
            found.append(f"{label} was added to the plan.")
            continue
        if new is None:
            found.append(f"{label} left the plan.")
            continue
        changed: list[str] = []
        if old.state != new.state:
            changed.append(f"{label} moved from {old.state.replace('_', ' ')} to {new.state.replace('_', ' ')}.")
        if old.responsible != new.responsible:
            changed.append(f"{label} has another responsible.")
        if old.locked is not None and new.locked is not None and old.locked != new.locked:
            changed.append(f"{label} was {'locked' if new.locked else 'unlocked'}.")
        if not changed and old.version != new.version:
            changed.append(f"{label} changed.")
        found += changed
    return found


def _capability(unit: Unit) -> str | None:
    if unit.item is not None:
        return unit.item.item.capability
    return unit.step.kind_of_work if unit.step is not None else None


def _unit_key(unit: Unit) -> str:
    if unit.item is not None:
        return f"item:{unit.item.item.human_id}"
    return f"step:{encode('stp', unit.id)}"


def unit_key(unit: Unit) -> str:
    return _unit_key(unit)
