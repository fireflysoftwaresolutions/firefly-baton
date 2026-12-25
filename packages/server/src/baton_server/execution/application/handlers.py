"""Execution's command and query handlers on pyfly's buses.

Each handler is one unit of work: commands in READ COMMITTED (the command gateway retries a serialization failure,
a deadlock or a lock timeout around the whole unit, with the idempotency key in it), queries read-only. A handler
sends the message on to its service and answers the contract's body. The heartbeat is the one handler that opens
more than one unit: the session row first, then each renewed work item lock in a unit of its own (claims.md P4).
"""

from __future__ import annotations

import uuid
from typing import Any, cast

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_protocol.problems import ProblemType
from baton_server.execution.application.commands import (
    AckRunMessage,
    AddSteps,
    ApproveStep,
    AssignStep,
    Body,
    CarryRun,
    CreateDecision,
    Decide,
    EndLane,
    EndRun,
    EndSession,
    GetActivity,
    GetBriefing,
    GetCalibration,
    GetDecision,
    GetPresence,
    GetRun,
    GetSession,
    HeartbeatSession,
    IdleDirectSessions,
    ListActivities,
    ListDecisions,
    ListRunMessages,
    ListRuns,
    ListSessionLog,
    ListSessions,
    ListStepCheckpoints,
    PostActivityCheckpoint,
    PostCheckpoint,
    PostRunNote,
    PostStatusBlock,
    ReassignStep,
    ResolveSession,
    ResumeStep,
    SendRunMessage,
    StartActivity,
    StartLane,
    StartPlaybookRun,
    StartRun,
    TakeNotices,
    TakeStep,
    TouchSession,
    TransitionActivity,
    TransitionStep,
    UpdateStep,
    WithdrawDecision,
    WriteSessionLogLine,
)
from baton_server.execution.application.playbooks import PlaybookRuns
from baton_server.execution.application.ports import (
    DecisionRepository,
    ItemDirectory,
    KnowledgeGateway,
    SessionRepository,
)
from baton_server.execution.application.runs import RunService
from baton_server.execution.application.sessions import WITHHELD, SessionService, SessionWork
from baton_server.execution.application.takes import StepTakes
from baton_server.execution.application.views import (
    Representations,
    calibration_body,
    heartbeat_body,
    lane_body,
    notice_body,
    present,
    started_run_body,
)
from baton_server.execution.domain.sessions import Session
from baton_server.execution.domain.work import ProgressRun, Step
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.assignment import DIRECT_HOST
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.principal import Principal


def page(items: list[Body], next_cursor: str | None) -> Body:
    return {"items": items, "next_cursor": next_cursor}


@service
class RunViews:
    """A run's body needs its waiting decisions, the calibration of its kind of work and its steps' details: each
    step's last checkpoint and, for a playbook step, what it still needs and its marks."""

    def __init__(
        self,
        runs: RunService,
        decisions: DecisionRepository,
        views: Representations,
        clock: DatabaseClock,
        playbooks: PlaybookRuns | None = None,
    ) -> None:
        self._runs = runs
        self._decisions = decisions
        self._views = views
        self._clock = clock
        self._playbooks = playbooks

    async def steps(self, principal: Principal, run: ProgressRun, steps: list[Step]) -> list[Body]:
        details = await self._playbooks.step_details(principal, run, steps) if self._playbooks is not None else {}
        return await self._views.steps(principal.org_id, run, steps, await self._clock.now(), details)

    async def bodies(self, principal: Principal, runs: list[ProgressRun], *, moment: AsOf | None = None) -> list[Body]:
        """Run bodies; as of ``moment``, at its commit time with the decisions waiting then and the pinned version's
        withdrawal as it stood then. The calibration of a kind of work and a step's details are read as they are
        now."""
        org_id = principal.org_id
        waiting = {
            run.id: await self._decisions.waiting_of_run(org_id, run.id, moment=moment) for run in runs if run.live
        }
        ratios: dict[uuid.UUID, float | None] = {}
        calibrations: dict[tuple[uuid.UUID | None, str | None], float | None] = {}
        for run in runs:
            if not run.live:
                continue
            key = (run.project_id, run.kind_of_work)
            if key not in calibrations:
                found = await self._runs.calibration(
                    principal, project_id=run.project_id, kind_of_work=run.kind_of_work, estimate=None
                )
                calibrations[key] = found.median_ratio
            ratios[run.id] = calibrations[key]
        details = await self._playbooks.details(principal, runs, moment=moment) if self._playbooks is not None else None
        now = moment.committed_at if moment is not None else await self._clock.now()
        return await self._views.runs(org_id, runs, now, waiting=waiting, ratio=ratios, details=details)

    async def body(self, principal: Principal, run: ProgressRun, *, moment: AsOf | None = None) -> Body:
        return (await self.bodies(principal, [run], moment=moment))[0]


# -- sessions ------------------------------------------------------------------------------------------------------


@query_handler
@service
class GetSessionHandler(QueryHandler[GetSession, Body]):
    def __init__(
        self, sessions: SessionService, views: Representations, clock: DatabaseClock, rows: SessionRepository
    ) -> None:
        super().__init__()
        self._sessions, self._views, self._clock, self._rows = sessions, views, clock, rows

    @transactional(read_only=True)
    async def do_handle(self, query: GetSession) -> Body:
        """Who may read the session is decided as it is now (D51); as of a moment, the body is the session as it
        stood then, its liveness at that moment (404 ``did_not_exist_as_of`` when it did not exist yet)."""
        session = await self._sessions.visible(query.principal, query.session_id, access_reason=query.access_reason)
        moment = query.moment
        if moment is None:
            return await self._views.session(query.principal.org_id, session, await self._clock.now())
        past = await self._rows.get(query.principal.org_id, session.id, moment=moment)
        if past is None:
            raise NotFound.did_not_exist("session", moment.committed_at)
        return await self._views.session(query.principal.org_id, past, moment.committed_at, moment=moment)


@query_handler
@service
class ListSessionsHandler(QueryHandler[ListSessions, Body]):
    def __init__(self, sessions: SessionService, views: Representations, clock: DatabaseClock) -> None:
        super().__init__()
        self._sessions, self._views, self._clock = sessions, views, clock

    @transactional(read_only=True)
    async def do_handle(self, query: ListSessions) -> Body:
        found = await self._sessions.list(query.principal, query.query, query.page, moment=query.moment)
        at = query.moment.committed_at if query.moment is not None else await self._clock.now()
        bodies = await self._views.sessions(query.principal.org_id, list(found.items), at, moment=query.moment)
        body = page(bodies, found.next_cursor)
        if query.moment is not None:
            body["withheld"] = WITHHELD if found.withheld else None
        return body


@query_handler
@service
class IdleDirectSessionsHandler(QueryHandler[IdleDirectSessions, frozenset[uuid.UUID]]):
    def __init__(
        self, sessions: SessionService, views: Representations, clock: DatabaseClock, rows: SessionRepository
    ) -> None:
        super().__init__()
        self._sessions, self._views, self._clock, self._rows = sessions, views, clock, rows

    @transactional(read_only=True)
    async def do_handle(self, query: IdleDirectSessions) -> frozenset[uuid.UUID]:
        org_id = query.principal.org_id
        found = await self._rows.many(org_id, query.session_ids) if query.session_ids else {}
        direct = [session for session in found.values() if session.host_kind == DIRECT_HOST]
        if not direct:
            return frozenset()
        now = await self._clock.now()
        bodies = await self._views.sessions(org_id, direct, now)
        wrote = await self._sessions.direct_writers(org_id, direct, now)
        return frozenset(s.id for s, body in zip(direct, bodies, strict=True) if not present(s, body, wrote))


@query_handler
@service
class ResolveSessionHandler(QueryHandler[ResolveSession, uuid.UUID]):
    def __init__(self, sessions: SessionService) -> None:
        super().__init__()
        self._sessions = sessions

    @transactional(read_only=True)
    async def do_handle(self, query: ResolveSession) -> uuid.UUID:
        principal = query.principal
        if query.session_id is not None:  # resume, status, the briefing resource, the work prompt: one rule (D613)
            session = await self._sessions.acting(principal, query.session_id)
            if not session.live:
                raise NotFound("session")
            return session.id
        if principal.session_id is not None:
            return (await self._sessions.own(principal, principal.session_id)).id
        candidates = await self._candidates(principal, query.project_id, query.branch)
        if len(candidates) == 1:
            return candidates[0].id
        raise ValidationFailed(
            "Name the session: the caller has "
            + ("no live session" if not candidates else f"{len(candidates)} live sessions")
            + " in that project and branch.",
            errors=[("/session", "required")],
            slug=ProblemType.SESSION_REQUIRED,
        )

    async def _candidates(
        self, principal: Principal, project_id: uuid.UUID | None, branch: str | None
    ) -> list[Session]:
        """The member's live sessions the caller may act in (``SessionService.binds``): a deviceless caller counts
        only the sessions its own service account started, never every device's."""
        found = await self._sessions.presence(principal, project_id=project_id, member_id=principal.member_id)
        return [
            session
            for session in found
            if self._sessions.binds(principal, session)
            and (branch is None or session.branch == branch)
            and session.member_id == principal.member_id
        ]


@command_handler
@service
class HeartbeatSessionHandler(CommandHandler[HeartbeatSession, Body]):
    """P4: the beat is one update in its own unit, which also reads what the session works on; once it commits, the
    work item locks of that work are renewed by coordination, each in a unit of its own inside its ``item:`` scope
    lock, never in one transaction over several scope locks."""

    def __init__(self, sessions: SessionService, clock: DatabaseClock) -> None:
        super().__init__()
        self._sessions, self._clock = sessions, clock

    async def do_handle(self, command: HeartbeatSession) -> Body:
        body, work = await self._beat(command)
        await self._sessions.renew_locks(command.principal, work)
        return body

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _beat(self, command: HeartbeatSession) -> tuple[Body, SessionWork | None]:
        session = await self._sessions.heartbeat(
            command.principal,
            command.session_id,
            activity=command.activity,
            branch=command.branch,
            turn_started_at=command.turn_started_at,
            place=command.place,
        )
        pending = await self._sessions.pending_notices(command.principal.org_id, session.id)
        work = await self._sessions.work_of(session)
        return heartbeat_body(session, pending, await self._clock.now()), work


@command_handler
@service
class TouchSessionHandler(CommandHandler[TouchSession, Body]):
    """A call of a session (an MCP tool call, a REST call with a session token) is its heartbeat: the beat also reads
    what the session works on, and once the call's unit commits the work item locks of that work are renewed as the
    heartbeat renews them (P4, R24.2), so a chat's or Cowork's work keeps its locks. The call counts to the session's
    active time at its server time (R36.1), as a hook event does: a chat or Cowork session reports its activity only
    by its calls."""

    def __init__(self, sessions: SessionService, clock: DatabaseClock) -> None:
        super().__init__()
        self._sessions, self._clock = sessions, clock

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: TouchSession) -> Body:
        session = await self._sessions.heartbeat(command.principal, command.session_id, activity=True)
        await self._sessions.count_activity(session, session.last_heartbeat_at)
        pending = await self._sessions.pending_notices(command.principal.org_id, session.id)
        await self._sessions.renew_locks_after_commit(command.principal, await self._sessions.work_of(session))
        return heartbeat_body(session, pending, await self._clock.now())


@command_handler
@service
class EndSessionHandler(CommandHandler[EndSession, None]):
    def __init__(self, sessions: SessionService) -> None:
        super().__init__()
        self._sessions = sessions

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: EndSession) -> None:
        await self._sessions.end(
            command.principal,
            command.session_id,
            reason=command.reason,
            admin_reason=command.admin_reason,
            outcome=command.outcome,
        )


@command_handler
@service
class TakeNoticesHandler(CommandHandler[TakeNotices, list[Body]]):
    """Takes the caller's session's pending notices in the command's unit, as the hook handlers do."""

    def __init__(self, sessions: SessionService) -> None:
        super().__init__()
        self._sessions = sessions

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: TakeNotices) -> list[Body]:
        session = await self._sessions.acting(command.principal, command.session_id)
        notices = await self._sessions.take_notices(command.principal.org_id, session.id)
        return [notice_body(notice) for notice in notices]


@command_handler
@service
class StartLaneHandler(CommandHandler[StartLane, Body]):
    def __init__(self, sessions: SessionService) -> None:
        super().__init__()
        self._sessions = sessions

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: StartLane) -> Body:
        lane = await self._sessions.start_lane(
            command.principal,
            command.session_id,
            label=command.label,
            agent_type=command.agent_type,
            host_agent_id=command.host_agent_id,
            step_id=command.step_id,
            scope_patterns=command.scope_patterns,
        )
        return lane_body(lane)


@command_handler
@service
class EndLaneHandler(CommandHandler[EndLane, Body]):
    def __init__(self, sessions: SessionService) -> None:
        super().__init__()
        self._sessions = sessions

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: EndLane) -> Body:
        lane = await self._sessions.end_lane(command.principal, command.session_id, command.lane_id, command.outcome)
        return lane_body(lane)


@command_handler
@service
class PostStatusBlockHandler(CommandHandler[PostStatusBlock, Body]):
    def __init__(self, sessions: SessionService, views: Representations) -> None:
        super().__init__()
        self._sessions, self._views = sessions, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: PostStatusBlock) -> Body:
        block = await self._sessions.post_status(command.principal, command.session_id, command.text)
        return await self._views.status_block(command.principal.org_id, block)


@command_handler
@service
class WriteSessionLogLineHandler(CommandHandler[WriteSessionLogLine, Body]):
    def __init__(self, sessions: SessionService, views: Representations) -> None:
        super().__init__()
        self._sessions, self._views = sessions, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: WriteSessionLogLine) -> Body:
        line = await self._sessions.write_log_line(
            command.principal,
            project_id=command.project_id,
            outcome=command.outcome,
            branch=command.branch,
            commits=command.commits,
            place=command.place,
        )
        return (await self._views.log_lines(command.principal.org_id, [line]))[0]


@query_handler
@service
class ListSessionLogHandler(QueryHandler[ListSessionLog, Body]):
    def __init__(self, sessions: SessionService, views: Representations) -> None:
        super().__init__()
        self._sessions, self._views = sessions, views

    @transactional(read_only=True)
    async def do_handle(self, query: ListSessionLog) -> Body:
        found = await self._sessions.session_log(
            query.principal,
            query.page,
            project_id=query.project_id,
            member_id=query.member_id,
            since=query.since,
            until=query.until,
            moment=query.moment,
        )
        return page(await self._views.log_lines(query.principal.org_id, list(found.items)), found.next_cursor)


@query_handler
@service
class GetPresenceHandler(QueryHandler[GetPresence, Body]):
    def __init__(self, sessions: SessionService, views: Representations, clock: DatabaseClock) -> None:
        super().__init__()
        self._sessions, self._views, self._clock = sessions, views, clock

    @transactional(read_only=True)
    async def do_handle(self, query: GetPresence) -> Body:
        moment = query.moment
        found = await self._sessions.presence(
            query.principal, project_id=query.project_id, member_id=query.member_id, moment=moment
        )
        now = moment.committed_at if moment is not None else await self._clock.now()
        wrote = await self._sessions.direct_writers(query.principal.org_id, found, now, moment=moment)
        return await self._views.presence(query.principal, found, now, wrote=wrote, moment=moment)


@query_handler
@service
class GetBriefingHandler(QueryHandler[GetBriefing, Body]):
    """The session or its member reads the session's briefing (R29.4)."""

    def __init__(self, sessions: SessionService, knowledge: KnowledgeGateway) -> None:
        super().__init__()
        self._sessions, self._knowledge = sessions, knowledge

    @transactional(read_only=True)
    async def do_handle(self, query: GetBriefing) -> Body:
        session = await self._sessions.own(query.principal, query.session_id)
        return dict(await self._knowledge.briefing_body(query.principal, session.id))


# -- activities ----------------------------------------------------------------------------------------------------


@command_handler
@service
class StartActivityHandler(CommandHandler[StartActivity, Body]):
    def __init__(self, runs: RunService, views: Representations) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: StartActivity) -> Body:
        activity = await self._runs.start_activity(
            command.principal,
            item=command.item,
            title=command.title,
            session_id=command.session_id,
            lane_id=command.lane_id,
            step_id=command.step_id,
        )
        return (await self._views.activities(command.principal.org_id, [activity]))[0]


@command_handler
@service
class TransitionActivityHandler(CommandHandler[TransitionActivity, Body]):
    def __init__(self, runs: RunService, views: Representations) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: TransitionActivity) -> Body:
        activity = await self._runs.transition_activity(command.principal, command.activity_id, command.event)
        return (await self._views.activities(command.principal.org_id, [activity]))[0]


@query_handler
@service
class GetActivityHandler(QueryHandler[GetActivity, Body]):
    def __init__(self, runs: RunService, views: Representations) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(read_only=True)
    async def do_handle(self, query: GetActivity) -> Body:
        activity = await self._runs.activity(query.principal, query.activity_id, moment=query.moment)
        return (await self._views.activities(query.principal.org_id, [activity]))[0]


@query_handler
@service
class ListActivitiesHandler(QueryHandler[ListActivities, Body]):
    def __init__(self, runs: RunService, views: Representations) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(read_only=True)
    async def do_handle(self, query: ListActivities) -> Body:
        found = await self._runs.list_activities(
            query.principal,
            query.page,
            item=query.item,
            session_id=query.session_id,
            state=query.state,
            moment=query.moment,
        )
        return page(await self._views.activities(query.principal.org_id, list(found.items)), found.next_cursor)


# -- runs and steps ------------------------------------------------------------------------------------------------


@command_handler
@service
class StartRunHandler(CommandHandler[StartRun, Body]):
    def __init__(self, runs: RunService, views: RunViews) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: StartRun) -> Body:
        started = await self._runs.start_run_with_calibration(
            command.principal,
            goal=command.goal,
            mode=command.mode,
            kind_of_work=command.kind_of_work,
            estimate_minutes=command.estimate_minutes,
            project_id=command.project_id,
            session_id=command.session_id,
            steps=command.steps,
            plan=command.plan,
        )
        body = await self._views.body(command.principal, started.run)
        return started_run_body(body, started.run.project_id, started.calibration)


@query_handler
@service
class GetRunHandler(QueryHandler[GetRun, Body]):
    def __init__(self, runs: RunService, views: RunViews) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(read_only=True)
    async def do_handle(self, query: GetRun) -> Body:
        run = await self._runs.run(query.principal, query.run_id, moment=query.moment)
        return await self._views.body(query.principal, run, moment=query.moment)


@query_handler
@service
class ListRunsHandler(QueryHandler[ListRuns, Body]):
    def __init__(self, runs: RunService, views: RunViews, items: ItemDirectory) -> None:
        super().__init__()
        self._runs, self._views, self._items = runs, views, items

    @transactional(read_only=True)
    async def do_handle(self, query: ListRuns) -> Body:
        """``item``: an unknown human id reads the same empty page as an item of runs the reader may not see (R1.5)."""
        item_id = None
        if query.item is not None:
            item_id = (await self._items.item_ids(query.principal.org_id, [query.item])).get(query.item)
            if item_id is None:
                return page([], None)
        found = await self._runs.list_runs(
            query.principal,
            query.page,
            project_id=query.project_id,
            session_id=query.session_id,
            state=query.state,
            owner_member_id=query.owner_member_id,
            step_id=query.step_id,
            item_id=item_id,
            moment=query.moment,
        )
        return page(
            await self._views.bodies(query.principal, list(found.items), moment=query.moment), found.next_cursor
        )


@command_handler
@service
class EndRunHandler(CommandHandler[EndRun, Body]):
    def __init__(self, runs: RunService, views: RunViews) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: EndRun) -> Body:
        run = await self._runs.end_run(
            command.principal, command.run_id, reason=command.reason, base_version=command.base_version
        )
        return await self._views.body(command.principal, run)


@command_handler
@service
class CarryRunHandler(CommandHandler[CarryRun, Body]):
    def __init__(self, runs: RunService, views: RunViews) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CarryRun) -> Body:
        run = await self._runs.carry_run(command.principal, command.run_id, command.session_id)
        return await self._views.body(command.principal, run)


@command_handler
@service
class PostRunNoteHandler(CommandHandler[PostRunNote, None]):
    def __init__(self, runs: RunService) -> None:
        super().__init__()
        self._runs = runs

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: PostRunNote) -> None:
        await self._runs.post_note(command.principal, command.run_id, command.text, command.next_step)


@command_handler
@service
class AssignStepHandler(CommandHandler[AssignStep, Body]):
    def __init__(self, runs: RunService, views: RunViews) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: AssignStep) -> Body:
        run, step, assignment = await self._runs.assign_step(
            command.principal,
            command.run_id,
            command.step_id,
            command.change,
            base_version=command.base_version,
            confirmed_tool=command.confirmed_tool,
            session_is_own_chat=command.session_is_own_chat,
        )
        (body,) = await self._views.steps(command.principal, run, [step])
        return {"item": None, "step": body, "warnings": [warning.body() for warning in assignment.warnings]}


@command_handler
@service
class TakeStepHandler(CommandHandler[TakeStep, Body]):
    def __init__(self, takes: StepTakes, views: Representations) -> None:
        super().__init__()
        self._takes, self._views = takes, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: TakeStep) -> Body:
        outcome = await self._takes.take(
            command.principal,
            command.run_id,
            command.step_id,
            for_person=command.for_person,
            note=command.note,
            based_on=command.based_on,
        )
        org_id = command.principal.org_id
        unit = await self._views.step_unit(
            org_id,
            outcome.run,
            outcome.step,
            plan=outcome.plan.human_id if outcome.plan is not None else None,
            take_requests_open=outcome.take_requests_open,
            item=await self._views.run_item(command.principal, outcome.run),
        )
        if outcome.request is None:
            return {
                "outcome": "taken",
                "unit": unit,
                "request": None,
                "decider": None,
                "passed_over": [],
                "warnings": [warning.body() for warning in outcome.warnings],
            }
        (request,) = await self._takes.request_bodies(org_id, [outcome.request])
        take = request.get("take")
        passed = take.get("passed_over", []) if isinstance(take, dict) else []
        names = await self._views.names(org_id, members=[outcome.decider])
        return {
            "outcome": "requested",
            "unit": unit,
            "request": request,
            "decider": names.member(outcome.decider),
            "passed_over": list(cast("list[Any]", passed)),
            "warnings": [],
        }


@command_handler
@service
class AddStepsHandler(CommandHandler[AddSteps, list[Body]]):
    def __init__(self, runs: RunService, views: RunViews) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: AddSteps) -> list[Body]:
        steps = await self._runs.add_steps(command.principal, command.run_id, command.steps)
        run = await self._runs.run(command.principal, command.run_id)
        return await self._views.steps(command.principal, run, steps)


@command_handler
@service
class UpdateStepHandler(CommandHandler[UpdateStep, Body]):
    def __init__(self, runs: RunService, views: RunViews) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UpdateStep) -> Body:
        run, step = await self._runs.update_step(
            command.principal,
            command.run_id,
            command.step_id,
            command.changes,
            base_version=command.base_version,
            why=command.why,
        )
        return (await self._views.steps(command.principal, run, [step]))[0]


@command_handler
@service
class TransitionStepHandler(CommandHandler[TransitionStep, Body]):
    def __init__(self, runs: RunService, views: RunViews) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: TransitionStep) -> Body:
        run, step = await self._runs.transition_step(
            command.principal,
            command.run_id,
            command.step_id,
            command.event,
            base_version=command.base_version,
            glyph=command.glyph,
            text=command.text,
            results=command.results,
            reason=command.reason,
            outcome=command.outcome,
            parts=command.parts,
        )
        return (await self._views.steps(command.principal, run, [step]))[0]


# -- playbook runs ---------------------------------------------------------------------------------------------


@command_handler
@service
class StartPlaybookRunHandler(CommandHandler[StartPlaybookRun, Body]):
    def __init__(self, playbooks: PlaybookRuns, views: RunViews) -> None:
        super().__init__()
        self._playbooks, self._views = playbooks, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: StartPlaybookRun) -> Body:
        started = await self._playbooks.start_with_calibration(command.principal, command.start)
        body = await self._views.body(command.principal, started.run)
        return started_run_body(body, started.run.project_id, started.calibration)


@command_handler
@service
class PostCheckpointHandler(CommandHandler[PostCheckpoint, Body]):
    def __init__(self, playbooks: PlaybookRuns, views: Representations) -> None:
        super().__init__()
        self._playbooks, self._views = playbooks, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: PostCheckpoint) -> Body:
        checkpoint = await self._playbooks.post_checkpoint(
            command.principal, command.run_id, command.step_id, note=command.note, session_id=command.session_id
        )
        return (await self._views.checkpoints(command.principal.org_id, [checkpoint]))[0]


@command_handler
@service
class PostActivityCheckpointHandler(CommandHandler[PostActivityCheckpoint, Body]):
    def __init__(self, playbooks: PlaybookRuns, views: Representations) -> None:
        super().__init__()
        self._playbooks, self._views = playbooks, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: PostActivityCheckpoint) -> Body:
        checkpoint = await self._playbooks.post_activity_checkpoint(
            command.principal, command.activity_id, note=command.note, session_id=command.session_id
        )
        return (await self._views.checkpoints(command.principal.org_id, [checkpoint]))[0]


@query_handler
@service
class ListStepCheckpointsHandler(QueryHandler[ListStepCheckpoints, Body]):
    def __init__(self, playbooks: PlaybookRuns, views: Representations) -> None:
        super().__init__()
        self._playbooks, self._views = playbooks, views

    @transactional(read_only=True)
    async def do_handle(self, query: ListStepCheckpoints) -> Body:
        found = await self._playbooks.checkpoints(
            query.principal,
            query.run_id,
            query.step_id,
            query.page,
            moment=query.moment,
        )
        return page(await self._views.checkpoints(query.principal.org_id, list(found.items)), found.next_cursor)


@command_handler
@service
class ResumeStepHandler(CommandHandler[ResumeStep, Body]):
    def __init__(self, playbooks: PlaybookRuns, views: RunViews) -> None:
        super().__init__()
        self._playbooks, self._views = playbooks, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ResumeStep) -> Body:
        run, step = await self._playbooks.resume(
            command.principal,
            command.run_id,
            command.step_id,
            session_id=command.session_id,
            base_version=command.base_version,
        )
        return (await self._views.steps(command.principal, run, [step]))[0]


@command_handler
@service
class ReassignStepHandler(CommandHandler[ReassignStep, Body]):
    def __init__(self, playbooks: PlaybookRuns, views: RunViews) -> None:
        super().__init__()
        self._playbooks, self._views = playbooks, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ReassignStep) -> Body:
        run, step = await self._playbooks.reassign(
            command.principal,
            command.run_id,
            command.step_id,
            to=command.to,
            reason=command.reason,
            base_version=command.base_version,
        )
        return (await self._views.steps(command.principal, run, [step]))[0]


@command_handler
@service
class ApproveStepHandler(CommandHandler[ApproveStep, Body]):
    def __init__(self, runs: RunService) -> None:
        super().__init__()
        self._runs = runs

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ApproveStep) -> Body:
        approval = await self._runs.approve_step(
            command.principal,
            command.run_id,
            command.step_id,
            evidence=command.evidence,
            evidence_kind=command.evidence_kind,
            reason=command.reason,
            covers_version=command.covers_version,
            session_id=command.session_id,
        )
        return dict(approval)


@query_handler
@service
class GetCalibrationHandler(QueryHandler[GetCalibration, Body]):
    def __init__(self, runs: RunService) -> None:
        super().__init__()
        self._runs = runs

    @transactional(read_only=True)
    async def do_handle(self, query: GetCalibration) -> Body:
        found = await self._runs.calibration(
            query.principal, project_id=query.project_id, kind_of_work=query.kind_of_work, estimate=None
        )
        return calibration_body(query.project_id, query.kind_of_work, found)


# -- messages ------------------------------------------------------------------------------------------------------


@command_handler
@service
class SendRunMessageHandler(CommandHandler[SendRunMessage, Body]):
    def __init__(self, runs: RunService, views: Representations) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: SendRunMessage) -> Body:
        message = await self._runs.send_message(
            command.principal,
            command.run_id,
            kind=command.kind,
            text=command.text,
            to_lane_id=command.to_lane_id,
            to_member_id=command.to_member_id,
            in_reply_to=command.in_reply_to,
        )
        return (await self._views.messages(command.principal.org_id, [message]))[0]


@command_handler
@service
class AckRunMessageHandler(CommandHandler[AckRunMessage, Body]):
    def __init__(self, runs: RunService, views: Representations) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: AckRunMessage) -> Body:
        message = await self._runs.acknowledge_message(command.principal, command.message_id)
        return (await self._views.messages(command.principal.org_id, [message]))[0]


@query_handler
@service
class ListRunMessagesHandler(QueryHandler[ListRunMessages, Body]):
    def __init__(self, runs: RunService, views: Representations) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(read_only=True)
    async def do_handle(self, query: ListRunMessages) -> Body:
        found = await self._runs.messages(
            query.principal,
            query.run_id,
            query.page,
            unacknowledged=query.unacknowledged,
            to_lane_id=query.to_lane_id,
            moment=query.moment,
        )
        return page(await self._views.messages(query.principal.org_id, list(found.items)), found.next_cursor)


# -- decisions -----------------------------------------------------------------------------------------------------


@command_handler
@service
class CreateDecisionHandler(CommandHandler[CreateDecision, Body]):
    def __init__(self, runs: RunService, views: Representations) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateDecision) -> Body:
        decision = await self._runs.open_decision(
            command.principal,
            question=command.question,
            options=command.options,
            recommended=command.recommended,
            mode=command.mode,
            run_id=command.run_id,
            project_id=command.project_id,
            addressee_member_id=command.addressee_member_id,
            approves_step_ids=command.approves_step_ids,
            due_at=command.due_at,
            initiative_id=command.initiative_id,
        )
        return (await self._views.decisions(command.principal.org_id, [decision]))[0]


@command_handler
@service
class DecideHandler(CommandHandler[Decide, Body]):
    def __init__(self, runs: RunService, views: Representations) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: Decide) -> Body:
        decision = await self._runs.decide(
            command.principal, command.decision_id, command.chosen, base_version=command.base_version
        )
        return (await self._views.decisions(command.principal.org_id, [decision]))[0]


@command_handler
@service
class WithdrawDecisionHandler(CommandHandler[WithdrawDecision, Body]):
    def __init__(self, runs: RunService, views: Representations) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: WithdrawDecision) -> Body:
        decision = await self._runs.withdraw_decision(command.principal, command.decision_id, command.reason)
        return (await self._views.decisions(command.principal.org_id, [decision]))[0]


@query_handler
@service
class GetDecisionHandler(QueryHandler[GetDecision, Body]):
    def __init__(self, runs: RunService, views: Representations) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(read_only=True)
    async def do_handle(self, query: GetDecision) -> Body:
        decision = await self._runs.decision(query.principal, query.decision_id, moment=query.moment)
        return (await self._views.decisions(query.principal.org_id, [decision]))[0]


@query_handler
@service
class ListDecisionsHandler(QueryHandler[ListDecisions, Body]):
    def __init__(self, runs: RunService, views: Representations) -> None:
        super().__init__()
        self._runs, self._views = runs, views

    @transactional(read_only=True)
    async def do_handle(self, query: ListDecisions) -> Body:
        found = await self._runs.list_decisions(
            query.principal,
            query.page,
            project_id=query.project_id,
            run_id=query.run_id,
            state=query.state,
            addressee_member_id=query.addressee_member_id,
            moment=query.moment,
        )
        return page(await self._views.decisions(query.principal.org_id, list(found.items)), found.next_cursor)
