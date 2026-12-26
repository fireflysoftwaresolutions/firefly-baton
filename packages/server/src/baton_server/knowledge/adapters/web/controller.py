"""``/v1/lessons`` (R29): each operation sends its command or query on pyfly's buses, the mutating ones through the
command gateway (one unit with the idempotency key). Authorization follows each operation's
``x-baton-authorization``; who may see, change or confirm a lesson is the handler's to check. ``listLessons`` and
``getLesson`` run in ``StateReads``: they answer ``Baton-Journal-Position`` and, with ``as_of``, the lessons as they
stood at that moment with ``Baton-As-Of`` (ADR 0036).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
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

from baton_server.knowledge.adapters.web.models import (
    LessonAnchorsBody,
    LessonConfirm,
    LessonCreate,
    LessonMerge,
    LessonRecur,
    LessonRetire,
    LessonsConfirm,
    LessonSupersede,
    LessonUpdate,
    RecallRequest,
)
from baton_server.knowledge.application.commands import (
    ConfirmLesson,
    ConfirmLessons,
    CreateLesson,
    GetLesson,
    ListLessons,
    MergeLessons,
    RecallLessons,
    RecurLesson,
    RetireLesson,
    SupersedeLesson,
    UpdateLesson,
)
from baton_server.knowledge.application.lessons import LessonText
from baton_server.knowledge.domain.lessons import LessonAnchors
from baton_server.knowledge.domain.values import UNSET
from baton_server.shared.kernel.versions import etag
from baton_server.shared.web.as_of import StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import based_on, body_id, query_bool, query_id

READ = "hasPermission('scope:read')"
WORK = "hasPermission('scope:work')"


def anchors_of(body: LessonAnchorsBody | None) -> LessonAnchors:
    if body is None:
        return LessonAnchors()
    return LessonAnchors(
        files=tuple(body.files),
        commands=tuple(body.commands),
        errors=tuple(body.errors),
        activities=tuple(body.activities),
        stack=tuple(body.stack),
    )


def _versioned(body: dict[str, Any], status: int = 200) -> Answer:
    return Answer(body, status, {"ETag": f'"{body["version"]}"'})


@rest_controller
@request_mapping("/v1")
class LessonController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus, reads: StateReads) -> None:
        self._gateway = gateway
        self._queries = queries
        self._reads = reads

    @get_mapping("/lessons")
    @pre_authorize(READ)
    async def list_lessons(
        self,
        project: QueryParam[str | None] = None,
        status: QueryParam[str | None] = None,
        scope: QueryParam[str | None] = None,
        q: QueryParam[str | None] = None,
        shared: QueryParam[str | None] = None,
        recorded_by: QueryParam[str | None] = None,
        recorded_trust: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        query = ListLessons(
            principal,
            limit=limit,
            cursor=cursor,
            project_id=query_id(project, "prj", "project"),
            status=status,
            scope=scope,
            text=q,
            shared=query_bool(shared, "shared"),
            recorded_by=query_id(recorded_by, "mbr", "recorded_by"),
            recorded_trust=recorded_trust,
        )
        found, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(replace(query, moment=moment))
        )
        return JSONResponse(found, headers=at.headers())

    @post_mapping("/lessons")
    @pre_authorize(WORK)
    async def create_lesson(self, request: Request, body: Valid[Body[LessonCreate]]) -> Response:
        command = CreateLesson(
            current_principal(),
            scope_kind=body.scope.kind,
            title=body.title,
            kind=body.kind,
            severity=body.severity,
            texts=LessonText(body.happened, body.cause, body.fix, body.prevention, body.detection),
            anchors=anchors_of(body.anchors),
            project_id=body_id(body.scope.project, "prj", "/scope/project"),
            initiative_id=body_id(body.scope.initiative, "ini", "/scope/initiative"),
        )
        return await self._gateway.send(request, command, lambda answer: _versioned(answer, 201))

    @get_mapping("/lessons/{lesson_id}")
    @pre_authorize(READ)
    async def get_lesson(self, lesson_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal = current_principal()
        body, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(GetLesson(principal, lesson_id, moment))
        )
        return JSONResponse(body, headers={"ETag": etag(body["version"]), **at.headers()})

    @patch_mapping("/lessons/{lesson_id}")
    @pre_authorize(WORK)
    async def update_lesson(
        self,
        request: Request,
        lesson_id: PathVar[str],
        body: Valid[Body[LessonUpdate]],
        if_match: Header[str | None] = None,
    ) -> Response:
        sent = body.model_fields_set
        command = UpdateLesson(
            current_principal(),
            lesson_id,
            based_on=based_on(if_match, body.base_version),
            why=body.why,
            title=body.title if body.title is not None else UNSET,
            severity=body.severity if body.severity is not None else UNSET,
            status=body.status if body.status is not None else UNSET,
            texts=LessonText(body.happened, body.cause, body.fix, body.prevention, body.detection),
            prevention_kind=body.prevention_kind if body.prevention_kind is not None else UNSET,
            prevention_ref=body.prevention_ref if body.prevention_ref is not None else UNSET,
            anchors=anchors_of(body.anchors) if "anchors" in sent else UNSET,
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/lessons/{lesson_id}:recur")
    @pre_authorize(WORK)
    async def recur_lesson(self, request: Request, lesson_id: PathVar[str], body: Valid[Body[LessonRecur]]) -> Response:
        command = RecurLesson(
            current_principal(), lesson_id, body.evidence, session_id=body_id(body.session, "ses", "/session")
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/lessons/{lesson_id}:supersede")
    @pre_authorize(WORK)
    async def supersede_lesson(
        self, request: Request, lesson_id: PathVar[str], body: Valid[Body[LessonSupersede]]
    ) -> Response:
        command = SupersedeLesson(current_principal(), lesson_id, body.by, body.reason)
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/lessons/{lesson_id}:retire")
    @pre_authorize(WORK)
    async def retire_lesson(
        self, request: Request, lesson_id: PathVar[str], body: Valid[Body[LessonRetire]]
    ) -> Response:
        command = RetireLesson(current_principal(), lesson_id, body.reason)
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/lessons/{lesson_id}:confirm")
    @pre_authorize(WORK)
    async def confirm_lesson(
        self, request: Request, lesson_id: PathVar[str], body: Valid[Body[LessonConfirm]]
    ) -> Response:
        command = ConfirmLesson(current_principal(), lesson_id, based_on=body.base_version)
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/lessons:confirm")
    @pre_authorize(WORK)
    async def confirm_lessons(self, request: Request, body: Valid[Body[LessonsConfirm]]) -> Response:
        project_id = body_id(body.project, "prj", "/project")
        assert project_id is not None  # noqa: S101 - required by the body model
        command = ConfirmLessons(
            current_principal(),
            project_id,
            body.expected_count,
            lessons=tuple(body.lessons or ()),
            recorded_by=body_id(body.recorded_by, "mbr", "/recorded_by"),
            recorded_trust=body.recorded_trust,
        )
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/lessons:merge")
    @pre_authorize(WORK)
    async def merge_lessons(self, request: Request, body: Valid[Body[LessonMerge]]) -> Response:
        command = MergeLessons(current_principal(), body.keep, tuple(body.merge), body.reason)
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/lessons:recall")
    @pre_authorize(READ)
    async def recall_lessons(self, request: Request, body: Valid[Body[RecallRequest]]) -> Response:
        command = RecallLessons(
            current_principal(),
            session_id=body_id(body.session, "ses", "/session"),
            project_id=body_id(body.project, "prj", "/project"),
            paths=tuple(body.paths),
            commands=tuple(body.commands),
            errors=tuple(body.errors),
            kind_of_work=body.kind_of_work,
            limit=body.limit,
        )
        return await self._gateway.send(request, command, Answer)
