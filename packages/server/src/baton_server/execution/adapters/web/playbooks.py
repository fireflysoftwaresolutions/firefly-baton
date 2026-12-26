"""Playbook runs over HTTP (contracts/openapi.yaml): ``startPlaybookRun``, ``postCheckpoint``,
``postActivityCheckpoint``, ``listStepCheckpoints``, ``resumeStep`` and ``reassignStep``.

Each operation sends its command or query on pyfly's buses; the writes go through the command gateway (one unit with
the idempotency key). ``listStepCheckpoints`` reads now or ``as_of`` a past moment in one read-only unit
(``StateReads``). Authorization follows each operation's ``x-baton-authorization`` scopes; the project role, the
step's assignee and the run's owner are the services' to check.
"""

from __future__ import annotations

from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import Body, PathVar, QueryParam, Valid, get_mapping, post_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import Response

from baton_server.execution.adapters.web.models import (
    CheckpointCreateBody,
    PlaybookStartBody,
    StepReassignBody,
    StepResumeBody,
)
from baton_server.execution.application.assignments import AssigneeSpec
from baton_server.execution.application.commands import (
    ListStepCheckpoints,
    PostActivityCheckpoint,
    PostCheckpoint,
    ReassignStep,
    ResumeStep,
    StartPlaybookRun,
)
from baton_server.execution.application.playbooks import PlaybookStart
from baton_server.execution.domain.work import RunMode
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.web.as_of import StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import body_id, json_answer, path_id

READ = "hasPermission('scope:read')"
WORK = "hasPermission('scope:work')"
LEDGER = "hasPermission('scope:ledger')"
NAMESPACES = ("baton", "org")


def playbook_start(namespace: str, name: str, body: PlaybookStartBody) -> PlaybookStart:
    """A ``PlaybookStart`` body with each id decoded at its pointer."""
    if namespace not in NAMESPACES:
        raise ValidationFailed("A playbook's namespace is baton or org.", errors=[("/path/namespace", "unknown")])
    project_id = body_id(body.project, "prj", "/project")
    assert project_id is not None  # noqa: S101 - the body requires it
    assignments = {
        key: AssigneeSpec(
            member_id=body_id(value.member, "mbr", f"/assignments/{key}/member"),
            agent_id=body_id(value.agent, "agt", f"/assignments/{key}/agent"),
        )
        for key, value in body.assignments.items()
    }
    return PlaybookStart(
        namespace=namespace,
        name=name,
        project_id=project_id,
        version=body.version,
        session_id=body_id(body.session, "ses", "/session"),
        item=body.item,
        title=body.title,
        plan=body.plan,
        mode=RunMode(body.mode),
        inputs=dict(body.inputs),
        assignments=assignments,
        skip=tuple(body.skip),
        reason=body.reason,
    )


@rest_controller
@request_mapping("/v1")
class PlaybookRunController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus, reads: StateReads) -> None:
        self._gateway = gateway
        self._queries = queries
        self._reads = reads

    @post_mapping("/playbooks/{namespace}/{name}:start")
    @pre_authorize(WORK)
    async def start_playbook_run(
        self, request: Request, namespace: PathVar[str], name: PathVar[str], body: Valid[Body[PlaybookStartBody]]
    ) -> Response:
        command = StartPlaybookRun(current_principal(), playbook_start(namespace, name, body))
        return await self._gateway.send(request, command, lambda run: Answer(run, 201))

    @post_mapping("/runs/{run_id}/steps/{step_id}/checkpoints")
    @pre_authorize(WORK)
    async def post_checkpoint(
        self, request: Request, run_id: PathVar[str], step_id: PathVar[str], body: Valid[Body[CheckpointCreateBody]]
    ) -> Response:
        command = PostCheckpoint(
            current_principal(),
            path_id(run_id, "run", "run"),
            path_id(step_id, "stp", "step"),
            body.note,
            session_id=body_id(body.session, "ses", "/session"),
        )
        return await self._gateway.send(request, command, lambda checkpoint: Answer(checkpoint, 201))

    @post_mapping("/activities/{activity_id}/checkpoints")
    @pre_authorize(LEDGER)
    async def post_activity_checkpoint(
        self, request: Request, activity_id: PathVar[str], body: Valid[Body[CheckpointCreateBody]]
    ) -> Response:
        command = PostActivityCheckpoint(
            current_principal(),
            path_id(activity_id, "act", "activity"),
            body.note,
            session_id=body_id(body.session, "ses", "/session"),
        )
        return await self._gateway.send(request, command, lambda checkpoint: Answer(checkpoint, 201))

    @get_mapping("/runs/{run_id}/steps/{step_id}/checkpoints")
    @pre_authorize(READ)
    async def list_step_checkpoints(
        self,
        run_id: PathVar[str],
        step_id: PathVar[str],
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        run, step = path_id(run_id, "run", "run"), path_id(step_id, "stp", "step")
        page = PageRequest.of(limit, cursor)
        body, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(ListStepCheckpoints(principal, run, step, page, moment)),
        )
        answer = json_answer(body)
        answer.headers.update(at.headers())
        return answer

    @post_mapping("/runs/{run_id}/steps/{step_id}:resume")
    @pre_authorize(WORK)
    async def resume_step(
        self, request: Request, run_id: PathVar[str], step_id: PathVar[str], body: Valid[Body[StepResumeBody]]
    ) -> Response:
        session_id = body_id(body.session, "ses", "/session")
        assert session_id is not None  # noqa: S101 - the body requires it
        command = ResumeStep(
            current_principal(),
            path_id(run_id, "run", "run"),
            path_id(step_id, "stp", "step"),
            session_id,
            base_version=body.base_version,
        )
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/runs/{run_id}/steps/{step_id}:reassign")
    @pre_authorize(WORK)
    async def reassign_step(
        self, request: Request, run_id: PathVar[str], step_id: PathVar[str], body: Valid[Body[StepReassignBody]]
    ) -> Response:
        member_id = body_id(body.assignee_member, "mbr", "/assignee_member")
        team_id = body_id(body.assignee_team, "team", "/assignee_team")
        agent_id = body_id(body.assignee_agent, "agt", "/assignee_agent")
        # an unknown holder is refused at the field that named it (the spec refuses anything but exactly one)
        named = "/assignee_member" if member_id else "/assignee_team" if team_id else "/assignee_agent"
        to = AssigneeSpec(member_id=member_id, team_id=team_id, agent_id=agent_id, pointer=named)
        command = ReassignStep(
            current_principal(),
            path_id(run_id, "run", "run"),
            path_id(step_id, "stp", "step"),
            to,
            body.reason,
            base_version=body.base_version,
        )
        return await self._gateway.send(request, command, Answer)
