"""Activities, progress runs, steps, decisions and run messages (R28, R37.3, R37.7).

Each method runs in the unit of work its handler opened and records one journal entry per fact in that unit.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from pyfly.container import service

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.execution.application.assignments import AssigneeSpec, RoleChange, StepAssignments
from baton_server.execution.application.ports import (
    ActivityRepository,
    ActivityWork,
    DecisionRepository,
    DecisionsSeen,
    IdentityGateway,
    InboxGateway,
    InitiativeReaders,
    ItemDirectory,
    LedgerGateway,
    MessageRepository,
    ProjectResolver,
    RunRepository,
    RunsSeen,
    RunWork,
    samples_of,
)
from baton_server.execution.application.procedures import Procedures
from baton_server.execution.application.sessions import SessionService, sees, sees_run
from baton_server.execution.domain.calibration import Calibration, calibrate
from baton_server.execution.domain.procedures import (
    StepDefinition,
    approval_needs,
    entry_needs,
    exit_needs,
    first_criterion,
    joined_outcome,
    past_skipped,
)
from baton_server.execution.domain.work import (
    DONE_OUTCOME,
    END,
    KEEP,
    Activity,
    Decision,
    DecisionState,
    Keep,
    ProgressRun,
    RunMessage,
    RunMode,
    RunState,
    Step,
    StepState,
    asked_in,
)
from baton_server.journal.application.api import AsOf, Journal
from baton_server.ledger.application.api import EvidenceKind
from baton_server.shared.kernel.assignment import (
    REASON_MAXIMUM,
    Actor,
    Assignment,
    Channel,
    Holder,
    HolderKind,
    Via,
    channel_of,
    may_work_on,
)
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, PersonRequired, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, ProjectRole
from baton_server.shared.kernel.text import frame, sanitize_inline
from baton_server.shared.kernel.versions import require_version

NOTE_LIMIT = 2000
PART_LIMIT = 200
"""A part a step of instances many names as it starts (``StepTransition.parts``)."""
ASSIGNED_TO_YOU = "baton: a run step was assigned to you"
TAKEN_FROM_YOU = "baton: a run step you held is now someone else's"
HANDS_CHANGED = "baton: a run step you follow changed hands"
ANSWER_FOR_IT = "baton: you answer for a run step"
NOT_REACHED = "Not reached: the run followed its end."
STEP_LEFT_RUNNING = "step_left_running"
STEP_APPROVED = "step_approved"
RUN_ENDED = "run_ended"
NAMED_DECISIONS = 3
"""How many of its waiting decisions a refused run end names; it counts the others."""
QUESTION_IN_REFUSAL = 120
"""How much of a waiting decision's question a refused run end quotes."""
# Need types that name what is missing in exit-criteria-unmet's ``missing``.
MISSING_TYPES = frozenset({"result", "check", "approval"})


@dataclass(frozen=True, slots=True)
class StartedRun:
    """A run as its start answers it: the run and the calibration of its kind of work at the start (R28.9, ADR 0057),
    which no read of the run shows again."""

    run: ProgressRun
    calibration: Calibration


@dataclass(frozen=True, slots=True)
class StepChanges:
    """``updateStep``: each field left as ``KEEP`` stays as it is."""

    name: str | Keep = KEEP
    estimate_minutes: int | Keep | None = KEEP
    assignee_member_id: uuid.UUID | Keep | None = KEEP
    assignee_agent_id: uuid.UUID | Keep | None = KEEP
    assignee_lane_id: uuid.UUID | Keep | None = KEEP
    scope_patterns: tuple[str, ...] | Keep = KEEP

    def responsible(self, at: str = "") -> AssigneeSpec | Keep | None:
        """The deprecated assignee fields as one responsible: a lane, else an agent, else a member; fields given
        only as null hand the step to nobody; none given keeps it. An unknown holder is refused at the field that
        named it, under ``at`` (``/steps/1`` for a ``StepCreate``)."""
        given = [
            value
            for value in (self.assignee_lane_id, self.assignee_agent_id, self.assignee_member_id)
            if not isinstance(value, Keep)
        ]
        if not given:
            return KEEP
        if not isinstance(self.assignee_lane_id, Keep) and self.assignee_lane_id is not None:
            return AssigneeSpec(lane_id=self.assignee_lane_id, pointer=f"{at}/assignee_lane")
        if not isinstance(self.assignee_agent_id, Keep) and self.assignee_agent_id is not None:
            return AssigneeSpec(agent_id=self.assignee_agent_id, pointer=f"{at}/assignee_agent")
        if not isinstance(self.assignee_member_id, Keep) and self.assignee_member_id is not None:
            return AssigneeSpec(member_id=self.assignee_member_id, pointer=f"{at}/assignee_member")
        return None


RUNS_THE_STEP = frozenset({"start", "unblock", "reopen", "close", "unverify"})
"""The step events that run a step (a transition to running) or close it with evidence: a session of another project
than the run's makes none of them (R54.12, D537)."""


@service
class RunService:
    def __init__(
        self,
        sessions: SessionService,
        activities: ActivityRepository,
        runs: RunRepository,
        decisions: DecisionRepository,
        messages: MessageRepository,
        items: ItemDirectory,
        ledger: LedgerGateway,
        inbox: InboxGateway,
        journal: Journal,
        clock: DatabaseClock,
        assignments: StepAssignments,
        projects: ProjectResolver,
        procedures: Procedures | None = None,
        activity_work: ActivityWork | None = None,
        identity: IdentityGateway | None = None,
        run_work: RunWork | None = None,
        initiatives: InitiativeReaders | None = None,
    ) -> None:
        """``identity`` names the asker of a waiting decision a refused run end quotes; without it, unknown.
        ``run_work`` admits the plan a run starts in, and ``initiatives`` says who reads an initiative and may ask in
        it; the application always wires both. Without ``initiatives`` a reader reads no initiative."""
        self._initiatives = initiatives
        self._identity = identity
        self._run_work = run_work
        self._procedures = procedures
        self._activity_work = activity_work
        self._projects = projects
        self._assignments = assignments
        self._sessions = sessions
        self._activities = activities
        self._runs = runs
        self._decisions = decisions
        self._messages = messages
        self._items = items
        self._ledger = ledger
        self._inbox = inbox
        self._journal = journal
        self._clock = clock

    async def _record(self, principal: Principal, project_id: uuid.UUID | None, events: Sequence[EntryDraft]) -> None:
        await self._record_as(principal.org_id, principal.attribution(), project_id, events)

    async def _record_as(
        self, org_id: uuid.UUID, attribution: Attribution, project_id: uuid.UUID | None, events: Sequence[EntryDraft]
    ) -> None:
        if events:
            chain = ChainRef.project(project_id) if project_id else ChainRef.organization(org_id)
            await self._journal.record(org_id, chain, events, attribution, project_id=project_id)

    async def _text(self, principal: Principal, field: str, text: str, limit: int) -> TextField:
        """A free text stored for the record that references it, so the record and its entry share one row."""
        return await self._journal.store_text(
            principal.org_id, field, text, author_member_id=principal.member_id, limit=limit
        )

    async def _session_id(self, principal: Principal, given: uuid.UUID | None) -> uuid.UUID:
        """The session an activity or a run starts in: the one named, when the caller may act in it (D613), else the
        session token's own."""
        if given is not None:
            return (await self._sessions.acting(principal, given)).id
        if principal.session_id is None:
            raise ValidationFailed(
                "Name the session, or call with its session token.", slug=ProblemType.SESSION_REQUIRED
            )
        return principal.session_id

    # -- activities --------------------------------------------------------------------------------------------------

    async def item_id(self, principal: Principal, human_id: str) -> uuid.UUID:
        """The work item a human id (``T-…``) names in the caller's organization; 404 when there is none."""
        found = (await self._items.item_ids(principal.org_id, [human_id])).get(human_id)
        if found is None:
            raise NotFound("item")
        return found

    async def start_activity(
        self,
        principal: Principal,
        *,
        item: str,
        title: str,
        session_id: uuid.UUID | None = None,
        lane_id: uuid.UUID | None = None,
        step_id: uuid.UUID | None = None,
    ) -> Activity:
        owner = await self._sessions.own(principal, await self._session_id(principal, session_id))
        item_id = await self.item_id(principal, item)
        item_project = (await self._items.item_projects(principal.org_id, [item_id])).get(item_id)
        if item_project is not None and (
            item_project not in await self._sessions.visible_projects(principal)
            or not principal.can_see_project(item_project)
        ):
            raise NotFound("item")  # work of a project the caller cannot see is unknown, as in every read
        await self._sessions.refuse_marked_viewer(principal, owner.project_id, item_project)
        activity, event = Activity.start(
            org_id=principal.org_id,
            activity_id=uuid7(),
            session_id=owner.id,
            item_id=item_id,
            title=title,
            now=await self._clock.now(),
            lane_id=lane_id,
            step_id=step_id,
        )
        await self._activities.add(activity)
        await self._record(principal, owner.project_id, [event])
        if self._activity_work is not None:
            await self._activity_work.start_for_activity(principal, item_id, owner.id)
        return activity

    async def refuse_viewer_of_activity(
        self, principal: Principal, activity: Activity, session_project: uuid.UUID | None
    ) -> None:
        """A write of an activity refuses a viewer of its session's project and of its item's project, as its start
        does: an activity on work of a project the member now only views changes no more."""
        item_project = (
            (await self._items.item_projects(principal.org_id, [activity.item_id])).get(activity.item_id)
            if activity.item_id is not None
            else None
        )
        await self._sessions.refuse_marked_viewer(principal, session_project, item_project)

    async def activity(self, principal: Principal, activity_id: uuid.UUID, *, moment: AsOf | None = None) -> Activity:
        """The activity the reader may see through its session; as of ``moment``, as it stood then (404
        ``did_not_exist_as_of`` when it started after it)."""
        activity = await self._activities.get(principal.org_id, activity_id)
        if activity is None:
            raise NotFound("activity")
        await self._sessions.visible(principal, activity.session_id)
        if moment is None:
            return activity
        past = await self._activities.get(principal.org_id, activity_id, moment=moment)
        if past is None:
            raise NotFound.did_not_exist("activity", moment.committed_at)
        return past

    async def transition_activity(self, principal: Principal, activity_id: uuid.UUID, event: str) -> Activity:
        """The session moves its activity; an admin may abandon it."""
        activity = await self._activities.get(principal.org_id, activity_id)
        if activity is None:
            raise NotFound("activity")
        try:
            session = await self._sessions.acting(principal, activity.session_id)
        except NotFound:
            if not (event == "abandon" and principal.org_role is OrgRole.ADMIN):
                raise NotFound("activity") from None
            session = await self._sessions.visible(principal, activity.session_id)
        await self.refuse_viewer_of_activity(principal, activity, session.project_id)
        fact = activity.transition(event, await self._clock.now())
        await self._activities.save(activity)
        await self._record(principal, session.project_id, [fact])
        return activity

    async def list_activities(
        self,
        principal: Principal,
        page: PageRequest,
        *,
        item: str | None,
        session_id: uuid.UUID | None,
        state: str | None,
        moment: AsOf | None = None,
    ) -> Page[Activity]:
        """Activities of the sessions the reader may see; as of ``moment``, those of then, as they stood."""
        item_id = await self.item_id(principal, item) if item is not None else None
        if session_id is not None:
            await self._sessions.visible(principal, session_id)
        found = await self._activities.list(
            principal.org_id,
            page,
            item_id=item_id,
            session_id=session_id,
            states=(state,) if state else None,
            moment=moment,
        )
        sessions = await self._sessions_of(principal, {activity.session_id for activity in found.items})
        return Page([a for a in found.items if a.session_id in sessions], found.next_cursor)

    async def _sessions_of(self, principal: Principal, ids: set[uuid.UUID]) -> set[uuid.UUID]:
        visible: set[uuid.UUID] = set()
        for session_id in sorted(ids):
            try:
                visible.add((await self._sessions.visible(principal, session_id)).id)
            except NotFound:
                continue
        return visible

    # -- runs --------------------------------------------------------------------------------------------------------

    async def calibration(
        self, principal: Principal, *, project_id: uuid.UUID | None, kind_of_work: str | None, estimate: int | None
    ) -> Calibration:
        """R28.9: the last complete block of 20 finished runs of the project and kind of work (OQ-171), hidden from
        others under 3 people."""
        await self._require_visible(principal, project_id)
        rows = await self._runs.calibration(principal.org_id, project_id, kind_of_work)
        return calibrate(samples_of(rows), reader=principal.member_id, estimate_minutes=estimate)

    async def start_run(
        self,
        principal: Principal,
        *,
        goal: str,
        mode: RunMode,
        kind_of_work: str | None,
        estimate_minutes: int | None,
        project_id: uuid.UUID | None,
        session_id: uuid.UUID | None,
        steps: Sequence[Step] = (),
        plan: str | None = None,
    ) -> ProgressRun:
        """``start_run_with_calibration``'s run, for callers that show no calibration."""
        started = await self.start_run_with_calibration(
            principal,
            goal=goal,
            mode=mode,
            kind_of_work=kind_of_work,
            estimate_minutes=estimate_minutes,
            project_id=project_id,
            session_id=session_id,
            steps=steps,
            plan=plan,
        )
        return started.run

    async def start_run_with_calibration(
        self,
        principal: Principal,
        *,
        goal: str,
        mode: RunMode,
        kind_of_work: str | None,
        estimate_minutes: int | None,
        project_id: uuid.UUID | None,
        session_id: uuid.UUID | None,
        steps: Sequence[Step] = (),
        plan: str | None = None,
    ) -> StartedRun:
        """At most one live run per session (the database index enforces it too); the run with the calibration of its
        kind of work, which ``run.started`` names too. From a session of another project than the run's, 409
        ``run-in-another-project`` before anything is stored, since no step of that run could start from its own
        session (D646); the console starts a run in any project it may see. ``plan`` starts the run in that plan
        (R26.9), admitted as ``startPlaybookRun`` admits one, and its steps nobody named an accountable for answer to
        the plan's default accountable (ADR 0044 decision 3)."""
        owner = await self._sessions.own(principal, await self._session_id(principal, session_id))
        if principal.member_id is None:
            raise Forbidden("A run belongs to a member.")
        if await self._runs.live_of_session(principal.org_id, owner.id) is not None:
            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED,
                "This session already has a live run; end or carry it first.",
                extensions={"allowed_transitions": ["end", "carry"]},
            )
        project = project_id or owner.project_id
        await self._require_visible(principal, project)
        await self._sessions.refuse_viewer(principal, project, "start runs")
        await self._sessions.require_run_project_id(principal, project, owner)
        plan_id = await self._admitted_plan(principal, plan, project)
        calibration = await self.calibration(
            principal, project_id=project, kind_of_work=kind_of_work, estimate=estimate_minutes
        )
        stored_goal = await self._text(principal, "goal", goal, 2000)
        now = await self._clock.now()
        draft = ProgressRun(
            org_id=principal.org_id,
            id=uuid7(),
            session_id=owner.id,
            owner_member_id=principal.member_id,
            goal=stored_goal,
            started_at=now,
            project_id=project,
            mode=mode,
        )
        # The steps' holders are decided in the run's own session, which the caller just proved it owns, as a
        # playbook start routes its steps (R28.12).
        in_session = principal if principal.session_id == owner.id else replace(principal, session_id=owner.id)
        await self._initial_assignees(in_session, draft, steps)
        run, events = ProgressRun.start(
            org_id=principal.org_id,
            run_id=draft.id,
            session_id=owner.id,
            owner_member_id=principal.member_id,
            goal=stored_goal,
            now=now,
            project_id=project,
            mode=mode,
            kind_of_work=kind_of_work,
            estimate_minutes=estimate_minutes,
            steps=steps,
            calibration_ratio=calibration.median_ratio,
            default_accountable=await self.plan_default_accountable(principal.org_id, plan_id, project),
            plan_id=plan_id,
        )
        await self._runs.add(run)
        await self._record(principal, project, events)
        return StartedRun(run, calibration)

    async def _admitted_plan(
        self, principal: Principal, plan: str | None, project_id: uuid.UUID | None
    ) -> uuid.UUID | None:
        """The id of the plan a run with no item starts in, admitted by work as a playbook start's plan is (its owner,
        a maintainer or an admin adds the run); a plan's runs work in one of its projects, so a run in no project
        starts in no plan (422 at ``/project``)."""
        if plan is None:
            return None
        if project_id is None:
            raise ValidationFailed(
                "A run in a plan works in one of the plan's projects: name the project.",
                errors=[("/project", "required with plan")],
            )
        if self._run_work is None:
            raise RuntimeError("the run service was built without the work that admits a run's plan")
        return await self._run_work.admit_run(principal, plan, project_id)

    async def run(self, principal: Principal, run_id: uuid.UUID, *, moment: AsOf | None = None) -> ProgressRun:
        """The run the reader may see now; as of ``moment``, as it stood then (404 ``did_not_exist_as_of`` when it
        started after it)."""
        run = await self._runs.get(principal.org_id, run_id)
        if run is None:
            raise NotFound("run")
        if not sees_run(principal, run, await self._sessions.visible_projects(principal)):
            raise NotFound("run")
        if moment is None:
            return run
        past = await self._runs.get(principal.org_id, run_id, moment=moment)
        if past is None:
            raise NotFound.did_not_exist("run", moment.committed_at)
        return past

    async def writable_run(self, principal: Principal, run_id: uuid.UUID) -> ProgressRun:
        """The run a write changes, as ``run`` reads it; 403 to a viewer of its project when the operation refuses
        viewers (``Principal.viewer_refused``, ADR 0048, D425), so a member lowered to viewer changes none of their
        runs, steps or messages."""
        run = await self.run(principal, run_id)
        await self._sessions.refuse_marked_viewer(principal, run.project_id)
        return run

    async def _owned_run(self, principal: Principal, run_id: uuid.UUID) -> ProgressRun:
        run = await self.writable_run(principal, run_id)
        if run.owner_member_id != principal.member_id and not in_runs_session(principal, run):
            raise Forbidden("Only the run's owner changes it.")
        return run

    async def add_steps(self, principal: Principal, run_id: uuid.UUID, steps: Sequence[Step]) -> list[Step]:
        """New steps of the owner's run; in a plan, a step nobody named an accountable for answers to the plan's
        default accountable (ADR 0044 decision 3)."""
        run = await self._owned_run(principal, run_id)
        await self._initial_assignees(principal, run, steps)
        default = await self.plan_default_accountable(run.org_id, run.plan_id, run.project_id)
        based_on = run.revision
        events = run.add_steps(steps, default)
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        return list(steps)

    async def plan_default_accountable(
        self, org_id: uuid.UUID, plan_id: uuid.UUID | None, project_id: uuid.UUID | None
    ) -> uuid.UUID | None:
        """Who answers for a new step of a run of ``project_id`` in the plan ``plan_id`` when nobody is named: the
        plan's default accountable while they may work in the project (a contributor or more, never a viewer, ADR
        0048); None, so the run's owner does, for a run in no plan, a plan without one, or a person who may not."""
        plan = await self._items.plan_facts(org_id, plan_id) if plan_id is not None else None
        member = plan.default_accountable_member_id if plan is not None else None
        if member is None or project_id is None:
            return None
        working = await self._projects.members_with_role(org_id, project_id, ProjectRole.CONTRIBUTOR, among=[member])
        return member if member in working else None

    async def take_plan_default(self, principal: Principal, run: ProgressRun, reason: TextField) -> None:
        """A run that joined a plan: each open step that answers to the run's owner, as a step nobody named another
        accountable for does, answers to the plan's default accountable from now on, through the assignment rule
        with the move's reason (``step.roles_changed``, ADR 0044 decision 3); a step with its own accountable keeps
        it, and a closed step stays as it closed. The move was authorized, so the default is judged as the person
        behind the caller, with the caller's own rights (an admin's, a project maintainer's, the plan's or the run's
        owner's): an agent that moved its person's run is not refused for being an agent, and a token that acts for
        no person gets no more than its own rights give it."""
        default = await self.plan_default_accountable(run.org_id, run.plan_id, run.project_id)
        if run.plan_id is None or default is None or default == run.owner_member_id:
            return
        plan = await self._items.plan_facts(run.org_id, run.plan_id)
        rights = await self._assignments.actor(principal, run.project_id)
        actor = replace(rights, channel=Channel.PERSON, agent_id=None, session_id=None)
        based_on = run.revision
        events: list[EntryDraft] = []
        for step in run.steps:
            if run.answers_by_default(step):
                change = RoleChange(accountable=default, reason=reason.text)
                try:
                    assignment = await self._assignments.decide_as(run.org_id, actor, run, step, change, plan=plan)
                except Forbidden:
                    raise Forbidden(await self._default_refused(run)) from None
                events += run.assign_step(step.id, assignment, reason=reason)
        if events:
            await self._runs.save(run, based_on)
            await self._record(principal, run.project_id, events)

    async def _default_refused(self, run: ProgressRun) -> str:
        """Why the plan's default may not take a run's steps from this mover: the role it takes on the run's own
        project, which a maintainer of another of the plan's projects lacks (D790)."""
        assert run.project_id is not None  # noqa: S101 - a plan's default applies to a run of a project only
        found = (await self._projects.project_names(run.org_id, [run.project_id])).get(run.project_id)
        project = sanitize_inline(found.name) if found is not None else "the run's project"
        return (
            f"Handing this run's open steps to the plan's default accountable takes a maintainer of {project}, an "
            "admin, the plan's owner or the run's owner."
        )

    async def update_step(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        changes: StepChanges,
        *,
        base_version: int | None,
        why: str | None,
    ) -> tuple[ProgressRun, Step]:
        """The run's owner changes a step's plan; the deprecated assignee fields change its responsible under the
        assignment rule, as ``assignStep`` does (``why`` is its reason, R54.4, OQ-91)."""
        run = await self.writable_run(principal, run_id)
        step = run.step(step_id)
        require_version(step.version, base_version)
        responsible = changes.responsible()
        plan_changed = any(
            not isinstance(value, Keep) for value in (changes.name, changes.estimate_minutes, changes.scope_patterns)
        )
        if plan_changed:
            await self._owned_run(principal, run_id)
        assignment = None
        if not isinstance(responsible, Keep):
            change = RoleChange(responsible=responsible, reason=why, via=Via.UPDATE)
            assignment = await self._assignments.decide(principal, run, step, change)
        based_on = run.revision
        events = run.update_step(
            step_id,
            name=changes.name,
            estimate_minutes=changes.estimate_minutes,
            scope_patterns=changes.scope_patterns,
        )
        if assignment is not None and assignment.changed:
            events += run.assign_step(step_id, assignment, reason=await self._reason(principal, assignment))
        if events:
            await self._runs.save(run, based_on)
            await self._record(principal, run.project_id, events)
            if assignment is not None:
                await self._tell(principal, run, step, assignment)
        return run, step

    async def assign_for_distribution(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        responsible: Holder | None,
        *,
        reason: TextField | None,
        distribution_id: uuid.UUID,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
        tell: bool = True,
    ) -> Assignment:
        """A distribution's step change (R55, ADR 0044): the responsible it proposes, through the assignment rule
        with ``via: distribution`` and the apply's reason (a held step changes hands only with one), and
        ``step.assigned`` naming the distribution; ``reason`` is already stored. ``confirmed_tool`` and
        ``session_is_own_chat`` are the apply's, as ``assignStep`` takes them (ADR 0044 decision 7); ``tell`` False
        leaves the people to the distribution's one notice each (R55.5). The run is read as a write, so a viewer of
        its project assigns none of its steps (D425)."""
        run = await self.writable_run(principal, run_id)
        step = run.step(step_id)
        change = RoleChange(
            responsible=_assignee(responsible),
            reason=reason.text if reason is not None else None,
            via=Via.DISTRIBUTION,
        )
        assignment = await self._assignments.decide(
            principal, run, step, change, confirmed_tool=confirmed_tool, session_is_own_chat=session_is_own_chat
        )
        if not assignment.changed:
            return assignment
        based_on = run.revision
        events = run.assign_step(step_id, assignment, reason=reason, distribution=distribution_id)
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        if tell:
            await self._tell(principal, run, step, assignment)
        return assignment

    async def hand_over_step(
        self,
        org_id: uuid.UUID,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        receiver_id: uuid.UUID,
        *,
        attribution: Attribution,
        handoff_id: uuid.UUID | None = None,
    ) -> Assignment:
        """A removal hands one of the member's steps to who takes their work (D190): the receiver becomes
        responsible through the assignment rule as a handoff (``via: handoff``, naming ``handoff_id``), journaled with
        the removal's attribution, and the people concerned are told."""
        run = await self._runs.get(org_id, run_id)
        if run is None:
            raise NotFound("run")
        step = run.step(step_id)
        actor = await self._assignments.receiver(org_id, receiver_id)
        change = RoleChange(responsible=AssigneeSpec(member_id=receiver_id), via=Via.HANDOFF)
        assignment = await self._assignments.decide_as(org_id, actor, run, step, change)
        if not assignment.changed:
            return assignment
        based_on = run.revision
        events = run.assign_step(step_id, assignment, handoff=handoff_id)
        await self._runs.save(run, based_on)
        if events:
            chain = ChainRef.project(run.project_id) if run.project_id else ChainRef.organization(org_id)
            await self._journal.record(org_id, chain, events, attribution, project_id=run.project_id)
        await self._tell_from(None, run, step, assignment)
        return assignment

    async def assign_step(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        change: RoleChange,
        *,
        base_version: int | None,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
    ) -> tuple[ProgressRun, Step, Assignment]:
        """``assignStep``: any RACI role of one step under the assignment rule (R54.4, R28.12, R46.7)."""
        run = await self.writable_run(principal, run_id)
        step = run.step(step_id)
        if base_version is not None:
            require_version(step.version, base_version)
        assignment = await self._assignments.decide(
            principal, run, step, change, confirmed_tool=confirmed_tool, session_is_own_chat=session_is_own_chat
        )
        if not assignment.changed:
            return run, step, assignment
        based_on = run.revision
        events = run.assign_step(step_id, assignment, reason=await self._reason(principal, assignment))
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        await self._tell(principal, run, step, assignment)
        return run, step, assignment

    async def run_of_step(self, principal: Principal, step_id: uuid.UUID) -> ProgressRun | None:
        """The run a step belongs to, when the reader may see it (a take request names only its step)."""
        site = (await self._runs.step_sites(principal.org_id, [step_id])).get(step_id)
        if site is None:
            return None
        return await self.run(principal, site[0])

    async def apply_take(
        self,
        principal: Principal,
        run: ProgressRun,
        step: Step,
        assignment: Assignment,
        *,
        request: uuid.UUID | None = None,
    ) -> None:
        """A take's assignment of one step (``takeStep``, an accepted take request, R56.1, R56.4): ``step.assigned``
        names the accepted ``request``, journaled as ``principal``, and the people concerned are told."""
        if not assignment.changed:
            return
        based_on = run.revision
        events = run.assign_step(step.id, assignment, reason=await self._reason(principal, assignment), request=request)
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        await self._tell(principal, run, step, assignment)

    async def apply_reassignment(
        self,
        principal: Principal,
        run: ProgressRun,
        step: Step,
        assignment: Assignment,
        *,
        checkpoint_id: uuid.UUID | None,
    ) -> None:
        """``reassignStep``'s change of one step, as the assignment rule decided it (R52.8): ``step.reassigned`` with
        the reason and the checkpoint the new responsible starts from, journaled as ``principal``; the people
        concerned are told (R54.6)."""
        based_on = run.revision
        reason = await self._reason(principal, assignment)
        events = run.reassign_step(step.id, assignment, reason=reason, checkpoint_id=checkpoint_id)
        if not events:
            return
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        await self._tell(principal, run, step, assignment)

    async def _reason(self, principal: Principal, assignment: Assignment) -> TextField | None:
        if assignment.reason is None:
            return None
        return await self._text(principal, "reason", assignment.reason, REASON_MAXIMUM)

    async def _initial_assignees(self, principal: Principal, run: ProgressRun, steps: Sequence[Step]) -> None:
        """A new step's responsible and the accountable it names follow the rule too: the holder may work in the
        run's project, an agent with its person, a team is one that exists, and the accountable is a person who may
        work there (R54.1, R54.2); setting one where there was none needs no reason. An unknown holder is refused at
        the step's field (``/steps/<index>/assignee_agent``)."""
        for index, step in enumerate(steps):
            at = f"/steps/{index}"
            responsible = StepChanges(
                assignee_member_id=step.assignee_member_id,
                assignee_agent_id=step.assignee_agent_id,
                assignee_lane_id=step.assignee_lane_id,
            ).responsible(at)
            if step.assignee_team_id is not None:
                if not isinstance(responsible, Keep) and responsible is not None:
                    raise ValidationFailed(
                        "A step has one responsible: a member, a team or an agent.",
                        errors=[(f"{at}/assignee_team", "one responsible")],
                    )
                responsible = AssigneeSpec(team_id=step.assignee_team_id, pointer=f"{at}/assignee_team")
            if step.accountable_member_id is not None:
                await self._assignments.require_accountable(
                    principal, run.project_id, step.accountable_member_id, f"{at}/accountable"
                )
            if isinstance(responsible, Keep) or responsible is None:
                continue
            empty = Step(step.id, 0, step.name, accountable_member_id=step.accountable_member_id)
            assignment = await self._assignments.decide(principal, run, empty, RoleChange(responsible=responsible))
            step.hold(assignment.responsible)

    async def _tell(self, principal: Principal, run: ProgressRun, step: Step, assignment: Assignment) -> None:
        await self._tell_from(principal.member_id, run, step, assignment)

    async def _tell_from(self, acting: uuid.UUID | None, run: ProgressRun, step: Step, assignment: Assignment) -> None:
        """R54.6: the new responsible (each member of a team), the previous one (each member of a team, so a team's
        other members see its step taken, R37.1), the accountable and the informed people are told; a new accountable
        is told it answers for the step, once (R54.2); an agent's person gets its entry, and nobody is told of their
        own change."""
        ref = encode("stp", step.id)

        async def notify(members: set[uuid.UUID], summary: str) -> None:
            await self._inbox.notify(
                run.org_id,
                member_ids=sorted(members - {acting} if acting is not None else members),
                kind="assignment",
                ref_type="step",
                ref_id=ref,
                summary=summary,
                project_id=run.project_id,
            )

        answers = assignment.accountable if assignment.accountable_changed else None
        if answers is not None:
            await notify({answers}, ANSWER_FOR_IT)
        if not assignment.responsible_changed:
            return
        new, old = assignment.responsible, assignment.previous_responsible
        receivers: set[uuid.UUID] = set()
        if new is not None and new.kind is HolderKind.TEAM and new.team_id is not None:
            receivers |= set(await self._assignments.team_members(run.org_id, new.team_id))
        elif new is not None and new.member_id is not None:
            receivers.add(new.member_id)
        await notify(receivers, ASSIGNED_TO_YOU)
        previous: set[uuid.UUID] = set()
        if old is not None and old.kind is HolderKind.TEAM and old.team_id is not None:
            previous |= set(await self._assignments.team_members(run.org_id, old.team_id))
        elif old is not None and old.member_id is not None:
            previous.add(old.member_id)
        await notify(previous - receivers, TAKEN_FROM_YOU)
        followers = {assignment.accountable} if assignment.accountable not in (None, answers) else set[uuid.UUID]()
        followers |= {h.member_id for h in assignment.informed if h.kind is HolderKind.PERSON and h.member_id}
        await notify(followers - receivers - previous, HANDS_CHANGED)

    async def transition_step(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        event: str,
        *,
        base_version: int | None = None,
        glyph: str | None = None,
        text: str | None = None,
        results: tuple[uuid.UUID, ...] = (),
        reason: str | None = None,
        outcome: str | None = None,
        parts: Sequence[str] = (),
    ) -> tuple[ProgressRun, Step]:
        """The assignee or the run's owner moves a step. A playbook step starts only once its entry criteria hold
        (409 ``entry-criteria-unmet``) and closes with its forward outcome only once its exit criteria hold (409
        ``exit-criteria-unmet``); when only its approvals are missing it keeps the evidence, stays running and its
        approval requests are opened (ADR 0034 decision 4, ADR 0043 decision 9). A start of a step of instances many
        may name its ``parts``: one instance per part, this step the first (D761; 422 at ``/parts`` with another
        event or on another step). A close or a skip follows the step's transition once every instance of it is
        closed or skipped: an earlier step reopens, ``end`` ends the run once nothing runs. From a session of another
        project than the run's, an event that runs the step or closes it with evidence answers 409
        ``run-in-another-project`` before anything is stored (R54.12)."""
        if parts and event != "start":
            raise ValidationFailed("Only a start names the parts of a step.", errors=[("/parts", "start only")])
        run = await self.writable_run(principal, run_id)
        if event in RUNS_THE_STEP:
            await self._sessions.require_run_project(principal, run)
        step = run.step(step_id)
        assignee = principal.member_id is not None and step.assignee_member_id == principal.member_id
        lane = principal.lane_id is not None and step.assignee_lane_id == principal.lane_id
        own_run = in_runs_session(principal, run)
        if not (assignee or lane) and run.owner_member_id != principal.member_id and not own_run:
            raise Forbidden("Only the step's assignee or the run's owner moves the step.")
        if not own_run and not may_work_on(Actor.of(principal), step.responsible):
            raise PersonRequired(
                "An agent moves the steps of its own run and of its person's work; your person moves this one.",
                console_path=f"/runs/{encode('run', run.id)}",
                command=f"baton step start|close {encode('stp', step.id)}",
            )
        if base_version is not None:
            require_version(step.version, base_version)
        definition = await self._definition(run, step)
        chosen = outcome
        if definition is not None and event == "close" and outcome is None:
            chosen = DONE_OUTCOME if DONE_OUTCOME in definition.outcomes else definition.forward
        if definition is not None and event == "start":
            await self._require_entry(principal, run, step, definition)
        if definition is not None and event == "close" and step.state is not StepState.RUNNING:
            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED,
                "A playbook step closes once it runs: start it first, so its entry criteria are checked.",
                extensions={"allowed_transitions": ["start"]},
            )
        gated = definition is not None and event == "close" and chosen == definition.forward
        waits = False
        if gated and definition is not None:
            waits = await self._require_exit(principal, run, step, definition)
        now = await self._clock.now()
        evidence = await self._text(principal, "evidence", text, NOTE_LIMIT) if text else None
        named = [await self._text(principal, "part", part, PART_LIMIT) for part in parts]
        based_on = run.revision
        before = step.state
        # the parts are named as the step starts, in its unit: its other instances are added, then it starts
        events = run.name_parts(step_id, named) if named else []
        if waits:
            events += run.hold_for_approvals(step_id, glyph=glyph, text=evidence, results=results)
        else:
            landing = (
                joined_outcome(run, definition, closing=(step.id, chosen))
                if definition is not None and event == "close" and chosen is not None
                else None
            )
            events += run.transition_step(
                step_id,
                event,
                now=now,
                glyph=glyph,
                text=evidence,
                results=results,
                reason=await self._text(principal, "reason", reason, NOTE_LIMIT) if reason else None,
                outcome=chosen,
                outcomes=definition.outcomes if definition is not None else (DONE_OUTCOME,),
                transition_to=definition.target(landing) if definition is not None and landing is not None else None,
                session_id=principal.session_id
                or (run.session_id if principal.member_id == run.owner_member_id else None),
                part=named[0] if named else None,
            )
            # a skip moves the work on as a close with the forward outcome does (an approval sent back in an earlier
            # pass is pending again when the proof before it is skipped on the next one); a step of instances many
            # moves on once its last instance is closed or skipped
            moved = definition is not None and (event == "skip" or (event == "close" and step.outcome is not None))
            outcome_of_all = joined_outcome(run, definition) if moved and definition is not None else None
            if definition is not None and outcome_of_all is not None:
                events += await self._follow(
                    principal.org_id, run, definition.target(outcome_of_all), now, by=principal.member_id
                )
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        left_running = before is StepState.RUNNING and step.state is not StepState.RUNNING
        if waits:
            await self._inbox.open_step_approval_requests(run.org_id, step.id)
        elif definition is not None and definition.approvals and left_running:
            await self._inbox.withdraw_step_approval_requests(run.org_id, step.id, STEP_LEFT_RUNNING)
        return run, step

    async def _definition(self, run: ProgressRun, step: Step) -> StepDefinition | None:
        return await self._procedures.definition(run, step) if self._procedures is not None else None

    async def _require_entry(
        self, principal: Principal, run: ProgressRun, step: Step, definition: StepDefinition
    ) -> None:
        """409 ``entry-criteria-unmet`` naming the first criterion that fails (R49.3)."""
        assert self._procedures is not None  # noqa: S101 - a step has a definition only with procedures
        needs = entry_needs(run, definition, await self._procedures.facts(run, step, definition, principal=principal))
        if needs:
            raise Conflict(
                ProblemType.ENTRY_CRITERIA_UNMET,
                f"Step {step.number} cannot start yet: it needs {needs[0].detail}.",
                extensions={"criterion": first_criterion(definition, needs, entry=True)},
            )

    async def _require_exit(
        self, principal: Principal, run: ProgressRun, step: Step, definition: StepDefinition
    ) -> bool:
        """409 ``exit-criteria-unmet`` naming the first criterion that fails and every result, check and approval
        still missing (R49.4); True when only approvals are missing, so the step waits for them."""
        assert self._procedures is not None  # noqa: S101 - a step has a definition only with procedures
        facts = await self._procedures.facts(run, step, definition, principal=principal)
        needs = exit_needs(run, definition, facts, attested=True)
        if any(need.type != "approval" for need in needs):
            raise Conflict(
                ProblemType.EXIT_CRITERIA_UNMET,
                f"Step {step.number} cannot close yet: it needs {needs[0].detail}.",
                extensions={
                    "criterion": first_criterion(definition, needs, entry=False),
                    "missing": [need.detail for need in needs if need.type in MISSING_TYPES],
                },
            )
        return bool(needs)

    async def _follow(
        self, org_id: uuid.UUID, run: ProgressRun, target: str | None, now: dt.datetime, *, by: uuid.UUID | None
    ) -> list[EntryDraft]:
        """The transition a closed step's outcome takes: the step it names is next (reopened when closed); ``end``
        ends the run once nothing runs or waits, skipping the steps it never reached (ADR 0034 decision 5), ended by
        ``by``, the member whose close or approval took it there."""
        if target is None:
            return []
        procedure = await self._procedures.pinned(run) if self._procedures is not None else None
        if procedure is not None:
            target = past_skipped(procedure, run, target)
        if target != END:
            return run.follow(target)
        waiting = await self._decisions.waiting_of_run(org_id, run.id)
        busy = any(step.state in (StepState.RUNNING, StepState.BLOCKED) for step in run.steps)
        if busy or waiting or run.missing_approvals():
            return []
        unreached = any(step.state is StepState.PENDING for step in run.steps)
        reason = (
            await self._journal.store_text(org_id, "reason", NOT_REACHED, author_member_id=None, limit=NOTE_LIMIT)
            if unreached
            else TextField("reason", NOT_REACHED)
        )
        return run.end_by_transition(now=now, waiting_decisions=waiting, not_reached=reason, by=by)

    async def approve_step(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        *,
        evidence: Sequence[uuid.UUID],
        evidence_kind: EvidenceKind = EvidenceKind.CHECK,
        reason: str | None,
        covers_version: int | None,
        session_id: uuid.UUID | None,
    ) -> Mapping[str, Any]:
        """The ledger applies its approval rules and records the approval; the step counts as approved (R28.4). A
        playbook step whose approvals its definition names is approved while it waits for them, and the last
        approval it needs closes it with its approved outcome in this unit (ADR 0043 decision 9)."""
        run = await self.writable_run(principal, run_id)
        step = run.step(step_id)
        definition = await self._definition(run, step)
        waits_for_approvals = definition is not None and bool(definition.approvals)
        if waits_for_approvals and not step.awaiting_approvals:
            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED,
                "This step does not wait for its approvals yet: its assignee closes it first.",
                extensions={"allowed_transitions": ["close"]},
            )
        if not waits_for_approvals and not step.state.closed:
            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED,
                "A step is approved once it is closed.",
                extensions={"allowed_transitions": ["close"]},
            )
        if definition is not None and waits_for_approvals:
            assert self._procedures is not None  # noqa: S101 - a step has a definition only with procedures
            await self._procedures.require_approver(run, step, definition, principal.member_id)
        acting = (
            (await self._sessions.acting(principal, session_id)).id if session_id is not None else principal.session_id
        )
        approval = await self._ledger.approve_step(
            principal,
            run=run,
            step_id=step_id,
            evidence=evidence,
            evidence_kind=evidence_kind,
            reason=reason,
            covers_version=covers_version,
            acting_session_id=acting,
            required_checks=tuple(check.kind for check in definition.checks) if definition is not None else (),
        )
        if definition is not None and waits_for_approvals:
            waiting = await self.answered(run, step, definition, approved=True, attribution=principal.attribution())
            if waiting:
                await self._inbox.step_approval_recorded(run.org_id, step.id)
        return approval

    async def answered(
        self,
        run: ProgressRun,
        step: Step,
        definition: StepDefinition,
        *,
        approved: bool,
        attribution: Attribution,
    ) -> bool:
        """An approval or a rejection of a step that waits for its approvals, recorded in this unit: once it has the
        approvals it needs it closes with its approved outcome; a rejection closes it with the outcome its
        definition gives a rejection, or leaves it running without its evidence when it declares none (ADR 0043
        decision 9). The run follows the outcome's transition; the step's other requests are withdrawn. True when
        the step still waits for approvals after this one."""
        if not step.awaiting_approvals or self._procedures is None:
            return False
        held = step.evidence
        assert held is not None  # noqa: S101 - a step that waits for approvals holds its evidence
        now = await self._clock.now()
        based_on = run.revision
        outcome = definition.approved if approved else definition.rejected
        if approved and approval_needs(definition, await self._procedures.facts(run, step, definition)):
            return True
        if outcome is None:
            events = run.release_hold(step.id)
        else:
            landing = joined_outcome(run, definition, closing=(step.id, outcome))
            events = run.transition_step(
                step.id,
                "close",
                now=now,
                glyph="✓" if approved else "✗",
                text=held.text,
                results=held.results,
                outcome=outcome,
                outcomes=definition.outcomes,
                transition_to=definition.target(landing) if landing is not None else None,
            )
            if landing is not None:
                events += await self._follow(run.org_id, run, definition.target(landing), now, by=attribution.member_id)
        await self._runs.save(run, based_on)
        await self._record_as(run.org_id, attribution, run.project_id, events)
        reason = STEP_APPROVED if approved else STEP_LEFT_RUNNING
        await self._inbox.withdraw_step_approval_requests(run.org_id, step.id, reason)
        return False

    async def on_step_approval_answered(
        self, org_id: uuid.UUID, run_id: uuid.UUID, step_id: uuid.UUID, *, approved: bool, approver: Attribution
    ) -> None:
        """An approver answered the step's approval request in the inbox and the ledger recorded it, in this unit."""
        run = await self._runs.get(org_id, run_id)
        if run is None:
            raise NotFound("run")
        step = run.step(step_id)
        definition = await self._definition(run, step)
        if definition is not None:
            await self.answered(run, step, definition, approved=approved, attribution=approver)

    async def end_run(
        self, principal: Principal, run_id: uuid.UUID, *, reason: str | None, base_version: int | None
    ) -> ProgressRun:
        """R28.4: the run ends done, or ended with a reason while something is open (D423); it names the caller as
        who ended it. The approval requests its steps still wait on are withdrawn in the same unit
        (``run_ended``): nobody approves a step of a run that ended."""
        run = await self._ending_run(principal, run_id)
        if base_version is not None:
            require_version(run.version, base_version)
        based_on = run.revision
        waiting = await self._decisions.waiting_of_run(principal.org_id, run.id)
        events = run.end(
            now=await self._clock.now(),
            waiting_decisions=waiting,
            reason=await self._text(principal, "reason", reason, NOTE_LIMIT) if reason and reason.strip() else None,
            by=principal.member_id,
            named_decisions=await self._waiting_named(principal.org_id, run.id) if waiting else (),
        )
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        for step in run.steps:
            if step.awaiting_approvals:
                await self._inbox.withdraw_step_approval_requests(run.org_id, step.id, RUN_ENDED)
        return run

    async def _waiting_named(self, org_id: uuid.UUID, run_id: uuid.UUID) -> list[str]:
        """How a refused end names the run's waiting decisions (R28.4): the newest three, each by its id and its
        question, framed as its asker's text, since the refusal reaches agents."""
        page = await self._decisions.list(
            org_id, PageRequest(NAMED_DECISIONS), run_id=run_id, states=(DecisionState.OPEN.value,)
        )
        askers = {d.question.author_member_id for d in page.items if d.question.author_member_id is not None}
        known = await self._identity.members(org_id, askers) if self._identity is not None and askers else {}
        named: list[str] = []
        for decision in page.items:
            question = decision.question
            asker = known.get(question.author_member_id) if question.author_member_id is not None else None
            name = asker.display_name if asker is not None else "unknown"
            named.append(f"{encode('dec', decision.id)} {frame(question.text, name, None, QUESTION_IN_REFUSAL)}")
        return named

    async def _ending_run(self, principal: Principal, run_id: uuid.UUID) -> ProgressRun:
        """The run's owner (or its own session) ends it, and so does a maintainer of its project (D453); an
        organization admin counts as one only through a role in the project, its team's or a grant's (D476, D164).
        A maintainer ending someone else's run changes that person's work: a token an agent holds needs its person
        (ADR 0044, R46.7)."""
        run = await self.writable_run(principal, run_id)
        if run.owner_member_id == principal.member_id or principal.session_id == run.session_id:
            return run
        member = principal.member_id
        maintainer = (
            member is not None
            and run.project_id is not None
            and member
            in await self._projects.members_with_role(
                principal.org_id, run.project_id, ProjectRole.MAINTAINER, among=[member]
            )
        )
        if not maintainer:
            raise Forbidden("Only the run's owner or a maintainer of its project ends it.")
        if not may_work_on(Actor.of(principal), Holder.person(run.owner_member_id)):
            run_ref = encode("run", run.id)
            raise PersonRequired(
                "Ending someone else's run changes their work: your person ends it.",
                console_path=f"/runs/{run_ref}",
                command=f'baton run end {run_ref} --reason "…"',
            )
        return run

    async def carry_run(self, principal: Principal, run_id: uuid.UUID, to_session: uuid.UUID) -> ProgressRun:
        """Another session of the owner carries the run (an orphaned run included), in the run's own project only
        (409 ``run-in-another-project``, D542). A delegated token carries only an orphaned run or a run of a session
        it acts in (D625): a run live in another session of its member's answers 404 like an unknown session, and
        stays where it is; the member's console carries from any session of hers (D615)."""
        run = await self.writable_run(principal, run_id)
        if run.owner_member_id != principal.member_id:
            raise Forbidden("Only the run's owner carries it.")
        if principal.service_account_id is not None and run.state is not RunState.ORPHANED and run.session_id:
            await self._sessions.member_scoped(principal, run.session_id)
        target = await self._sessions.member_scoped(principal, to_session)
        if not target.live:
            raise NotFound("session")
        await self._sessions.require_run_project(principal, run, target)
        based_on = run.revision
        events = run.carry(to_session=target.id, via="session")
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        return run

    async def post_note(self, principal: Principal, run_id: uuid.UUID, text: str, next_step: str | None) -> None:
        """A progress note of the run's session or lanes (journal ``run.note_posted``, the text in ``texts``)."""
        run = await self.writable_run(principal, run_id)
        try:
            if run.session_id is None:
                raise NotFound("session")
            await self._sessions.acting(principal, run.session_id)
        except NotFound:
            raise Forbidden("Notes come from the run's session or its lanes.") from None
        if not 1 <= len(text) <= NOTE_LIMIT:
            raise ValidationFailed("A note is 1 to 2,000 characters.", errors=[("/text", "length")])
        texts = [TextField("note", text, principal.member_id)]
        if next_step and next_step.strip():
            texts.append(TextField("next", next_step, principal.member_id))
        note = EntryDraft("run.note_posted", "run", run.id, {"after": run.after()}, tuple(texts))
        await self._record(principal, run.project_id, [note])

    async def list_runs(
        self,
        principal: Principal,
        page: PageRequest,
        *,
        project_id: uuid.UUID | None,
        session_id: uuid.UUID | None,
        state: str | None,
        owner_member_id: uuid.UUID | None,
        step_id: uuid.UUID | None = None,
        item_id: uuid.UUID | None = None,
        moment: AsOf | None = None,
    ) -> Page[ProgressRun]:
        """``step``: the one run that holds the step, when it passes the other filters and the reader may see it;
        an empty page otherwise, the same for an unknown step (D191, R1.5). ``item``: the runs of that item only, and
        the same empty page, with no cursor, when the reader may see none of a page of them (R1.5). As of
        ``moment``, the runs that matched then, as they stood then; who may see them is decided now."""
        visible = await self._require_visible(principal, project_id)
        if step_id is not None:
            site = (await self._runs.step_sites(principal.org_id, [step_id])).get(step_id)
            run = await self._runs.get(principal.org_id, site[0], moment=moment) if site is not None else None
            kept = run is not None and sees_run(principal, run, visible)
            if run is None or not kept or not _passes(run, project_id, session_id, state, owner_member_id, item_id):
                return Page([], None)
            return Page([run], None)
        found = await self._runs.list(
            principal.org_id,
            page,
            session_id=session_id,
            project_id=project_id,
            states=(state,) if state else None,
            owner_member_id=owner_member_id,
            item_id=item_id,
            seen=runs_seen_by(principal, visible),
            moment=moment,
        )
        kept = [run for run in found.items if sees_run(principal, run, visible)]
        if item_id is not None and not kept:
            # an item whose runs the reader may not see reads as an unknown one, no further page either (R1.5)
            return Page([], None)
        return Page(kept, found.next_cursor)

    async def _require_visible(self, principal: Principal, project_id: uuid.UUID | None) -> frozenset[uuid.UUID]:
        """The projects the caller may see; 404 when ``project_id`` is not one of them."""
        visible = await self._sessions.visible_projects(principal)
        if project_id is not None and (project_id not in visible or not principal.can_see_project(project_id)):
            raise NotFound("project")
        return visible

    # -- decisions ---------------------------------------------------------------------------------------------------

    async def open_decision(
        self,
        principal: Principal,
        *,
        question: str,
        options: Sequence[tuple[str, str]],
        recommended: str,
        mode: RunMode | None,
        run_id: uuid.UUID | None,
        project_id: uuid.UUID | None,
        addressee_member_id: uuid.UUID | None,
        approves_step_ids: tuple[uuid.UUID, ...] = (),
        due_at: dt.datetime | None = None,
        initiative_id: uuid.UUID | None = None,
    ) -> Decision:
        """Mode defaults to the run's; auto takes the recommendation at once, guided waits in its person's inbox
        (R28.7, R37.3). Steps it names need an approval before the run ends done (R28.4). ``due_at``, when the
        answer is needed by, is checked against the database's time and shown, never enforced (D748). A decision is
        asked in a run, a project or an initiative (``initiative_id``, AC-135), whose rules ``_asked_in_initiative``
        checks before anything is stored."""
        asked_in(run_id, project_id, initiative_id)
        if initiative_id is not None:
            await self._asked_in_initiative(principal, initiative_id, addressee_member_id)
        run = await self.run(principal, run_id) if run_id is not None else None
        if run is None and approves_step_ids:
            raise ValidationFailed("Only a decision of a run approves steps.", errors=[("/approves_steps", "no run")])
        if run is not None and project_id is not None and project_id != run.project_id:
            raise ValidationFailed(
                "A decision of a run is asked in the run's project.", errors=[("/project", "another project")]
            )
        project = run.project_id if run is not None else project_id
        await self._require_visible(principal, project)
        await self._sessions.refuse_marked_viewer(principal, project)
        chosen_mode = mode or (run.mode if run is not None else RunMode.AUTO)
        decision, events = Decision.open(
            org_id=principal.org_id,
            decision_id=uuid7(),
            question=await self._text(principal, "question", question, 300),
            options=options,
            recommended=recommended,
            mode=chosen_mode,
            now=await self._clock.now(),
            run_id=run_id,
            project_id=project,
            addressee_member_id=addressee_member_id
            or (run.owner_member_id if run and chosen_mode is RunMode.GUIDED else None),
            approves_step_ids=approves_step_ids,
            asked_by_session_id=principal.session_id,
            asked_by_lane_id=principal.lane_id,
            due_at=due_at,
            initiative_id=initiative_id,
        )
        if run is not None and approves_step_ids:
            based_on = run.revision
            run.require_approvals(approves_step_ids)
            await self._runs.save(run, based_on)
        await self._decisions.add(decision)
        await self._record_decision(principal, decision, events)
        if decision.waiting:
            await self._inbox.decision_waiting(decision, "A decision waits for you; the options are on it.")
        return decision

    async def _asked_in_initiative(
        self, principal: Principal, initiative_id: uuid.UUID, addressee_member_id: uuid.UUID | None
    ) -> None:
        """Asking in an initiative takes a contributor or maintainer role in one of its member projects: 404 for an
        initiative the caller cannot see, as for an unknown one, 403 without the role. Its addressee reads one of its
        member projects, else 422 at /addressee, so the inbox never marks an item with an initiative its reader
        cannot open."""
        if self._initiatives is None:
            raise RuntimeError("the runs were built without the initiatives' readers")
        await self._initiatives.require_member(principal, initiative_id)
        if addressee_member_id is not None and not await self._initiatives.read_by(
            principal.org_id, addressee_member_id, initiative_id
        ):
            raise ValidationFailed(
                "The addressee of a decision asked in an initiative reads one of its projects.",
                errors=[("/addressee", "reads none of the initiative's projects")],
            )

    async def _record_decision(self, principal: Principal, decision: Decision, events: Sequence[EntryDraft]) -> None:
        """A decision's entries go to the chain of the initiative it was asked in, with no project; any other
        decision's to its project's chain, or the organization's."""
        if decision.initiative_id is None:
            await self._record(principal, decision.project_id, events)
        elif events:
            chain = ChainRef.initiative(decision.initiative_id)
            await self._journal.record(principal.org_id, chain, events, principal.attribution(), project_id=None)

    async def decision(self, principal: Principal, decision_id: uuid.UUID, *, moment: AsOf | None = None) -> Decision:
        """The decision the reader may see now; as of ``moment``, as it stood then (404 ``did_not_exist_as_of`` when
        it was asked after it)."""
        decision = await self._decisions.get(principal.org_id, decision_id)
        if decision is None or not await self._sees_decision(principal, decision):
            raise NotFound("decision")
        if moment is None:
            return decision
        past = await self._decisions.get(principal.org_id, decision_id, moment=moment)
        if past is None:
            raise NotFound.did_not_exist("decision", moment.committed_at)
        return past

    async def _sees_decision(self, principal: Principal, decision: Decision) -> bool:
        if decision.initiative_id is None:
            return self._may_see_decision(principal, decision, await self._sessions.visible_projects(principal))
        return self._may_see_decision(principal, decision, frozenset(), await self._readable_initiatives(principal))

    async def _readable_initiatives(self, principal: Principal) -> frozenset[uuid.UUID]:
        return await self._initiatives.readable(principal) if self._initiatives is not None else frozenset()

    @staticmethod
    def _may_see_decision(
        principal: Principal,
        decision: Decision,
        visible: frozenset[uuid.UUID],
        initiatives: frozenset[uuid.UUID] = frozenset(),
    ) -> bool:
        """Its addressee sees it. A decision asked in an initiative is seen by whoever reads one of its member
        projects now (``initiatives``, the initiatives the reader may read); any other as ``sees`` decides by its
        project (``visible``, the reader's projects) and its asker."""
        if principal.member_id is not None and principal.member_id == decision.addressee_member_id:
            return True
        if decision.initiative_id is not None:
            return decision.initiative_id in initiatives
        return sees(principal, decision.project_id, decision.question.author_member_id, visible)

    async def decide(
        self, principal: Principal, decision_id: uuid.UUID, letter: str, *, base_version: int | None = None
    ) -> Decision:
        decision = await self.decision(principal, decision_id)
        if principal.member_id is None:
            raise Forbidden("A member decides.")
        await self._refuse_viewer_of_decision(principal, decision)
        require_version(decision.version, base_version)
        based_on = decision.version
        as_person = channel_of(principal) is not Channel.AGENT
        now = await self._clock.now()
        events = decision.decide(letter=letter, by=principal.member_id, as_person=as_person, now=now)
        await self._decisions.save(decision, based_on)
        await self._record_decision(principal, decision, events)
        await self._inbox.decision_answered(decision)
        return decision

    async def _refuse_viewer_of_decision(self, principal: Principal, decision: Decision) -> None:
        """Taking or withdrawing a decision refuses viewers (``Principal.viewer_refused``): a viewer of the project it
        was asked in, or, for one asked in an initiative, a viewer of every member project (403, role viewer). A
        caller who reads none of the initiative's projects now is no viewer of it: the addressee rule decides, as it
        does for a project the caller no longer sees."""
        if decision.initiative_id is None:
            await self._sessions.refuse_marked_viewer(principal, decision.project_id)
            return
        if self._initiatives is None:
            raise RuntimeError("the runs were built without the initiatives' readers")
        if principal.viewer_refused and await self._initiatives.views_only(principal, decision.initiative_id):
            raise Forbidden(
                "You view this initiative's projects, so you cannot change it.",
                extensions={"role": ProjectRole.VIEWER.value},
            )

    async def withdraw_decision(self, principal: Principal, decision_id: uuid.UUID, reason: str) -> Decision:
        """The asking session, the run's owner or an admin withdraws an open decision, with a reason."""
        decision = await self.decision(principal, decision_id)
        await self._refuse_viewer_of_decision(principal, decision)
        owner = None
        if decision.run_id is not None:
            run = await self._runs.get(principal.org_id, decision.run_id)
            owner = run.owner_member_id if run is not None else None
        asker = principal.session_id is not None and decision.asked_by_session_id == principal.session_id
        if not asker and owner != principal.member_id and principal.org_role is not OrgRole.ADMIN:
            raise Forbidden("Only the asking session, the run's owner or an admin withdraws a decision.")
        based_on = decision.version
        events = decision.withdraw(TextField("reason", reason, principal.member_id))
        await self._decisions.save(decision, based_on)
        await self._record_decision(principal, decision, events)
        await self._inbox.decision_answered(decision)
        return decision

    async def list_decisions(
        self,
        principal: Principal,
        page: PageRequest,
        *,
        project_id: uuid.UUID | None,
        run_id: uuid.UUID | None,
        state: str | None,
        addressee_member_id: uuid.UUID | None,
        moment: AsOf | None = None,
    ) -> Page[Decision]:
        """The decisions the reader may see; as of ``moment``, those of then, as they stood. With neither a project
        nor a run, the decisions of initiatives are read only for the initiatives the reader may read and for the
        reader as their addressee, so the list reads no other initiative's."""
        visible = await self._require_visible(principal, project_id)
        if run_id is not None:
            await self.run(principal, run_id, moment=moment)
        in_initiatives = project_id is None and run_id is None
        initiatives = await self._readable_initiatives(principal) if in_initiatives else frozenset[uuid.UUID]()
        found = await self._decisions.list(
            principal.org_id,
            page,
            run_id=run_id,
            addressee_member_id=addressee_member_id,
            project_id=project_id,
            states=(state,) if state else None,
            moment=moment,
            seen=DecisionsSeen(initiatives, principal.member_id) if in_initiatives else None,
        )
        return Page(
            [d for d in found.items if self._may_see_decision(principal, d, visible, initiatives)], found.next_cursor
        )

    # -- messages ----------------------------------------------------------------------------------------------------

    async def send_message(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        *,
        kind: str,
        text: str,
        to_lane_id: uuid.UUID | None = None,
        to_member_id: uuid.UUID | None = None,
        in_reply_to: uuid.UUID | None = None,
    ) -> RunMessage:
        """R28.8: shown to the receiver until acknowledged; the run's session gets a notice when it is not the
        sender."""
        run = await self.writable_run(principal, run_id)
        message, event = RunMessage.send(
            org_id=principal.org_id,
            message_id=uuid7(),
            run_id=run.id,
            kind=kind,
            text=await self._text(principal, "message", text, 65_536),
            now=await self._clock.now(),
            from_session_id=principal.session_id,
            from_lane_id=principal.lane_id,
            from_member_id=principal.member_id,
            to_lane_id=to_lane_id,
            to_member_id=to_member_id,
            in_reply_to=in_reply_to,
        )
        await self._messages.add(message)
        await self._record(principal, run.project_id, [event])
        if run.session_id is not None and run.session_id != principal.session_id:
            await self._sessions.add_notice(
                principal.org_id,
                run.session_id,
                "message",
                f"baton: a {kind} arrived on your run",
                encode("msg", message.id),
            )
        return message

    async def messages(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        page: PageRequest,
        *,
        unacknowledged: bool,
        to_lane_id: uuid.UUID | None,
        moment: AsOf | None = None,
    ) -> Page[RunMessage]:
        """The run's messages, oldest first; as of ``moment``, those sent by then, acknowledged as they stood."""
        run = await self.run(principal, run_id, moment=moment)
        return await self._messages.of_run(
            principal.org_id, run.id, page, unacknowledged=unacknowledged, to_lane_id=to_lane_id, moment=moment
        )

    async def acknowledge_message(self, principal: Principal, message_id: uuid.UUID) -> RunMessage:
        message = await self._messages.get(principal.org_id, message_id)
        if message is None:
            raise NotFound("message")
        run = await self.writable_run(principal, message.run_id)
        addressed = (
            message.to_member_id == principal.member_id
            or (message.to_lane_id is not None and message.to_lane_id == principal.lane_id)
            or (
                message.to_member_id is None
                and message.to_lane_id is None
                and run.owner_member_id == principal.member_id
            )
        )
        if not addressed:
            raise NotFound("message")
        events = message.acknowledge(await self._clock.now())
        await self._messages.save(message)
        await self._record(principal, run.project_id, events)
        return message


def in_runs_session(principal: Principal, run: ProgressRun) -> bool:
    """Whether the caller acts in the run's session: never for a run whose session the journal's retention removed."""
    return principal.session_id is not None and principal.session_id == run.session_id


def runs_seen_by(principal: Principal, visible: frozenset[uuid.UUID]) -> RunsSeen:
    """``sees_run``'s rule for a list to read in its query: admins and auditors every run; the projects the caller
    reads (``visible``, as far as its token reaches); in no project, the member's own runs, and their open steps'
    runs except through a token limited to some projects."""
    if principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR):
        return RunsSeen(every=True)
    projects = frozenset(project for project in visible if principal.can_see_project(project))
    return RunsSeen(projects=projects, member_id=principal.member_id, responsible=principal.project_ids is None)


def _assignee(holder: Holder | None) -> AssigneeSpec | None:
    """The request form of a holder: its lane, agent, team or person."""
    if holder is None:
        return None
    if holder.kind is HolderKind.LANE:
        return AssigneeSpec(lane_id=holder.lane_id)
    if holder.kind is HolderKind.AGENT:
        return AssigneeSpec(agent_id=holder.agent_id)
    if holder.kind is HolderKind.TEAM:
        return AssigneeSpec(team_id=holder.team_id)
    return AssigneeSpec(member_id=holder.member_id)


def _passes(
    run: ProgressRun,
    project_id: uuid.UUID | None,
    session_id: uuid.UUID | None,
    state: str | None,
    owner_member_id: uuid.UUID | None,
    item_id: uuid.UUID | None = None,
) -> bool:
    """``listRuns``' other filters on one run, as the run list applies them."""
    return (
        (item_id is None or run.item_id == item_id)
        and (project_id is None or run.project_id == project_id)
        and (session_id is None or run.session_id == session_id)
        and (state is None or run.state.value == state)
        and (owner_member_id is None or run.owner_member_id == owner_member_id)
    )
