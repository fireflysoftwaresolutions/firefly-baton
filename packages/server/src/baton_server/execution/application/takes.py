"""Taking a run step (``takeStep``, R56; contracts/openapi.yaml) as items are taken.

The assignment rule decides (``Via.TAKE``, or ``Via.TEAM_TAKE`` for a team's step): a member takes for themselves, an
agent for itself or its person. Taken at once is a step assigned to a team of the taker's person, or an unassigned
open step of a run in no plan or in a plan open to take (R56.1). Otherwise a take request goes to the first of the
step's accountable, the plan's owner and the project's maintainers (member id order) who may work in the project and
is not away today, within the organization's limits (R56.3, R56.7). A step a live session runs is work in progress:
409 ``work-in-progress`` naming the session (R54.7). When the decider accepts, the requester becomes responsible
through the rule in the answer's unit, ``step.assigned`` naming the request (R56.4).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from pyfly.container import service
from pyfly.context.events import app_event_listener

from baton_protocol.ids import decode, encode
from baton_server.execution.application.assignments import AssigneeSpec, RoleChange, StepAssignments
from baton_server.execution.application.ports import PlanTakeFacts, ProjectResolver, TakeGateway, TakeRequest
from baton_server.execution.application.runs import RunService
from baton_server.execution.domain.work import ProgressRun, Step
from baton_server.inbox.domain.events import (
    Decider,
    DeciderBasis,
    PassedOver,
    TakeAccepted,
    TakeFor,
    choose_decider,
)
from baton_server.shared.kernel.assignment import (
    Actor,
    Assignment,
    ChangeWarning,
    HolderKind,
    Via,
    require_take_limits,
)
from baton_server.shared.kernel.errors import NotFound, PersonRequired, ValidationFailed, WorkInProgress
from baton_server.shared.kernel.principal import Principal, ProjectRole
from baton_server.shared.kernel.versions import require_version

STEP_UNIT: Final = "step:"
TAKEN_BY_OTHER: Final = "taken_by_other"


def step_unit(step_id: uuid.UUID) -> str:
    """The unit a take request names for a run step: ``step:<stp_ id>``."""
    return f"{STEP_UNIT}{encode('stp', step_id)}"


@dataclass(frozen=True, slots=True)
class StepTakeOutcome:
    """``takeStep``'s answer: the step as it stands, and the take request when one opened (with its decider)."""

    run: ProgressRun
    step: Step
    plan: PlanTakeFacts | None
    request: TakeRequest | None
    decider: uuid.UUID | None
    passed_over: tuple[PassedOver, ...]
    warnings: tuple[ChangeWarning, ...]
    take_requests_open: int

    @property
    def taken(self) -> bool:
        return self.request is None


@service
class StepTakes:
    def __init__(
        self,
        runs: RunService,
        assignments: StepAssignments,
        projects: ProjectResolver,
        takes: TakeGateway,
    ) -> None:
        self._runs = runs
        self._assignments = assignments
        self._projects = projects
        self._takes = takes

    async def take(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        *,
        for_person: bool,
        note: str | None,
        based_on: int | None,
    ) -> StepTakeOutcome:
        """``takeStep``: taken at once what R56.1 allows, else a take request to the decider baton chooses (R56.3)."""
        run = await self._runs.writable_run(principal, run_id)
        step = run.step(step_id)
        project_id = run.project_id
        if project_id is None:
            raise ValidationFailed("Only work of a project can be taken.", errors=[("/step", "no project")])
        if principal.member_id is None:
            raise ValidationFailed("A member, or an agent for its member, takes work.", errors=[("", "no member")])
        await self._projects.require_contributor(principal, project_id)
        if step.state.closed:
            raise ValidationFailed("The step is closed; reopen it first.", errors=[("/step", "closed")])
        if based_on is not None:
            require_version(step.version, based_on)
        plan = await self._takes.plan_facts(principal.org_id, run.plan_id) if run.plan_id is not None else None
        if plan is not None and plan.superseded:
            raise ValidationFailed("The step's plan is superseded.", errors=[("/step", "plan superseded")])
        for_agent = principal.agent_id is not None and not for_person
        taker = (
            AssigneeSpec(agent_id=principal.agent_id)
            if for_agent and principal.agent_id is not None
            else AssigneeSpec(member_id=principal.member_id)
        )
        unit = await self._assignments.unit(principal.org_id, run, step, plan=plan)
        actor = await self._assignments.actor(principal, project_id)
        if unit.running_session is not None and unit.running_session != principal.session_id:
            raise WorkInProgress(
                "A live session runs this step: its holder hands it over, or it ends first.",
                session=unit.running_session_ref,
            )
        current = step.responsible
        team_take = current is not None and current.kind is HolderKind.TEAM and current.team_id in actor.team_ids
        if team_take or unit.takeable or (current is not None and current.of_person(principal.member_id)):
            via = Via.TEAM_TAKE if team_take else Via.TAKE
            change = RoleChange(responsible=taker, via=via)
            assignment = await self._assignments.decide(principal, run, step, change, plan=plan)
            await self._runs.apply_take(principal, run, step, assignment)
            if assignment.responsible_changed:
                await self._takes.withdraw_takes(principal.org_id, step_unit(step.id), reason=TAKEN_BY_OTHER)
            return await self._outcome(run, step, plan, assignment=assignment)
        if actor.is_agent and current is not None and current.kind is not HolderKind.TEAM:
            raise PersonRequired(
                "This work is assigned to someone else; your person asks to take it.",
                console_path=unit.how.console_path,
                command=f"baton work take {encode('stp', step.id)}",
            )
        request, decider = await self._ask(
            principal,
            run,
            step,
            actor,
            plan,
            member=principal.member_id,
            project_id=project_id,
            for_agent=for_agent,
            note=note,
        )
        return await self._outcome(run, step, plan, request=request, decider=decider)

    async def _ask(
        self,
        principal: Principal,
        run: ProgressRun,
        step: Step,
        actor: Actor,
        plan: PlanTakeFacts | None,
        *,
        member: uuid.UUID,
        project_id: uuid.UUID,
        for_agent: bool,
        note: str | None,
    ) -> tuple[TakeRequest, Decider]:
        """Open a take request to the decider of the step's chain, within the limits (R56.3, R56.7)."""
        org_id = principal.org_id
        unit = step_unit(step.id)
        mine = [
            request.id
            for request in await self._takes.open_takes(org_id, unit)
            if request.from_member_id == member and request.from_agent_id == principal.agent_id
        ]
        in_project = await self._takes.open_takes_of(org_id, project_id, member, principal.agent_id)
        limits = await self._takes.work_limits(org_id)
        require_take_limits(actor, open_for_unit=mine, open_in_project=in_project, limits=limits)
        decider = await self._decider(org_id, project_id, run, step, plan, requester=member)
        if decider is None:
            raise ValidationFailed(
                "Nobody can decide this take request now: no maintainer of the project is available.",
                errors=[("/step", "no decider")],
            )
        request = await self._takes.open_take(
            principal,
            unit=unit,
            title=step.name,
            project_id=project_id,
            decider=decider,
            take_for=TakeFor.AGENT if for_agent else TakeFor.PERSON,
            note=note,
        )
        return request, decider

    async def _decider(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        run: ProgressRun,
        step: Step,
        plan: PlanTakeFacts | None,
        *,
        requester: uuid.UUID,
    ) -> Decider | None:
        """The first of the step's accountable, the plan's owner and the project's maintainers (member id order) who
        may work in the project and is not away today; the requester never decides their own request (R56.3)."""
        chain: list[tuple[DeciderBasis, uuid.UUID]] = [(DeciderBasis.ACCOUNTABLE, run.accountable_of(step))]
        if plan is not None and plan.owner_member_id is not None:
            chain.append((DeciderBasis.PLAN_OWNER, plan.owner_member_id))
        maintainers = await self._projects.members_with_role(org_id, project_id, ProjectRole.MAINTAINER)
        chain += [(DeciderBasis.MAINTAINER, member) for member in sorted(maintainers, key=str)]
        people = {member for _, member in chain}
        with_role = await self._projects.members_with_role(org_id, project_id, ProjectRole.CONTRIBUTOR, among=people)
        facts = await self._takes.availability(org_id, people)
        away = {member: fact.availability.until for member, fact in facts.items() if fact.availability.away}
        return choose_decider(chain, away=away, with_role=with_role, requester=requester)

    async def _outcome(
        self,
        run: ProgressRun,
        step: Step,
        plan: PlanTakeFacts | None,
        *,
        assignment: Assignment | None = None,
        request: TakeRequest | None = None,
        decider: Decider | None = None,
    ) -> StepTakeOutcome:
        open_takes = await self._takes.open_takes(run.org_id, step_unit(step.id))
        return StepTakeOutcome(
            run=run,
            step=step,
            plan=plan,
            request=request,
            decider=decider.member_id if decider is not None else None,
            passed_over=decider.passed_over if decider is not None else (),
            warnings=tuple(assignment.warnings) if assignment is not None else (),
            take_requests_open=len(open_takes),
        )

    async def request_bodies(self, org_id: uuid.UUID, requests: Sequence[TakeRequest]) -> list[dict[str, object]]:
        return await self._takes.request_bodies(org_id, requests)

    @app_event_listener
    async def on_take_accepted(self, fact: TakeAccepted) -> None:
        """A decider accepted a take request of a run step: the requester becomes responsible through the rule in
        the answer's unit, ``step.assigned`` naming the request (R56.4); a refusal undoes the answer."""
        if not fact.unit.startswith(STEP_UNIT):
            return
        step_id = decode(fact.unit.removeprefix(STEP_UNIT), "stp")
        principal = fact.decider_principal
        run = await self._runs.run_of_step(principal, step_id)
        if run is None:
            raise NotFound("step")
        step = run.step(step_id)
        requester = fact.requester
        if requester.member_id is None:
            raise ValidationFailed("A take request names its requester.", errors=[("/request", "no requester")])
        spec = (
            AssigneeSpec(agent_id=requester.agent_id)
            if fact.take_for == TakeFor.AGENT.value and requester.agent_id is not None
            else AssigneeSpec(member_id=requester.member_id)
        )
        plan = await self._takes.plan_facts(run.org_id, run.plan_id) if run.plan_id is not None else None
        assignment = await self._assignments.decide(
            principal,
            run,
            step,
            RoleChange(responsible=spec, via=Via.TAKE),
            confirmed_tool=fact.confirmed_tool,
            session_is_own_chat=fact.session_is_own_chat,
            plan=plan,
        )
        await self._runs.apply_take(principal, run, step, assignment, request=fact.request_id)
