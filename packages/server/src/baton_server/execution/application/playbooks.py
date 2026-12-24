"""Playbook runs (ADR 0034, ADR 0037): starting a run pinned to a playbook version, the checkpoints of its running
steps, resuming a step its session's end left unverified, and the facts of a step's approvals the inbox reads.

A playbook is a procedure for any kind of work: a market study, a document review, a data analysis, a code change.
Starting one creates a progress run with one step per playbook step and gives each to who the start names, else to an
agent of the starter's with the step's capability, else to any agent in the project with it (the starter's own
first), else leaves it unassigned and says so (R45.2). Every method runs in its handler's unit of work.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from pyfly.container import Provider, component, service

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.execution.application.assignments import AssigneeSpec, RoleChange, StepAssignments
from baton_server.execution.application.ports import (
    CheckpointRepository,
    CoordinationGateway,
    DecisionRepository,
    IdentityGateway,
    InboxGateway,
    ItemDirectory,
    LedgerGateway,
    PlaybookRegistry,
    ProjectResolver,
    RunRepository,
    RunWork,
    SessionStepRuns,
    SessionStepStops,
)
from baton_server.execution.application.procedures import Procedures
from baton_server.execution.application.runs import ASSIGNED_TO_YOU, NOTE_LIMIT, RunService
from baton_server.execution.application.sessions import SessionService
from baton_server.execution.application.views import RunDetail, StepDetail
from baton_server.execution.domain.procedures import (
    REQUESTER,
    TEXT_LIMITS,
    Procedure,
    StepDefinition,
    StepFacts,
    approvals_missing,
    input_values,
    landings,
    needs_of,
    without_approvers,
)
from baton_server.execution.domain.sessions import Session
from baton_server.execution.domain.work import (
    CHECKPOINT_RECORDS,
    CheckpointCause,
    PinnedProcedure,
    ProgressRun,
    RunInput,
    RunMode,
    Step,
    StepCheckpoint,
    StepState,
)
from baton_server.inbox.application.api import RoleApprovals, StepApprovalFacts, StepApprovalState
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.assignment import Actor, Channel, HolderKind, channel_of, may_work_on
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, PersonRequired, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.shared.kernel.versions import require_version

CONTRIBUTOR: Final = "contributor"
MAINTAINER: Final = "maintainer"
STEP_LEFT_RUNNING: Final = "step_left_running"


@dataclass(frozen=True, slots=True)
class PlaybookStart:
    """``startPlaybookRun``'s request, with its ids decoded (openapi ``PlaybookStart``)."""

    namespace: str
    name: str
    project_id: uuid.UUID
    version: int | None = None
    session_id: uuid.UUID | None = None
    item: str | None = None
    title: str | None = None
    plan: str | None = None
    mode: RunMode = RunMode.AUTO
    inputs: Mapping[str, Any] = field(default_factory=dict[str, Any])
    assignments: Mapping[str, AssigneeSpec] = field(default_factory=dict[str, AssigneeSpec])
    skip: tuple[str, ...] = ()
    reason: str | None = None


def _label(step: Step) -> str:
    return f"{step.number}. {step.name}"


@service
class PlaybookRuns:
    def __init__(
        self,
        runs: RunService,
        sessions: SessionService,
        run_rows: RunRepository,
        decisions: DecisionRepository,
        registry: PlaybookRegistry,
        procedures: Procedures,
        assignments: StepAssignments,
        identity: IdentityGateway,
        projects: ProjectResolver,
        items: ItemDirectory,
        ledger: LedgerGateway,
        coordination: CoordinationGateway,
        inbox: InboxGateway,
        journal: Journal,
        clock: DatabaseClock,
        run_work: RunWork,
        checkpoints: CheckpointRepository | None = None,
        step_runs: SessionStepRuns | None = None,
    ) -> None:
        self._step_runs = step_runs
        self._run_work = run_work
        self._runs = runs
        self._sessions = sessions
        self._run_rows = run_rows
        self._decisions = decisions
        self._registry = registry
        self._procedures = procedures
        self._assignments = assignments
        self._identity = identity
        self._projects = projects
        self._items = items
        self._ledger = ledger
        self._coordination = coordination
        self._inbox = inbox
        self._journal = journal
        self._clock = clock
        self._checkpoints = checkpoints

    async def _record(
        self, org_id: uuid.UUID, attribution: Attribution, project_id: uuid.UUID | None, events: Sequence[EntryDraft]
    ) -> None:
        if events:
            chain = ChainRef.project(project_id) if project_id else ChainRef.organization(org_id)
            await self._journal.record(org_id, chain, events, attribution, project_id=project_id)

    def _require_checkpoints(self) -> CheckpointRepository:
        if self._checkpoints is None:
            raise RuntimeError("execution was built without its step checkpoints")
        return self._checkpoints

    # -- startPlaybookRun --------------------------------------------------------------------------------------------

    async def start(self, principal: Principal, start: PlaybookStart) -> ProgressRun:
        """A contributor of the project starts the playbook in their session: one run pinned to the version (D114),
        at most one live run per session, every step routed (R45.2). From a session of another project than the
        run's, 409 ``run-in-another-project`` once the caller proved it sees the project, before anything is stored:
        no step of that run could start from its own session (D646). The console's sign-in session works in no
        project, so the console starts a run in any project it contributes to (D654). Without ``item``, ``title``
        creates the item the run serves from the playbook's item type, and ``plan`` starts the run, and that new
        item, in the plan; a run of an existing item takes no ``plan`` and belongs to the item's plan, so its steps
        answer to that plan's default accountable (R28.11)."""
        session_id = start.session_id or principal.session_id
        if session_id is None:
            raise ValidationFailed(
                "Name the session, or call with its session token.", slug=ProblemType.SESSION_REQUIRED
            )
        owner = await self._sessions.acting(principal, session_id)
        if principal.member_id is None:
            raise Forbidden("A run belongs to a member.")
        await self._projects.require_contributor(principal, start.project_id)
        await self._sessions.require_run_project_id(principal, start.project_id, owner)
        if await self._run_rows.live_of_session(principal.org_id, owner.id) is not None:
            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED,
                "This session already has a live run; end or carry it first.",
                extensions={"allowed_transitions": ["end", "carry"]},
            )
        if start.plan is not None and start.item is not None:
            raise ValidationFailed(
                "A run of an existing item starts without plan; add the item to the plan instead.",
                errors=[("/plan", "for a run without an item")],
            )
        procedure = await self._registry.to_start(
            principal.org_id, namespace=start.namespace, name=start.name, version=start.version
        )
        new_item_type = procedure.item_type if start.item is None and start.title is not None else None
        if start.item is None and start.title is not None and new_item_type is None:
            raise ValidationFailed(
                "This playbook serves any kind of item: create the item first and name it in item.",
                errors=[("/title", "the playbook names no item type")],
            )
        for key in start.assignments:
            if procedure.step(key) is None:
                raise ValidationFailed(
                    "Assign the playbook's steps by their keys.", errors=[(f"/assignments/{key}", "unknown step")]
                )
        item_id = await self._item_id(principal, start.item)
        inputs = await self._inputs(principal, procedure, start.inputs)
        plan_id = (
            await self._run_work.admit_run(principal, start.plan, start.project_id)
            if start.plan is not None
            else await self._item_plan(principal.org_id, item_id)
        )
        steps = procedure.plan(skip=start.skip)
        now = await self._clock.now()
        goal = await self._journal.store_text(
            principal.org_id,
            "goal",
            start.title or procedure.title or procedure.name,
            author_member_id=principal.member_id,
            limit=2000,
        )
        draft = ProgressRun(
            org_id=principal.org_id,
            id=uuid7(),
            session_id=owner.id,
            owner_member_id=principal.member_id,
            goal=goal,
            started_at=now,
            project_id=start.project_id,
            mode=start.mode,
        )
        # The routes are decided in the run's own session, which the caller just proved it owns: an agent that names
        # its session instead of holding the session's token (as at /mcp) routes the steps of its own run (R28.12).
        in_session = principal if principal.session_id == owner.id else replace(principal, session_id=owner.id)
        unassigned = await self._route(in_session, draft, procedure, steps, start.assignments)
        calibration = await self._runs.calibration(
            principal, project_id=start.project_id, kind_of_work=procedure.name or None, estimate=None
        )
        default_accountable = await self._runs.plan_default_accountable(principal.org_id, plan_id, start.project_id)
        if new_item_type is not None and start.title is not None:
            item_id = await self._run_work.create_item(
                principal, project_id=start.project_id, item_type=new_item_type, title=start.title, plan=start.plan
            )
        run, events = ProgressRun.start(
            org_id=principal.org_id,
            run_id=draft.id,
            session_id=owner.id,
            owner_member_id=principal.member_id,
            goal=goal,
            now=now,
            project_id=start.project_id,
            mode=start.mode,
            kind_of_work=procedure.name or None,
            steps=steps,
            calibration_ratio=calibration.median_ratio,
            playbook=PinnedProcedure(
                procedure.ref,
                procedure.digest,
                item_id=item_id,
                plan_id=plan_id,
                inputs=inputs,
                unassigned_steps=tuple(unassigned),
            ),
            default_accountable=default_accountable,
        )
        events += await self._skip_at_start(principal, run, start)
        await self._run_rows.add(run)
        await self._record(principal.org_id, principal.attribution(), run.project_id, events)
        await self._tell_assignees(principal, run)
        return run

    async def _item_plan(self, org_id: uuid.UUID, item_id: uuid.UUID | None) -> uuid.UUID | None:
        """The plan a run of an existing item belongs to: the item's own, which its managers chose when they added
        the item, so the start needs no right of theirs; none for an item in no plan or in a superseded one, which
        takes no more work."""
        if item_id is None:
            return None
        plan_id = (await self._items.item_plans(org_id, [item_id])).get(item_id)
        if plan_id is None:
            return None
        plan = await self._items.plan_facts(org_id, plan_id)
        return plan_id if plan is not None and not plan.superseded else None

    async def _item_id(self, principal: Principal, item: str | None) -> uuid.UUID | None:
        if item is None:
            return None
        found = (await self._items.item_ids(principal.org_id, [item])).get(item)
        if found is None:
            raise NotFound("item")
        return found

    async def _inputs(
        self, principal: Principal, procedure: Procedure, given: Mapping[str, Any]
    ) -> tuple[RunInput, ...]:
        """Free text is stored as text the run references; ids, dates and numbers are kept as they are."""
        kept: list[RunInput] = []
        for definition, value in input_values(procedure, given):
            limit = TEXT_LIMITS.get(definition.value_kind)
            if limit is not None:
                text = await self._journal.store_text(
                    principal.org_id, "input", str(value), author_member_id=principal.member_id, limit=limit
                )
                kept.append(RunInput(definition.name, definition.value_kind, text=text))
            else:
                kept.append(RunInput(definition.name, definition.value_kind, value=value))
        return tuple(kept)

    async def _skip_at_start(self, principal: Principal, run: ProgressRun, start: PlaybookStart) -> list[EntryDraft]:
        if not start.skip:
            return []
        reason = await self._journal.store_text(
            principal.org_id,
            "reason",
            start.reason or "Skipped when the playbook started.",
            author_member_id=principal.member_id,
            limit=NOTE_LIMIT,
        )
        events: list[EntryDraft] = []
        now = await self._clock.now()
        for step in run.steps:
            if step.definition_key in start.skip:
                events += run.transition_step(step.id, "skip", now=now, reason=reason)
        return events

    async def _route(
        self,
        principal: Principal,
        draft: ProgressRun,
        procedure: Procedure,
        steps: Sequence[Step],
        named: Mapping[str, AssigneeSpec],
    ) -> list[str]:
        """Who each step goes to (R45.2), through the assignment rule (R46.2: an agent without the step's capability
        is 422 ``capability-missing``); answers the keys of the capability steps nobody could take."""
        starter = principal.member_id
        assert starter is not None  # noqa: S101 - start() requires the member
        agents = await self._capable_agents(principal.org_id, draft.project_id, starter)
        role = await self._projects.role_of(principal, draft.project_id) if draft.project_id is not None else None
        unassigned: list[str] = []
        for step in steps:
            definition = procedure.step(step.definition_key)
            assert definition is not None  # noqa: S101 - planned from this procedure
            spec = named.get(definition.key)
            if spec is None:
                spec = self._routed(definition, agents, starter, role)
            if spec is None:
                if definition.performer.capability is not None:
                    unassigned.append(definition.key)
                continue
            assignment = await self._assignments.decide(principal, draft, step, RoleChange(responsible=spec))
            step.hold(assignment.responsible)
        return unassigned

    @staticmethod
    def _routed(
        definition: StepDefinition,
        agents: Sequence[tuple[uuid.UUID, frozenset[str]]],
        starter: uuid.UUID,
        role: ProjectRole | None,
    ) -> AssigneeSpec | None:
        capability = definition.performer.capability
        if capability is not None:
            agent = next((agent_id for agent_id, capabilities in agents if capability in capabilities), None)
            return AssigneeSpec(agent_id=agent) if agent is not None else None
        wanted = definition.performer.role
        if wanted in (REQUESTER, CONTRIBUTOR) or (wanted == MAINTAINER and role is ProjectRole.MAINTAINER):
            return AssigneeSpec(member_id=starter)
        return None

    async def _capable_agents(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, starter: uuid.UUID
    ) -> list[tuple[uuid.UUID, frozenset[str]]]:
        """The agents a step may go to, in routing order: the starter's own, then those of the project's other
        contributors, each by member then agent id, with their capabilities."""
        own = sorted(await self._identity.agents_of(org_id, starter), key=str)
        others: list[uuid.UUID] = []
        if project_id is not None:
            members = await self._projects.members_with_role(org_id, project_id, ProjectRole.CONTRIBUTOR)
            by_member = await self._identity.agents_of_members(org_id, sorted(members - {starter}, key=str))
            others = [agent for member in sorted(by_member, key=str) for agent in sorted(by_member[member], key=str)]
        ordered = list(dict.fromkeys([*own, *others]))
        found = await self._identity.agents(org_id, ordered)
        return [
            (agent_id, frozenset(found[agent_id].capabilities))
            for agent_id in ordered
            if agent_id in found and found[agent_id].member_id is not None
        ]

    async def _tell_assignees(self, principal: Principal, run: ProgressRun) -> None:
        """Each person given a step, or whose agent was, hears of it in the inbox; the starter does not (R54.6). An
        agent gives the steps of its own new run to colleagues without its person (R28.12), so their notice then
        names the run's owner and says it was the owner's agent."""
        people: dict[uuid.UUID, list[Step]] = {}
        for step in run.steps:
            holder = step.responsible
            person = holder.member_id if holder is not None and holder.kind is not HolderKind.TEAM else None
            if person is not None and person != principal.member_id:
                people.setdefault(person, []).append(step)
        summary = ASSIGNED_TO_YOU
        if people and channel_of(principal) is Channel.AGENT:
            owner = (await self._identity.members(run.org_id, [run.owner_member_id])).get(run.owner_member_id)
            name = sanitize_inline(owner.display_name) if owner is not None else ""
            summary = (
                f"baton: {name}'s agent gave you a step of {name}'s run"
                if name
                else "baton: a colleague's agent gave you a step of their run"
            )
        for member_id, held in sorted(people.items(), key=lambda pair: str(pair[0])):
            for step in held:
                await self._inbox.notify(
                    run.org_id,
                    member_ids=[member_id],
                    kind="assignment",
                    ref_type="step",
                    ref_id=encode("stp", step.id),
                    summary=summary,
                    project_id=run.project_id,
                )

    # -- checkpoints and resumption ----------------------------------------------------------------------------------

    def _require_mover(self, principal: Principal, run: ProgressRun, step: Step) -> None:
        """The step's assignee (its lane) or the run's owner; an agent for its own run and its person's work."""
        assignee = principal.member_id is not None and step.assignee_member_id == principal.member_id
        lane = principal.lane_id is not None and step.assignee_lane_id == principal.lane_id
        owner = run.owner_member_id == principal.member_id or principal.session_id == run.session_id
        if not (assignee or lane or owner):
            raise Forbidden("Only the step's assignee or the run's owner records its checkpoints.")
        own_run = principal.session_id is not None and principal.session_id == run.session_id
        if not own_run and not may_work_on(Actor.of(principal), step.responsible):
            raise PersonRequired(
                "An agent records checkpoints of its own run and of its person's work; your person records this one.",
                console_path=f"/runs/{encode('run', run.id)}",
                command=f"baton step checkpoint {encode('stp', step.id)}",
            )

    async def post_checkpoint(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        *,
        note: str,
        session_id: uuid.UUID | None = None,
    ) -> StepCheckpoint:
        """``postCheckpoint``: the running step's results and claims now, with a resume note of up to 2,000
        characters (R52.7, ``step.checkpointed``); a step that is not running answers 409."""
        run = await self._runs.writable_run(principal, run_id)
        step = run.step(step_id)
        self._require_mover(principal, run, step)
        acting = (
            (await self._sessions.acting(principal, session_id)).id if session_id is not None else principal.session_id
        )
        if step.state is not StepState.RUNNING:
            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED,
                "Only a running step records a checkpoint.",
                extensions={"allowed_transitions": ["start", "resume"]},
            )
        if not 1 <= len(note) <= NOTE_LIMIT:
            raise ValidationFailed("A resume note is 1 to 2,000 characters.", errors=[("/note", "length")])
        text = await self._journal.store_text(
            principal.org_id, "note", note, author_member_id=principal.member_id, limit=NOTE_LIMIT
        )
        held = step.session_id or acting
        claims = await self._coordination.claim_ids_of_session(principal, held) if held is not None else []
        checkpoint, entry = StepCheckpoint.record(
            org_id=principal.org_id,
            checkpoint_id=uuid7(),
            run=run,
            step=step,
            cause=CheckpointCause.RESUME_NOTE,
            now=await self._clock.now(),
            note=text,
            result_ids=await self._results(run, step),
            claim_ids=claims,
            session_id=acting,
        )
        await self._require_checkpoints().add(checkpoint)
        await self._record(principal.org_id, principal.attribution(), run.project_id, [entry])
        return checkpoint

    async def post_activity_checkpoint(
        self, principal: Principal, activity_id: uuid.UUID, *, note: str, session_id: uuid.UUID | None = None
    ) -> StepCheckpoint:
        """``postActivityCheckpoint``: the running activity's results and claims now, with a resume note of up to
        2,000 characters, by the activity's own session (R52.7, ``step.checkpointed`` with the activity as its
        subject); an activity that is not running answers 409. Its results are those of its last checkpoint: the
        ledger keeps no read of an activity's results. ``session_id``, when given, is the activity's session."""
        activity = await self._runs.activity(principal, activity_id)
        try:
            session = await self._sessions.acting(principal, activity.session_id)
        except NotFound:
            raise NotFound("activity") from None
        if session_id is not None and session_id != session.id:
            raise ValidationFailed("Name the activity's own session.", errors=[("/session", "another session")])
        await self._runs.refuse_viewer_of_activity(principal, activity, session.project_id)
        if not 1 <= len(note) <= NOTE_LIMIT:
            raise ValidationFailed("A resume note is 1 to 2,000 characters.", errors=[("/note", "length")])
        checkpoints = self._require_checkpoints()
        last = (await checkpoints.latest_of_activities(principal.org_id, [activity.id])).get(activity.id)
        text = await self._journal.store_text(
            principal.org_id, "note", note, author_member_id=principal.member_id, limit=NOTE_LIMIT
        )
        checkpoint, entry = StepCheckpoint.of_activity(
            org_id=principal.org_id,
            checkpoint_id=uuid7(),
            activity=activity,
            cause=CheckpointCause.RESUME_NOTE,
            now=await self._clock.now(),
            note=text,
            result_ids=last.result_ids if last is not None else (),
            claim_ids=(await self._coordination.held_claim_ids(principal.org_id, session.id))[-CHECKPOINT_RECORDS:],
            session_id=session.id,
        )
        await checkpoints.add(checkpoint)
        await self._record(principal.org_id, principal.attribution(), session.project_id, [entry])
        return checkpoint

    async def _results(self, run: ProgressRun, step: Step) -> list[uuid.UUID]:
        evidence = await self._ledger.step_evidence(run.org_id, step.id, run.project_id)
        return [result.id for result in evidence.results]

    async def checkpoints(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        page: PageRequest,
        *,
        moment: AsOf | None = None,
    ) -> Page[StepCheckpoint]:
        """``listStepCheckpoints``: newest first; as of ``moment``, those recorded by its journal position."""
        run = await self._runs.run(principal, run_id)
        step = run.step(step_id)
        return await self._require_checkpoints().of_step(principal.org_id, step.id, page, moment=moment)

    async def latest_checkpoints(
        self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, StepCheckpoint]:
        if self._checkpoints is None or not step_ids:
            return {}
        return await self._checkpoints.latest_of_steps(org_id, step_ids)

    async def resume(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        *,
        session_id: uuid.UUID,
        base_version: int | None = None,
    ) -> tuple[ProgressRun, Step]:
        """``resumeStep``: a live session of the step's assignee in the run's project restarts the unverified step
        from its last checkpoint (R52.8, ``step.resumed``); a session of another project answers 409
        ``run-in-another-project`` (R54.12)."""
        run = await self._runs.writable_run(principal, run_id)
        step = run.step(step_id)
        if base_version is not None:
            require_version(step.version, base_version)
        session = await self._sessions.acting(principal, session_id)
        if not session.live:
            raise Conflict(ProblemType.SESSION_ENDED, "The session has ended; resume the step in a live one.")
        holder = step.responsible
        if holder is None or holder.kind is HolderKind.TEAM or holder.member_id != principal.member_id:
            raise Forbidden("Only the step's assignee resumes it, in one of their own sessions.")
        await self._sessions.require_run_project(principal, run, session)
        if not may_work_on(Actor.of(principal), holder):
            raise PersonRequired(
                "An agent resumes its own steps and its person's; your person resumes this one.",
                console_path=f"/runs/{encode('run', run.id)}",
                command=f"baton step resume {encode('stp', step.id)}",
            )
        latest = (await self.latest_checkpoints(principal.org_id, [step.id])).get(step.id)
        if latest is None:
            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED,
                "The step has no checkpoint to resume from: reopen it with a reason instead.",
                extensions={"allowed_transitions": ["reopen"]},
            )
        based_on = run.revision
        events = run.resume_step(step.id, session_id=session.id, checkpoint_id=latest.id, now=await self._clock.now())
        await self._run_rows.save(run, based_on)
        await self._record(principal.org_id, principal.attribution(), run.project_id, events)
        return run, step

    async def reassign(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        *,
        to: AssigneeSpec,
        reason: str,
        base_version: int | None = None,
    ) -> tuple[ProgressRun, Step]:
        """``reassignStep`` (R52.8, D807): someone who answers for the step (the run's owner, the plan's owner, its
        accountable, a maintainer of the run's project, an admin) gives a pending, blocked or unverified step to
        another member, team or agent with a reason, through the assignment rule: an agent as R46.7 says (403
        ``person-required``), a step a live session runs never (409 ``work-in-progress``). The state stays: an
        unverified step keeps its last checkpoint, which its new responsible's session resumes."""
        run = await self._runs.writable_run(principal, run_id)
        step = run.step(step_id)
        if base_version is not None:
            require_version(step.version, base_version)
        plan = await self._items.plan_facts(run.org_id, run.plan_id) if run.plan_id is not None else None
        change = RoleChange(responsible=to, reason=reason)
        assignment = await self._assignments.decide(principal, run, step, change, plan=plan)
        if not assignment.changed:
            return run, step
        latest = None
        if step.state is StepState.UNVERIFIED:
            latest = (await self.latest_checkpoints(principal.org_id, [step.id])).get(step.id)
        checkpoint_id = latest.id if latest is not None else None
        await self._runs.apply_reassignment(principal, run, step, assignment, checkpoint_id=checkpoint_id)
        return run, step

    async def stop_steps_of_session(
        self, session: Session, *, attribution: Attribution, claim_ids: Sequence[uuid.UUID] = ()
    ) -> None:
        """A session ended: each step it ran is unverified with a checkpoint of its results then and of the claims
        the session held (R52.8, ``step.checkpointed`` with cause ``session_ended`` and ``step.unverified``); its
        approval requests go."""
        if self._step_runs is None or self._checkpoints is None:
            return
        now = session.ended_at or await self._clock.now()
        for run in await self._step_runs.running_of_session(session.org_id, session.id):
            based_on = run.revision
            events: list[EntryDraft] = []
            stopped: list[Step] = []
            for step in run.steps:
                if step.state is not StepState.RUNNING or step.session_id != session.id:
                    continue
                checkpoint, entry = StepCheckpoint.record(
                    org_id=session.org_id,
                    checkpoint_id=uuid7(),
                    run=run,
                    step=step,
                    cause=CheckpointCause.SESSION_ENDED,
                    now=now,
                    result_ids=await self._results(run, step),
                    claim_ids=claim_ids[-CHECKPOINT_RECORDS:],
                    session_id=session.id,
                )
                await self._checkpoints.add(checkpoint)
                events.append(entry)
                events += run.unverify_on_session_end(
                    step.id, session_id=session.id, checkpoint_id=checkpoint.id, now=now
                )
                stopped.append(step)
            if not events:
                continue
            await self._run_rows.save(run, based_on)
            await self._record(session.org_id, attribution, run.project_id, events)
            for step in stopped:
                definition = await self._procedures.definition(run, step)
                if definition is not None and definition.approvals:
                    await self._inbox.withdraw_step_approval_requests(run.org_id, step.id, STEP_LEFT_RUNNING)

    # -- what a run's body shows --------------------------------------------------------------------------------------

    async def details(
        self, principal: Principal, runs: Sequence[ProgressRun], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, RunDetail]:
        """Each run's item by human id, its steps' details (``step_details``) with every step's last checkpoint in
        one read, and the version that fixes its pinned version once withdrawn: as of ``moment``, withdrawn by then
        (R49.2), in one registry read for every version the runs pin."""
        items = await self._items.human_ids(principal.org_id, {run.item_id for run in runs if run.item_id})
        latest = await self.latest_checkpoints(principal.org_id, [step.id for run in runs for step in run.steps])
        pinned = {run.playbook_ref for run in runs if run.playbook_ref is not None}
        fixes = await self._registry.withdrawn_by(principal.org_id, pinned, moment=moment) if pinned else {}
        found: dict[uuid.UUID, RunDetail] = {}
        for run in runs:
            steps = await self.step_details(principal, run, run.steps, latest=latest)
            fix = fixes.get(run.playbook_ref) if run.playbook_ref is not None else None
            found[run.id] = RunDetail(items.get(run.item_id) if run.item_id else None, steps, fix)
        return found

    async def step_details(
        self,
        principal: Principal,
        run: ProgressRun,
        steps: Sequence[Step],
        *,
        latest: Mapping[uuid.UUID, StepCheckpoint] | None = None,
    ) -> dict[uuid.UUID, StepDetail]:
        """Every step's last checkpoint, which any step resumes from (R52.8), whether or not a playbook defines it; a
        step its playbook defines has its outcomes, needs and transitions too, with the ledger read only for the steps
        that are current (running, blocked or unverified, and pending ones whose dependencies are closed)."""
        if latest is None:
            latest = await self.latest_checkpoints(principal.org_id, [step.id for step in steps])
        by_number = {step.number: step for step in run.steps}
        procedure = await self._procedures.of(run)
        found: dict[uuid.UUID, StepDetail] = {}
        for step in steps:
            definition = procedure.step(step.definition_key) if procedure is not None else None
            if definition is None or procedure is None:  # outside a playbook, or a step its version no longer has
                found[step.id] = StepDetail(last_checkpoint=latest.get(step.id))
                continue
            current = step.state in (StepState.RUNNING, StepState.BLOCKED, StepState.UNVERIFIED) or (
                step.state is StepState.PENDING and all(by_number[n].state.closed for n in step.depends_on)
            )
            facts = await self._procedures.facts(run, step, definition, principal=principal) if current else StepFacts()
            marks = (
                await self._ledger.step_marks(run.org_id, step.id, run.project_id)
                if current and step.state is not StepState.PENDING
                else []
            )
            needs = needs_of(run, step, definition, facts)
            if any(need.type == "approval" for need in needs):
                approvers = await self._inbox.step_approvers(run.org_id, step.id)
                needs = without_approvers(needs, {role for role, members in approvers.items() if not members})
            found[step.id] = StepDetail(
                outcomes=definition.outcomes,
                needs=tuple(need.body() for need in needs),
                marks=tuple(marks),
                last_checkpoint=latest.get(step.id),
                results=tuple(result.id for result in facts.results) if current else None,
                transitions=tuple(
                    {"outcome": outcome, "to": {"number": to.number, "name": to.name} if to is not None else None}
                    for outcome, to in landings(procedure, run, definition)
                ),
            )
        return found

    # -- the inbox's step approval facts ---------------------------------------------------------------------------

    async def approval_state(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalState | None:
        """What the inbox needs of a playbook step that may wait for approvals; None for any other step."""
        site = (await self._run_rows.step_sites(org_id, [step_id])).get(step_id)
        run = await self._run_rows.get(org_id, site[0]) if site is not None else None
        if run is None:
            return None
        step = run.step(step_id)
        definition = await self._procedures.definition(run, step)
        if definition is None or not definition.approvals:
            return None
        facts = await self._procedures.facts(run, step, definition)
        return StepApprovalState(
            step_id=step.id,
            run_id=run.id,
            project_id=run.project_id,
            owner_member_id=run.owner_member_id,
            label=_label(step),
            roles=tuple(RoleApprovals(role, missing) for role, missing in approvals_missing(definition, facts)),
            requester_member_id=run.owner_member_id,
            kind_of_work=step.kind_of_work or run.kind_of_work,
            requires_checks=bool(definition.checks),
            required_checks=tuple(check.kind for check in definition.checks),
            running=step.awaiting_approvals and run.live,
            given_by=facts.approvers,
        )

    async def require_approver(self, org_id: uuid.UUID, step_id: uuid.UUID, member_id: uuid.UUID | None) -> None:
        """approveStep's check of an approver, for an answer in the inbox (``Procedures.require_approver``): a step
        that waits for approvals its definition names refuses an approval that would count for nothing."""
        site = (await self._run_rows.step_sites(org_id, [step_id])).get(step_id)
        run = await self._run_rows.get(org_id, site[0]) if site is not None else None
        if run is None:
            return
        step = run.step(step_id)
        definition = await self._procedures.definition(run, step)
        if definition is not None and definition.approvals and step.awaiting_approvals:
            await self._procedures.require_approver(run, step, definition, member_id)

    async def reopen_approvals_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> int:
        """Who may approve changed in the project (R37.13): each step that waits for approvals asks those who may
        now; answers how many steps were asked again."""
        asked = 0
        cursor: str | None = None
        while True:
            page = await self._run_rows.list(
                org_id, PageRequest.of(500, cursor), project_id=project_id, states=("running", "blocked")
            )
            for run in page.items:
                for step in run.steps:
                    if step.awaiting_approvals:
                        await self._inbox.open_step_approval_requests(org_id, step.id)
                        asked += 1
            if page.next_cursor is None:
                return asked
            cursor = page.next_cursor


@component
class PlaybookSessionStops(SessionStepStops):
    """What a session's end does to the playbook steps it ran (lazy: the playbook runs read the sessions)."""

    def __init__(self, playbooks: Provider[PlaybookRuns]) -> None:
        self._playbooks = playbooks

    async def stop_steps_of_session(
        self, session: Session, *, attribution: Attribution, claim_ids: Sequence[uuid.UUID] = ()
    ) -> None:
        await self._playbooks.get().stop_steps_of_session(session, attribution=attribution, claim_ids=claim_ids)


@component
class PlaybookStepApprovals(StepApprovalFacts):
    """The inbox's ``StepApprovalFacts``, answered by the playbook runs (ADR 0042 decision 10)."""

    def __init__(self, playbooks: PlaybookRuns) -> None:
        self._playbooks = playbooks

    async def step_approval(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalState | None:
        return await self._playbooks.approval_state(org_id, step_id)

    async def require_approver(self, org_id: uuid.UUID, step_id: uuid.UUID, member_id: uuid.UUID | None) -> None:
        await self._playbooks.require_approver(org_id, step_id, member_id)
