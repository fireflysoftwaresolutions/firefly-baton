"""Activities, progress runs, steps, decisions and run messages (R28, R37.7)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from baton_server.execution.application.ports import (
    ActivityRepository,
    DecisionRepository,
    MessageRepository,
    RunRepository,
)
from baton_server.execution.application.sessions import SessionService
from baton_server.execution.domain.work import Activity, Decision, ProgressRun, RunMessage, RunMode, Step
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.kernel.versions import require_version


class RunService:
    def __init__(
        self,
        sessions: SessionService,
        activities: ActivityRepository,
        runs: RunRepository,
        decisions: DecisionRepository,
        messages: MessageRepository,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._sessions = sessions
        self._activities = activities
        self._runs = runs
        self._decisions = decisions
        self._messages = messages
        self._journal = journal
        self._clock = clock

    async def _record(self, principal: Principal, project_id: uuid.UUID | None, events: Sequence[DomainEvent]) -> None:
        if events:
            chain = ChainRef.project(project_id) if project_id else ChainRef.organization(principal.org_id)
            await self._journal.record(principal.org_id, chain, events, principal.attribution(), project_id=project_id)

    async def _session_id(self, principal: Principal, given: uuid.UUID | None) -> uuid.UUID:
        if given is not None:
            return (await self._sessions.own(principal, given)).id
        if principal.session_id is None:
            from baton_protocol.problems import ProblemType
            from baton_server.shared.kernel.errors import ValidationFailed

            raise ValidationFailed(
                "Name the session, or call with its session token.", slug=ProblemType.SESSION_REQUIRED
            )
        return principal.session_id

    # -- activities
    async def start_activity(
        self,
        principal: Principal,
        *,
        item_id: uuid.UUID,
        title: str,
        project_id: uuid.UUID | None,
        session_id: uuid.UUID | None = None,
        lane_id: uuid.UUID | None = None,
        step_id: uuid.UUID | None = None,
    ) -> Activity:
        owner = await self._session_id(principal, session_id)
        activity, event = Activity.start(
            org_id=principal.org_id,
            activity_id=uuid7(),
            session_id=owner,
            item_id=item_id,
            title=title,
            now=await self._clock.now(),
            lane_id=lane_id,
            step_id=step_id,
        )
        await self._activities.add(activity)
        await self._record(principal, project_id, [event])
        return activity

    async def transition_activity(
        self, principal: Principal, activity_id: uuid.UUID, event: str, *, project_id: uuid.UUID | None
    ) -> Activity:
        """The session moves its activity; an admin may abandon it."""
        activity = await self._activities.get(principal.org_id, activity_id)
        if activity is None:
            raise NotFound("activity")
        if activity.session_id != principal.session_id and not (
            event == "abandon" and principal.org_role is OrgRole.ADMIN
        ):
            raise NotFound("activity")
        fact = activity.transition(event, await self._clock.now())
        await self._activities.save(activity)
        await self._record(principal, project_id, [fact])
        return activity

    # -- runs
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
        """At most one live run per session (the database index enforces it too)."""
        owner = await self._session_id(principal, session_id)
        if principal.member_id is None:
            raise Forbidden("A run belongs to a member.")
        if await self._runs.live_of_session(principal.org_id, owner) is not None:
            from baton_protocol.problems import ProblemType
            from baton_server.shared.kernel.errors import Conflict

            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED, "This session already has a live run; end or carry it first."
            )
        run, started = ProgressRun.start(
            org_id=principal.org_id,
            run_id=uuid7(),
            session_id=owner,
            owner_member_id=principal.member_id,
            goal=goal,
            now=await self._clock.now(),
            project_id=project_id,
            mode=mode,
            kind_of_work=kind_of_work,
            estimate_minutes=estimate_minutes,
        )
        events = [started, *run.add_steps(steps)] if steps else [started]
        run.version = 1
        if steps:
            events[0] = started.with_payload(steps=len(run.steps))
        await self._runs.add(run)
        await self._record(principal, project_id, events)
        return run

    async def run(self, principal: Principal, run_id: uuid.UUID) -> ProgressRun:
        run = await self._runs.get(principal.org_id, run_id)
        if run is None:
            raise NotFound("run")
        if (
            run.owner_member_id != principal.member_id
            and run.project_id is not None
            and not principal.can_see_project(run.project_id)
        ):
            raise NotFound("run")
        return run

    async def _owned_run(self, principal: Principal, run_id: uuid.UUID) -> ProgressRun:
        run = await self.run(principal, run_id)
        if run.owner_member_id != principal.member_id and principal.session_id != run.session_id:
            raise Forbidden("Only the run's owner changes it.")
        return run

    async def add_steps(self, principal: Principal, run_id: uuid.UUID, steps: Sequence[Step]) -> ProgressRun:
        run = await self._owned_run(principal, run_id)
        based_on = run.version
        events = run.add_steps(steps)
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        return run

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
    ) -> ProgressRun:
        run = await self._owned_run(principal, run_id)
        step = run.step(step_id)
        if base_version is not None:
            require_version(step.version, base_version)
        based_on = run.version
        events = run.transition_step(
            step_id,
            event,
            now=await self._clock.now(),
            glyph=glyph,
            text=TextField("evidence", text, principal.member_id) if text else None,
            results=results,
            reason=TextField("reason", reason, principal.member_id) if reason else None,
        )
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        return run

    async def end_run(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        *,
        reason: str | None,
        base_version: int | None,
        active_minutes: float,
    ) -> ProgressRun:
        run = await self._owned_run(principal, run_id)
        if base_version is not None:
            require_version(run.version, base_version)
        based_on = run.version
        waiting = await self._decisions.waiting_of_run(principal.org_id, run.id)
        events = run.end(
            now=await self._clock.now(),
            waiting_decisions=waiting,
            reason=TextField("reason", reason, principal.member_id) if reason else None,
            active_minutes=active_minutes,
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
        based_on = run.version
        events = run.carry(to_session=target.id, via="session")
        await self._runs.save(run, based_on)
        await self._record(principal, run.project_id, events)
        return run

    async def post_note(self, principal: Principal, run_id: uuid.UUID, text: str) -> None:
        run = await self._owned_run(principal, run_id)
        if not 1 <= len(text) <= 2000:
            from baton_server.shared.kernel.errors import ValidationFailed

            raise ValidationFailed("A note is 1 to 2,000 characters.", errors=[("/text", "length")])
        await self._record(
            principal,
            run.project_id,
            [DomainEvent("run.note_posted", "run", run.id, {}, (TextField("note", text, principal.member_id),))],
        )

    async def list_runs(
        self, principal: Principal, page: PageRequest, *, session_id: uuid.UUID | None = None
    ) -> Page[ProgressRun]:
        return await self._runs.list(
            principal.org_id, page, session_id=session_id, member_id=None if session_id else principal.member_id
        )

    # -- decisions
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
        """Mode defaults to the run's; auto takes the recommendation at once (R28.7)."""
        run = await self.run(principal, run_id) if run_id is not None else None
        chosen_mode = mode or (run.mode if run is not None else RunMode.AUTO)
        decision, events = Decision.open(
            org_id=principal.org_id,
            decision_id=uuid7(),
            question=question,
            options=options,
            recommended=recommended,
            mode=chosen_mode,
            now=await self._clock.now(),
            author_member_id=principal.member_id,
            run_id=run_id,
            project_id=project_id or (run.project_id if run else None),
            addressee_member_id=addressee_member_id
            or (run.owner_member_id if run and chosen_mode is RunMode.GUIDED else None),
            approves_step_ids=approves_step_ids,
            asked_by_session_id=principal.session_id,
            asked_by_lane_id=principal.lane_id,
        )
        await self._decisions.add(decision)
        await self._record(principal, decision.project_id, events)
        return decision

    async def decide(
        self, principal: Principal, decision_id: uuid.UUID, letter: str, *, base_version: int | None = None
    ) -> Decision:
        decision = await self._decisions.get(principal.org_id, decision_id)
        if decision is None or principal.member_id is None:
            raise NotFound("decision")
        if base_version is not None:
            require_version(decision.version, base_version)
        based_on = decision.version
        events = decision.decide(letter=letter, by=principal.member_id, now=await self._clock.now())
        if decision.approves_step_ids and decision.run_id and decision.chosen == decision.recommended:
            run = await self._runs.get(principal.org_id, decision.run_id)
            if run is not None:
                run_version = run.version
                for step_id in decision.approves_step_ids:
                    run.approve_step(step_id)
                await self._runs.save(run, run_version)
        await self._decisions.save(decision, based_on)
        await self._record(principal, decision.project_id, events)
        return decision

    async def withdraw_decision(self, principal: Principal, decision_id: uuid.UUID) -> Decision:
        decision = await self._decisions.get(principal.org_id, decision_id)
        if decision is None:
            raise NotFound("decision")
        if decision.asked_by_session_id != principal.session_id and principal.org_role is not OrgRole.ADMIN:
            raise Forbidden("Only the asking session or an admin withdraws a decision.")
        based_on = decision.version
        events = decision.withdraw()
        await self._decisions.save(decision, based_on)
        await self._record(principal, decision.project_id, events)
        return decision

    # -- messages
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
        run = await self.run(principal, run_id)
        message, event = RunMessage.send(
            org_id=principal.org_id,
            message_id=uuid7(),
            run_id=run.id,
            kind=kind,
            text=text,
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
                principal.org_id, run.session_id, "message", f"baton: a {kind} arrived on your run"
            )
        return message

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
