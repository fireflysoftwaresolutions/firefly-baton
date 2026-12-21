"""Activities, progress runs, steps, decisions and run messages (R28, R37.3, R37.7).

Each method runs in the unit of work its handler opened and records one journal entry per fact in that unit.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pyfly.container import service

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.execution.application.ports import (
    ActivityRepository,
    DecisionRepository,
    InboxGateway,
    ItemDirectory,
    LedgerGateway,
    MessageRepository,
    RunRepository,
    samples_of,
)
from baton_server.execution.application.sessions import SessionService, sees
from baton_server.execution.domain.calibration import Calibration, calibrate
from baton_server.execution.domain.work import (
    KEEP,
    Activity,
    Decision,
    Keep,
    ProgressRun,
    RunMessage,
    RunMode,
    Step,
)
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.kernel.versions import require_version

NOTE_LIMIT = 2000


@dataclass(frozen=True, slots=True)
class StepChanges:
    """``updateStep``: each field left as ``KEEP`` stays as it is."""

    name: str | Keep = KEEP
    estimate_minutes: int | Keep | None = KEEP
    assignee_member_id: uuid.UUID | Keep | None = KEEP
    assignee_agent_id: uuid.UUID | Keep | None = KEEP
    assignee_lane_id: uuid.UUID | Keep | None = KEEP
    scope_patterns: tuple[str, ...] | Keep = KEEP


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
    ) -> None:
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
        if events:
            chain = ChainRef.project(project_id) if project_id else ChainRef.organization(principal.org_id)
            await self._journal.record(principal.org_id, chain, events, principal.attribution(), project_id=project_id)

    async def _text(self, principal: Principal, field: str, text: str, limit: int) -> TextField:
        """A free text stored for the record that references it, so the record and its entry share one row."""
        return await self._journal.store_text(
            principal.org_id, field, text, author_member_id=principal.member_id, limit=limit
        )

    async def _session_id(self, principal: Principal, given: uuid.UUID | None) -> uuid.UUID:
        if given is not None:
            return (await self._sessions.own(principal, given)).id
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
        return activity

    async def activity(self, principal: Principal, activity_id: uuid.UUID) -> Activity:
        activity = await self._activities.get(principal.org_id, activity_id)
        if activity is None:
            raise NotFound("activity")
        await self._sessions.visible(principal, activity.session_id)
        return activity

    async def transition_activity(self, principal: Principal, activity_id: uuid.UUID, event: str) -> Activity:
        """The session moves its activity; an admin may abandon it."""
        activity = await self._activities.get(principal.org_id, activity_id)
        if activity is None:
            raise NotFound("activity")
        try:
            session = await self._sessions.own(principal, activity.session_id)
        except NotFound:
            if not (event == "abandon" and principal.org_role is OrgRole.ADMIN):
                raise NotFound("activity") from None
            session = await self._sessions.visible(principal, activity.session_id)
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
    ) -> Page[Activity]:
        item_id = await self.item_id(principal, item) if item is not None else None
        if session_id is not None:
            await self._sessions.visible(principal, session_id)
        found = await self._activities.list(
            principal.org_id, page, item_id=item_id, session_id=session_id, states=(state,) if state else None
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
        """R28.9: the last 20 finished runs of the project and kind of work, hidden from others under 3 people."""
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
    ) -> ProgressRun:
        """At most one live run per session (the database index enforces it too); ``run.started`` names the
        calibration shown for the run's kind of work."""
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
        calibration = await self.calibration(
            principal, project_id=project, kind_of_work=kind_of_work, estimate=estimate_minutes
        )
        run, events = ProgressRun.start(
            org_id=principal.org_id,
            run_id=uuid7(),
            session_id=owner.id,
            owner_member_id=principal.member_id,
            goal=await self._text(principal, "goal", goal, 2000),
            now=await self._clock.now(),
            project_id=project,
            mode=mode,
            kind_of_work=kind_of_work,
            estimate_minutes=estimate_minutes,
            steps=steps,
            calibration_ratio=calibration.median_ratio,
        )
        await self._runs.add(run)
        await self._record(principal, project, events)
        return run

    async def run(self, principal: Principal, run_id: uuid.UUID) -> ProgressRun:
        run = await self._runs.get(principal.org_id, run_id)
        if run is None:
            raise NotFound("run")
        if not sees(principal, run.project_id, run.owner_member_id, await self._sessions.visible_projects(principal)):
            raise NotFound("run")
        return run

    async def _owned_run(self, principal: Principal, run_id: uuid.UUID) -> ProgressRun:
        run = await self.run(principal, run_id)
        if run.owner_member_id != principal.member_id and principal.session_id != run.session_id:
            raise Forbidden("Only the run's owner changes it.")
        return run

    async def add_steps(self, principal: Principal, run_id: uuid.UUID, steps: Sequence[Step]) -> list[Step]:
        run = await self._owned_run(principal, run_id)
        based_on = run.version
        events = run.add_steps(steps)
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        return list(steps)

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
        run = await self._owned_run(principal, run_id)
        step = run.step(step_id)
        require_version(step.version, base_version)
        based_on = run.version
        events = run.update_step(
            step_id,
            name=changes.name,
            estimate_minutes=changes.estimate_minutes,
            assignee_member_id=changes.assignee_member_id,
            assignee_agent_id=changes.assignee_agent_id,
            assignee_lane_id=changes.assignee_lane_id,
            scope_patterns=changes.scope_patterns,
            reason=TextField("reason", why, principal.member_id) if why and why.strip() else None,
        )
        if events:
            await self._runs.save(run, based_on)
            await self._record(principal, run.project_id, events)
        return run, step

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
    ) -> tuple[ProgressRun, Step]:
        """The assignee or the run's owner moves a step."""
        run = await self.run(principal, run_id)
        step = run.step(step_id)
        assignee = principal.member_id is not None and step.assignee_member_id == principal.member_id
        lane = principal.lane_id is not None and step.assignee_lane_id == principal.lane_id
        if (
            not (assignee or lane)
            and run.owner_member_id != principal.member_id
            and principal.session_id != run.session_id
        ):
            raise Forbidden("Only the step's assignee or the run's owner moves the step.")
        if base_version is not None:
            require_version(step.version, base_version)
        based_on = run.version
        events = run.transition_step(
            step_id,
            event,
            now=await self._clock.now(),
            glyph=glyph,
            text=await self._text(principal, "evidence", text, NOTE_LIMIT) if text else None,
            results=results,
            reason=await self._text(principal, "reason", reason, NOTE_LIMIT) if reason else None,
        )
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        return run, step

    async def approve_step(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        *,
        evidence: Sequence[uuid.UUID],
        reason: str | None,
        covers_version: int | None,
        session_id: uuid.UUID | None,
    ) -> Mapping[str, Any]:
        """The ledger applies its approval rules and records the approval; the step counts as approved (R28.4)."""
        run = await self.run(principal, run_id)
        step = run.step(step_id)
        if not step.state.closed:
            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED,
                "A step is approved once it is closed.",
                extensions={"allowed_transitions": ["close"]},
            )
        acting = (
            (await self._sessions.own(principal, session_id)).id if session_id is not None else principal.session_id
        )
        approval = await self._ledger.approve_step(
            principal,
            run=run,
            step_id=step_id,
            evidence=evidence,
            reason=reason,
            covers_version=covers_version,
            acting_session_id=acting,
        )
        return approval

    async def end_run(
        self, principal: Principal, run_id: uuid.UUID, *, reason: str | None, base_version: int | None
    ) -> ProgressRun:
        run = await self._owned_run(principal, run_id)
        if base_version is not None:
            require_version(run.version, base_version)
        based_on = run.version
        waiting = await self._decisions.waiting_of_run(principal.org_id, run.id)
        events = run.end(
            now=await self._clock.now(),
            waiting_decisions=waiting,
            reason=await self._text(principal, "reason", reason, NOTE_LIMIT) if reason and reason.strip() else None,
        )
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        return run

    async def carry_run(self, principal: Principal, run_id: uuid.UUID, to_session: uuid.UUID) -> ProgressRun:
        """Another session of the owner carries the run (an orphaned run included)."""
        run = await self.run(principal, run_id)
        if run.owner_member_id != principal.member_id:
            raise Forbidden("Only the run's owner carries it.")
        target = await self._sessions.own(principal, to_session)
        if not target.live:
            raise NotFound("session")
        based_on = run.version
        events = run.carry(to_session=target.id, via="session")
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        return run

    async def post_note(self, principal: Principal, run_id: uuid.UUID, text: str, next_step: str | None) -> None:
        """A progress note of the run's session or lanes (journal ``run.note_posted``, the text in ``texts``)."""
        run = await self.run(principal, run_id)
        try:
            await self._sessions.own(principal, run.session_id)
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
    ) -> Page[ProgressRun]:
        visible = await self._require_visible(principal, project_id)
        found = await self._runs.list(
            principal.org_id,
            page,
            session_id=session_id,
            project_id=project_id,
            states=(state,) if state else None,
            owner_member_id=owner_member_id,
        )
        return Page(
            [run for run in found.items if sees(principal, run.project_id, run.owner_member_id, visible)],
            found.next_cursor,
        )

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
    ) -> Decision:
        """Mode defaults to the run's; auto takes the recommendation at once, guided waits in its person's inbox
        (R28.7, R37.3). Steps it names need an approval before the run ends done (R28.4)."""
        run = await self.run(principal, run_id) if run_id is not None else None
        if run is None and approves_step_ids:
            raise ValidationFailed("Only a decision of a run approves steps.", errors=[("/approves_steps", "no run")])
        project = project_id or (run.project_id if run else None)
        await self._require_visible(principal, project)
        chosen_mode = mode or (run.mode if run is not None else RunMode.AUTO)
        decision, events = Decision.open(
            org_id=principal.org_id,
            decision_id=uuid7(),
            question=await self._text(principal, "question", question, 300),
            options=options,
            recommended=recommended,
            mode=chosen_mode,
            now=await self._clock.now(),
            author_member_id=principal.member_id,
            run_id=run_id,
            project_id=project,
            addressee_member_id=addressee_member_id
            or (run.owner_member_id if run and chosen_mode is RunMode.GUIDED else None),
            approves_step_ids=approves_step_ids,
            asked_by_session_id=principal.session_id,
            asked_by_lane_id=principal.lane_id,
        )
        if run is not None and approves_step_ids:
            based_on = run.version
            run.require_approvals(approves_step_ids)
            await self._runs.save(run, based_on)
        await self._decisions.add(decision)
        await self._record(principal, decision.project_id, events)
        if decision.waiting:
            await self._inbox.decision_waiting(decision, "A decision waits for you; the options are on it.")
        return decision

    async def decision(self, principal: Principal, decision_id: uuid.UUID) -> Decision:
        decision = await self._decisions.get(principal.org_id, decision_id)
        if decision is None or not self._may_see_decision(
            principal, decision, await self._sessions.visible_projects(principal)
        ):
            raise NotFound("decision")
        return decision

    @staticmethod
    def _may_see_decision(principal: Principal, decision: Decision, visible: frozenset[uuid.UUID]) -> bool:
        if principal.member_id is not None and principal.member_id == decision.addressee_member_id:
            return True
        return sees(principal, decision.project_id, decision.question.author_member_id, visible)

    async def decide(
        self, principal: Principal, decision_id: uuid.UUID, letter: str, *, base_version: int | None = None
    ) -> Decision:
        decision = await self.decision(principal, decision_id)
        if principal.member_id is None:
            raise Forbidden("A member decides.")
        require_version(decision.version, base_version)
        based_on = decision.version
        events = decision.decide(letter=letter, by=principal.member_id, now=await self._clock.now())
        await self._decisions.save(decision, based_on)
        await self._record(principal, decision.project_id, events)
        return decision

    async def withdraw_decision(self, principal: Principal, decision_id: uuid.UUID, reason: str) -> Decision:
        """The asking session, the run's owner or an admin withdraws an open decision, with a reason."""
        decision = await self.decision(principal, decision_id)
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
        await self._record(principal, decision.project_id, events)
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
    ) -> Page[Decision]:
        visible = await self._require_visible(principal, project_id)
        if run_id is not None:
            await self.run(principal, run_id)
        found = await self._decisions.list(
            principal.org_id,
            page,
            run_id=run_id,
            addressee_member_id=addressee_member_id,
            project_id=project_id,
            states=(state,) if state else None,
        )
        return Page([d for d in found.items if self._may_see_decision(principal, d, visible)], found.next_cursor)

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
        run = await self.run(principal, run_id)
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
        if run.session_id != principal.session_id:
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
    ) -> Page[RunMessage]:
        run = await self.run(principal, run_id)
        return await self._messages.of_run(
            principal.org_id, run.id, page, unacknowledged=unacknowledged, to_lane_id=to_lane_id
        )

    async def acknowledge_message(self, principal: Principal, message_id: uuid.UUID) -> RunMessage:
        message = await self._messages.get(principal.org_id, message_id)
        if message is None:
            raise NotFound("message")
        run = await self.run(principal, message.run_id)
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
