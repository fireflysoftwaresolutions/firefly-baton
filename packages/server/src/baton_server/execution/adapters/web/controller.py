"""Execution's operations of contracts/openapi.yaml: sessions, lanes, status blocks, the session log, presence,
activities, progress runs and their steps, run messages, calibration and decisions.

Each operation sends its command or query on pyfly's buses; mutating ones go through the command gateway (one unit
with the idempotency key), except the heartbeat, whose repeat is harmless and which opens its own units (P4).
Authorization follows each operation's ``x-baton-authorization`` scopes; ownership and project rights are the
handlers' to check.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

from pyfly.container import rest_controller
from pyfly.cqrs import CommandBus, Query, QueryBus
from pyfly.security import pre_authorize
from pyfly.web import (
    Body,
    Header,
    PathVar,
    QueryParam,
    Valid,
    get_mapping,
    patch_mapping,
    post_mapping,
    request_mapping,
)
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_protocol.ids import decode, is_typeid
from baton_server.execution.adapters.web.models import (
    ActivityStartBody,
    ActivityTransitionBody,
    ApprovalCreateBody,
    AssigneeWriteBody,
    AssignmentChangeBody,
    DecideBody,
    DecisionCreateBody,
    HeartbeatBody,
    LaneEndBody,
    LaneStartBody,
    RunCarryBody,
    RunEndBody,
    RunMessageBody,
    RunNoteBody,
    RunStartBody,
    SessionEndBody,
    SessionLogBody,
    StatusBlockBody,
    StepCreateBody,
    StepsAddBody,
    StepTransitionBody,
    StepUpdateBody,
    TakeRequestBody,
    WithdrawBody,
    WorkPlaceBody,
)
from baton_server.execution.application.assignments import AssigneeSpec, RoleChange
from baton_server.execution.application.commands import (
    AckRunMessage,
    AddSteps,
    ApproveStep,
    AssignStep,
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
    ListActivities,
    ListDecisions,
    ListRunMessages,
    ListRuns,
    ListSessionLog,
    ListSessions,
    PostRunNote,
    PostStatusBlock,
    SendRunMessage,
    StartActivity,
    StartLane,
    StartRun,
    TakeStep,
    TransitionActivity,
    TransitionStep,
    UpdateStep,
    WithdrawDecision,
    WriteSessionLogLine,
)
from baton_server.execution.application.runs import StepChanges
from baton_server.execution.application.sessions import SessionQuery
from baton_server.execution.domain.sessions import EndReason, LaneOutcome, PartKind, SessionState, WorkPlace
from baton_server.execution.domain.work import KEEP, RunMode, Step
from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.api import EvidenceKind
from baton_server.shared.kernel.assignment import UNCHANGED, Unchanged
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.versions import etag
from baton_server.shared.web.as_of import AS_OF_PARAMETER, StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import (
    based_on,
    body_id,
    body_ids,
    json_answer,
    optional_body,
    path_id,
    query_bool,
    query_id,
    query_time,
    rfc3339_moment,
)

READ = "hasPermission('scope:read')"
CLAIMS = "hasPermission('scope:claims')"
WORK = "hasPermission('scope:work')"
LEDGER = "hasPermission('scope:ledger')"
INBOX = "hasPermission('scope:inbox')"


def step_evidence(values: list[str]) -> tuple[tuple[uuid.UUID, ...], EvidenceKind]:
    """``ApprovalCreate.evidence``: checks (``chk_``), or results (``res_``) where the step requires no check (D124),
    one kind per approval; anything else answers 422 at ``/evidence``, as an answered step approval request does."""
    for prefix, kind in (("chk", EvidenceKind.CHECK), ("res", EvidenceKind.RESULT)):
        if all(is_typeid(value, prefix) for value in values):
            return tuple(decode(value, prefix) for value in values), kind
    raise ValidationFailed(
        "An approval names checks, or results where the step requires no check, never both.",
        errors=[("/evidence", "one kind of evidence")],
    )


def work_place(body: WorkPlaceBody | None, pointer: str = "/place") -> WorkPlace | None:
    """A ``WorkPlaceWrite``: the source decoded with its pointer, the part as the domain checks it."""
    if body is None:
        return None
    part = body.part
    return WorkPlace(
        source_id=body_id(body.source, "src", f"{pointer}/source"),
        part_kind=PartKind(part.kind) if part is not None else None,
        part_label=part.label if part is not None else None,
    )


def assignee_spec(body: AssigneeWriteBody, pointer: str) -> AssigneeSpec:
    """One holder of an ``AssigneeWrite``, each id decoded with its pointer (a wrong prefix is 422)."""
    return AssigneeSpec(
        member_id=body_id(body.member, "mbr", f"{pointer}/member"),
        team_id=body_id(body.team, "team", f"{pointer}/team"),
        agent_id=body_id(body.agent, "agt", f"{pointer}/agent"),
        lane_id=body_id(body.lane, "lan", f"{pointer}/lane"),
    )


def role_change(body: AssignmentChangeBody) -> RoleChange:
    """An ``AssignmentChange`` body as the rule's request: a role absent from the body stays as it is."""
    given = body.model_fields_set
    responsible: AssigneeSpec | Unchanged | None = UNCHANGED
    if "responsible" in given:
        responsible = assignee_spec(body.responsible, "/responsible") if body.responsible is not None else None
    accountable: uuid.UUID | Unchanged | None = UNCHANGED
    if "accountable" in given:
        accountable = body_id(body.accountable, "mbr", "/accountable")

    def specs(values: list[AssigneeWriteBody], pointer: str) -> tuple[AssigneeSpec, ...]:
        return tuple(assignee_spec(value, f"{pointer}/{index}") for index, value in enumerate(values))

    return RoleChange(
        responsible=responsible,
        accountable=accountable,
        consulted_add=specs(body.consulted_add, "/consulted_add"),
        consulted_remove=specs(body.consulted_remove, "/consulted_remove"),
        informed_add=specs(body.informed_add, "/informed_add"),
        informed_remove=specs(body.informed_remove, "/informed_remove"),
        reason=body.reason,
    )


def _created(body: Any) -> Answer:
    return Answer(body, 201)


def _versioned(body: dict[str, Any], status: int = 200) -> Answer:
    return Answer(body, status, {"ETag": f'"{body["version"]}"'})


def _page(limit: int | None, cursor: str | None) -> PageRequest:
    return PageRequest.of(limit, cursor)


def _time(value: str | None, pointer: str) -> dt.datetime | None:
    """A body's ``date-time`` in UTC, in any RFC 3339 form with its offset; 422 for anything that names no moment."""
    if value is None:
        return None
    moment = rfc3339_moment(value)
    if moment is None:
        raise ValidationFailed("Not an RFC 3339 time.", errors=[(pointer, "not a time")])
    return moment


def _member(value: str | None, name: str) -> uuid.UUID | None:
    if value is None or value == "me":
        return current_principal().member_id if value == "me" else None
    return query_id(value, "mbr", name)


def _steps(bodies: list[StepCreateBody], pointer: str) -> tuple[Step, ...]:
    return tuple(
        Step(
            id=uuid7(),
            number=0,
            name=body.name,
            kind_of_work=body.kind_of_work,
            estimate_minutes=body.estimate_minutes,
            depends_on=tuple(body.depends_on),
            assignee_member_id=body_id(body.assignee_member, "mbr", f"{pointer}/{index}/assignee_member"),
            assignee_agent_id=body_id(body.assignee_agent, "agt", f"{pointer}/{index}/assignee_agent"),
            scope_patterns=tuple(body.scope_patterns),
        )
        for index, body in enumerate(bodies)
    )


@rest_controller
@request_mapping("/v1")
class ExecutionController:
    def __init__(self, gateway: CommandGateway, commands: CommandBus, queries: QueryBus, reads: StateReads) -> None:
        self._gateway = gateway
        self._commands = commands
        self._queries = queries
        self._reads = reads

    async def _past_or_now(
        self,
        principal: Principal,
        as_of: str | None,
        query: Callable[[AsOf | None], Query[Any]],
        *,
        versioned: bool = False,
    ) -> Response:
        """The read in one ``REPEATABLE READ READ ONLY`` unit, now or as of ``as_of``, with its journal position; a
        versioned record also answers its ``ETag``."""
        found, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(query(moment))
        )
        headers = at.headers()
        if versioned:
            headers["ETag"] = etag(int(found["version"]))
        return JSONResponse(found, headers=headers)

    # -- sessions ----------------------------------------------------------------------------------------------------

    @get_mapping("/sessions")
    @pre_authorize(READ)
    async def list_sessions(
        self,
        project: QueryParam[str | None] = None,
        member: QueryParam[str | None] = None,
        device: QueryParam[str | None] = None,
        live: QueryParam[str | None] = None,
        state: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        x_baton_access_reason: Header[str | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        try:
            chosen = SessionState(state) if state is not None else None
        except ValueError:
            raise ValidationFailed("Unknown session state.", errors=[("/query/state", "unknown")]) from None
        query = SessionQuery(
            project_id=query_id(project, "prj", "project"),
            member_id=_member(member, "member"),
            device_id=query_id(device, "dev", "device"),
            live=query_bool(live, "live"),
            state=chosen,
            access_reason=x_baton_access_reason,
        )
        principal, wanted = current_principal(), _page(limit, cursor)
        return await self._past_or_now(principal, as_of, lambda moment: ListSessions(principal, query, wanted, moment))

    @get_mapping("/sessions/{session_id}")
    @pre_authorize(READ)
    async def get_session(
        self,
        session_id: PathVar[str],
        as_of: QueryParam[str | None] = None,
        x_baton_access_reason: Header[str | None] = None,
    ) -> Response:
        """The session with the journal position its read reflects, now or ``as_of`` a past moment (ADR 0036)."""
        principal, found = current_principal(), path_id(session_id, "ses", "session")
        body, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(GetSession(principal, found, x_baton_access_reason, moment)),
        )
        return JSONResponse(body, headers=at.headers())

    @post_mapping("/sessions/{session_id}/heartbeat")
    @pre_authorize(CLAIMS)
    async def heartbeat_session(self, session_id: PathVar[str], body: Valid[Body[HeartbeatBody]]) -> Response:
        command = HeartbeatSession(
            current_principal(),
            path_id(session_id, "ses", "session"),
            activity=body.activity,
            branch=body.branch,
            turn_started_at=_time(body.turn_started_at, "/turn_started_at"),
            place=work_place(body.place),
        )
        return json_answer(await self._commands.send(command))

    @post_mapping("/sessions/{session_id}:end")
    @pre_authorize(CLAIMS)
    async def end_session(
        self, request: Request, session_id: PathVar[str], body: Valid[Body[SessionEndBody]]
    ) -> Response:
        command = EndSession(
            current_principal(),
            path_id(session_id, "ses", "session"),
            reason=EndReason(body.reason),
            admin_reason=body.admin_reason,
            outcome=body.outcome,
        )
        return await self._gateway.send(request, command, lambda _: Answer(None, 202))

    @get_mapping("/sessions/{session_id}/briefing")
    @pre_authorize(READ)
    async def get_briefing(self, session_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        """The briefing with the journal position its read reflects, as getSession answers it. It is a digest of the
        work now (Now items, live sessions, this hour's lessons) whose sources keep no history, so a past moment
        answers 422 rather than the present under a past position, as ``baton_briefing`` does at ``/mcp`` (D637)."""
        if parse_as_of(as_of) is not None:
            raise ValidationFailed(
                "as_of is not answered for the briefing, a digest of the work now; leave it out to read the present.",
                errors=[(f"/query/{AS_OF_PARAMETER}", "not supported")],
            )
        principal, found = current_principal(), path_id(session_id, "ses", "session")
        body, at = await self._reads.read(principal, None, lambda _: self._queries.query(GetBriefing(principal, found)))
        return JSONResponse(body, headers=at.headers())

    @post_mapping("/sessions/{session_id}/lanes")
    @pre_authorize(CLAIMS)
    async def start_lane(
        self, request: Request, session_id: PathVar[str], body: Valid[Body[LaneStartBody]]
    ) -> Response:
        command = StartLane(
            current_principal(),
            path_id(session_id, "ses", "session"),
            label=body.label,
            agent_type=body.agent_type,
            host_agent_id=body.host_agent_id,
            step_id=body_id(body.step, "stp", "/step"),
            scope_patterns=tuple(body.scope_patterns),
        )
        return await self._gateway.send(request, command, _created)

    @post_mapping("/sessions/{session_id}/lanes/{lane_id}:end")
    @pre_authorize(CLAIMS)
    async def end_lane(
        self, request: Request, session_id: PathVar[str], lane_id: PathVar[str], body: Valid[Body[LaneEndBody]]
    ) -> Response:
        command = EndLane(
            current_principal(),
            path_id(session_id, "ses", "session"),
            path_id(lane_id, "lan", "lane"),
            LaneOutcome(body.outcome),
        )
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/sessions/{session_id}/status")
    @pre_authorize(WORK)
    async def post_status_block(
        self, request: Request, session_id: PathVar[str], body: Valid[Body[StatusBlockBody]]
    ) -> Response:
        command = PostStatusBlock(current_principal(), path_id(session_id, "ses", "session"), body.text)
        return await self._gateway.send(request, command, _created)

    @get_mapping("/session-log")
    @pre_authorize(READ)
    async def list_session_log(
        self,
        request: Request,
        project: QueryParam[str | None] = None,
        member: QueryParam[str | None] = None,
        to: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        """``from`` is a Python keyword, so it is read from the query string itself."""
        principal = current_principal()
        query = ListSessionLog(
            principal,
            _page(limit, cursor),
            project_id=query_id(project, "prj", "project"),
            member_id=query_id(member, "mbr", "member"),
            since=query_time(request.query_params.get("from"), "from"),
            until=query_time(to, "to"),
        )
        return await self._past_or_now(principal, as_of, lambda moment: dataclasses.replace(query, moment=moment))

    @post_mapping("/session-log")
    @pre_authorize(WORK)
    async def write_session_log_line(self, request: Request, body: Valid[Body[SessionLogBody]]) -> Response:
        project_id = body_id(body.project, "prj", "/project")
        assert project_id is not None  # noqa: S101 - the body requires it
        command = WriteSessionLogLine(
            current_principal(),
            project_id,
            body.outcome,
            branch=body.branch,
            commits=tuple(body.commits),
            place=work_place(body.place),
        )
        return await self._gateway.send(request, command, _created)

    @get_mapping("/presence")
    @pre_authorize(READ)
    async def get_presence(
        self,
        project: QueryParam[str | None] = None,
        member: QueryParam[str | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        project_id, member_id = query_id(project, "prj", "project"), _member(member, "member")
        return await self._past_or_now(
            principal,
            as_of,
            lambda moment: GetPresence(principal, project_id=project_id, member_id=member_id, moment=moment),
        )

    # -- activities ------------------------------------------------------------------------------------------------

    @get_mapping("/activities")
    @pre_authorize(READ)
    async def list_activities(
        self,
        item: QueryParam[str | None] = None,
        session: QueryParam[str | None] = None,
        state: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        query = ListActivities(
            principal,
            _page(limit, cursor),
            item=item,
            session_id=query_id(session, "ses", "session"),
            state=state,
        )
        return await self._past_or_now(principal, as_of, lambda moment: dataclasses.replace(query, moment=moment))

    @post_mapping("/activities")
    @pre_authorize(LEDGER)
    async def start_activity(self, request: Request, body: Valid[Body[ActivityStartBody]]) -> Response:
        command = StartActivity(
            current_principal(),
            body.item,
            body.title,
            session_id=body_id(body.session, "ses", "/session"),
            lane_id=body_id(body.lane, "lan", "/lane"),
            step_id=body_id(body.step, "stp", "/step"),
        )
        return await self._gateway.send(request, command, _created)

    @get_mapping("/activities/{activity_id}")
    @pre_authorize(READ)
    async def get_activity(self, activity_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, wanted = current_principal(), path_id(activity_id, "act", "activity")
        return await self._past_or_now(principal, as_of, lambda moment: GetActivity(principal, wanted, moment))

    @post_mapping("/activities/{activity_id}/transitions")
    @pre_authorize(LEDGER)
    async def transition_activity(
        self, request: Request, activity_id: PathVar[str], body: Valid[Body[ActivityTransitionBody]]
    ) -> Response:
        command = TransitionActivity(current_principal(), path_id(activity_id, "act", "activity"), body.event)
        return await self._gateway.send(request, command, Answer)

    # -- runs ------------------------------------------------------------------------------------------------------

    @get_mapping("/runs")
    @pre_authorize(READ)
    async def list_runs(
        self,
        project: QueryParam[str | None] = None,
        session: QueryParam[str | None] = None,
        state: QueryParam[str | None] = None,
        owner: QueryParam[str | None] = None,
        step: QueryParam[str | None] = None,
        item: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        query = ListRuns(
            principal,
            _page(limit, cursor),
            project_id=query_id(project, "prj", "project"),
            session_id=query_id(session, "ses", "session"),
            state=state,
            owner_member_id=_member(owner, "owner"),
            step_id=query_id(step, "stp", "step"),
            item=item,
        )
        return await self._past_or_now(principal, as_of, lambda moment: dataclasses.replace(query, moment=moment))

    @post_mapping("/runs")
    @pre_authorize(WORK)
    async def start_run(self, request: Request, body: Valid[Body[RunStartBody]]) -> Response:
        command = StartRun(
            current_principal(),
            body.goal,
            mode=RunMode(body.mode),
            kind_of_work=body.kind_of_work,
            estimate_minutes=body.estimate_minutes,
            project_id=body_id(body.project, "prj", "/project"),
            session_id=body_id(body.session, "ses", "/session"),
            steps=_steps(body.steps, "/steps"),
        )
        return await self._gateway.send(request, command, _created)

    @get_mapping("/runs/{run_id}")
    @pre_authorize(READ)
    async def get_run(self, run_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, wanted = current_principal(), path_id(run_id, "run", "run")
        return await self._past_or_now(
            principal, as_of, lambda moment: GetRun(principal, wanted, moment), versioned=True
        )

    @post_mapping("/runs/{run_id}:end")
    @pre_authorize(WORK)
    async def end_run(self, request: Request, run_id: PathVar[str], body: Valid[Body[RunEndBody]]) -> Response:
        command = EndRun(current_principal(), path_id(run_id, "run", "run"), body.reason, body.base_version)
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/runs/{run_id}:carry")
    @pre_authorize(WORK)
    async def carry_run(self, request: Request, run_id: PathVar[str], body: Valid[Body[RunCarryBody]]) -> Response:
        session_id = body_id(body.session, "ses", "/session")
        assert session_id is not None  # noqa: S101 - the body requires it
        command = CarryRun(current_principal(), path_id(run_id, "run", "run"), session_id)
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/runs/{run_id}/notes")
    @pre_authorize(WORK)
    async def post_run_note(self, request: Request, run_id: PathVar[str], body: Valid[Body[RunNoteBody]]) -> Response:
        command = PostRunNote(current_principal(), path_id(run_id, "run", "run"), body.text, body.next)
        return await self._gateway.send(request, command, lambda _: Answer(None, 204))

    @post_mapping("/runs/{run_id}/steps")
    @pre_authorize(WORK)
    async def add_steps(self, request: Request, run_id: PathVar[str], body: Valid[Body[StepsAddBody]]) -> Response:
        command = AddSteps(current_principal(), path_id(run_id, "run", "run"), _steps(body.steps, "/steps"))
        return await self._gateway.send(request, command, _created)

    @patch_mapping("/runs/{run_id}/steps/{step_id}")
    @pre_authorize(WORK)
    async def update_step(
        self,
        request: Request,
        run_id: PathVar[str],
        step_id: PathVar[str],
        body: Valid[Body[StepUpdateBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        given = body.model_fields_set
        changes = StepChanges(
            name=body.name if "name" in given and body.name is not None else KEEP,
            estimate_minutes=body.estimate_minutes if "estimate_minutes" in given else KEEP,
            assignee_member_id=body_id(body.assignee_member, "mbr", "/assignee_member")
            if "assignee_member" in given
            else KEEP,
            assignee_agent_id=body_id(body.assignee_agent, "agt", "/assignee_agent")
            if "assignee_agent" in given
            else KEEP,
            assignee_lane_id=body_id(body.assignee_lane, "lan", "/assignee_lane") if "assignee_lane" in given else KEEP,
            scope_patterns=tuple(body.scope_patterns) if body.scope_patterns is not None else KEEP,
        )
        command = UpdateStep(
            current_principal(),
            path_id(run_id, "run", "run"),
            path_id(step_id, "stp", "step"),
            changes,
            base_version=based_on(if_match, body.base_version),
            why=body.why,
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/runs/{run_id}/steps/{step_id}:assign")
    @pre_authorize(WORK)
    async def assign_step(
        self,
        request: Request,
        run_id: PathVar[str],
        step_id: PathVar[str],
        body: Valid[Body[AssignmentChangeBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = AssignStep(
            current_principal(),
            path_id(run_id, "run", "run"),
            path_id(step_id, "stp", "step"),
            role_change(body),
            base_version=based_on(if_match, body.base_version),
        )
        return await self._gateway.send(request, command, lambda result: Answer(result, 200))

    @post_mapping("/runs/{run_id}/steps/{step_id}:take")
    @pre_authorize(INBOX)
    async def take_step(self, request: Request, run_id: PathVar[str], step_id: PathVar[str]) -> Response:
        body = await optional_body(request, TakeRequestBody)
        command = TakeStep(
            current_principal(),
            path_id(run_id, "run", "run"),
            path_id(step_id, "stp", "step"),
            for_person=body.for_ == "person",
            note=body.note,
            based_on=body.base_version,
        )
        return await self._gateway.send(request, command, lambda result: Answer(result, 200))

    @post_mapping("/runs/{run_id}/steps/{step_id}/transitions")
    @pre_authorize(WORK)
    async def transition_step(
        self, request: Request, run_id: PathVar[str], step_id: PathVar[str], body: Valid[Body[StepTransitionBody]]
    ) -> Response:
        command = TransitionStep(
            current_principal(),
            path_id(run_id, "run", "run"),
            path_id(step_id, "stp", "step"),
            body.event,
            glyph=body.glyph,
            text=body.text,
            results=body_ids(body.results, "res", "/results"),
            reason=body.reason,
            base_version=body.base_version,
            outcome=body.outcome,
            parts=tuple(body.parts or ()),
        )
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/runs/{run_id}/steps/{step_id}:approve")
    @pre_authorize(LEDGER)
    async def approve_step(
        self, request: Request, run_id: PathVar[str], step_id: PathVar[str], body: Valid[Body[ApprovalCreateBody]]
    ) -> Response:
        evidence, kind = step_evidence(body.evidence)
        command = ApproveStep(
            current_principal(),
            path_id(run_id, "run", "run"),
            path_id(step_id, "stp", "step"),
            evidence=evidence,
            evidence_kind=kind,
            reason=body.reason,
            covers_version=body.covers_version,
            session_id=body_id(body.session, "ses", "/session"),
        )
        return await self._gateway.send(request, command, _created)

    @get_mapping("/runs/{run_id}/messages")
    @pre_authorize(READ)
    async def list_run_messages(
        self,
        run_id: PathVar[str],
        unacknowledged: QueryParam[str | None] = None,
        to_lane: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        query = ListRunMessages(
            principal,
            path_id(run_id, "run", "run"),
            _page(limit, cursor),
            unacknowledged=bool(query_bool(unacknowledged, "unacknowledged")),
            to_lane_id=query_id(to_lane, "lan", "to_lane"),
        )
        return await self._past_or_now(principal, as_of, lambda moment: dataclasses.replace(query, moment=moment))

    @post_mapping("/runs/{run_id}/messages")
    @pre_authorize(WORK)
    async def send_run_message(
        self, request: Request, run_id: PathVar[str], body: Valid[Body[RunMessageBody]]
    ) -> Response:
        command = SendRunMessage(
            current_principal(),
            path_id(run_id, "run", "run"),
            body.kind,
            body.text,
            to_lane_id=body_id(body.to_lane, "lan", "/to_lane"),
            to_member_id=body_id(body.to_member, "mbr", "/to_member"),
            in_reply_to=body_id(body.in_reply_to, "msg", "/in_reply_to"),
        )
        return await self._gateway.send(request, command, _created)

    @post_mapping("/messages/{message_id}:ack")
    @pre_authorize(WORK)
    async def ack_run_message(self, request: Request, message_id: PathVar[str]) -> Response:
        command = AckRunMessage(current_principal(), path_id(message_id, "msg", "message"))
        return await self._gateway.send(request, command, Answer)

    @get_mapping("/calibration")
    @pre_authorize(READ)
    async def get_calibration(
        self, project: QueryParam[str | None] = None, kind_of_work: QueryParam[str | None] = None
    ) -> Response:
        query = GetCalibration(current_principal(), query_id(project, "prj", "project"), kind_of_work)
        return json_answer(await self._queries.query(query))

    # -- decisions -------------------------------------------------------------------------------------------------

    @get_mapping("/decisions")
    @pre_authorize(READ)
    async def list_decisions(
        self,
        project: QueryParam[str | None] = None,
        run: QueryParam[str | None] = None,
        state: QueryParam[str | None] = None,
        addressee: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        query = ListDecisions(
            principal,
            _page(limit, cursor),
            project_id=query_id(project, "prj", "project"),
            run_id=query_id(run, "run", "run"),
            state=state,
            addressee_member_id=_member(addressee, "addressee"),
        )
        return await self._past_or_now(principal, as_of, lambda moment: dataclasses.replace(query, moment=moment))

    @post_mapping("/decisions")
    @pre_authorize(WORK)
    async def create_decision(self, request: Request, body: Valid[Body[DecisionCreateBody]]) -> Response:
        command = CreateDecision(
            current_principal(),
            body.question,
            tuple((option.letter, option.text) for option in body.options),
            body.recommended,
            mode=RunMode(body.mode) if body.mode is not None else None,
            run_id=body_id(body.run, "run", "/run"),
            project_id=body_id(body.project, "prj", "/project"),
            addressee_member_id=body_id(body.addressee, "mbr", "/addressee"),
            approves_step_ids=body_ids(body.approves_steps, "stp", "/approves_steps"),
            due_at=body.due_at,
        )
        return await self._gateway.send(request, command, _created)

    @get_mapping("/decisions/{decision_id}")
    @pre_authorize(READ)
    async def get_decision(self, decision_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, wanted = current_principal(), path_id(decision_id, "dec", "decision")
        return await self._past_or_now(
            principal, as_of, lambda moment: GetDecision(principal, wanted, moment), versioned=True
        )

    @post_mapping("/decisions/{decision_id}:decide")
    @pre_authorize(INBOX)
    async def decide(
        self,
        request: Request,
        decision_id: PathVar[str],
        body: Valid[Body[DecideBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = Decide(
            current_principal(),
            path_id(decision_id, "dec", "decision"),
            body.chosen,
            base_version=based_on(if_match, body.base_version),
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/decisions/{decision_id}:withdraw")
    @pre_authorize(WORK)
    async def withdraw_decision(
        self, request: Request, decision_id: PathVar[str], body: Valid[Body[WithdrawBody]]
    ) -> Response:
        command = WithdrawDecision(current_principal(), path_id(decision_id, "dec", "decision"), body.reason)
        return await self._gateway.send(request, command, Answer)
