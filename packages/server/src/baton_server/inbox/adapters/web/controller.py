"""``/v1/requests`` and ``/v1/inbox`` (R37): each operation sends its command or query on pyfly's buses, the
mutating ones through the command gateway (one unit with the idempotency key). Authorization follows each
operation's ``x-baton-authorization``; who may answer, decline or withdraw is the handler's to check.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import Body, PathVar, QueryParam, Valid, get_mapping, post_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import Response

from baton_server.inbox.adapters.web.models import RequestAnswer, RequestCreate, RequestDecline, TakeInboxItemBody
from baton_server.inbox.application.commands import (
    AnswerRequest,
    CreateRequest,
    DeclineRequest,
    GetRequest,
    ListInbox,
    ListRequests,
    MarkInboxDone,
    TakeInboxItem,
    WithdrawRequest,
)
from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.api import approval_evidence
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.web.as_of import StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import body_id, json_answer, path_id, query_bool, query_id

READ = "hasPermission('scope:read')"
INBOX = "hasPermission('scope:inbox')"


def _versioned(body: dict[str, Any], status: int = 200) -> Answer:
    return Answer(body, status, {"ETag": f'"{body["version"]}"'})


@rest_controller
@request_mapping("/v1")
class InboxController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus, reads: StateReads) -> None:
        self._gateway = gateway
        self._queries = queries
        self._reads = reads

    # -- requests ------------------------------------------------------------------------------------------------

    @get_mapping("/requests")
    @pre_authorize(READ)
    async def list_requests(
        self,
        direction: QueryParam[str | None] = None,
        state: QueryParam[str | None] = None,
        project: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal, project_id = current_principal(), query_id(project, "prj", "project")

        def query(moment: AsOf | None) -> ListRequests:
            return ListRequests(principal, limit, cursor, direction, state, project_id, moment)

        body, at = await self._reads.read(principal, parse_as_of(as_of), lambda m: self._queries.query(query(m)))
        answer = json_answer(body)
        answer.headers.update(at.headers())
        return answer

    @post_mapping("/requests")
    @pre_authorize(INBOX)
    async def create_request(self, request: Request, body: Valid[Body[RequestCreate]]) -> Response:
        command = CreateRequest(
            current_principal(),
            kind=body.kind,
            text=body.text,
            to_member_id=body_id(body.to_member, "mbr", "/to_member"),
            to_team_id=body_id(body.to_team, "team", "/to_team"),
            to_agent_id=body_id(body.to_agent, "agt", "/to_agent"),
            project_id=body_id(body.project, "prj", "/project"),
            subject=body.subject,
            due_hours=body.due_hours,
            session_id=body_id(body.session, "ses", "/session"),
        )
        return await self._gateway.send(request, command, lambda answer: _versioned(answer, 201))

    @get_mapping("/requests/{request_id}")
    @pre_authorize(READ)
    async def get_request(self, request_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, found = current_principal(), path_id(request_id, "req", "request")
        body, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(GetRequest(principal, found, moment))
        )
        answer = json_answer(body, version=body["version"])
        answer.headers.update(at.headers())
        return answer

    @post_mapping("/requests/{request_id}:answer")
    @pre_authorize(INBOX)
    async def answer_request(
        self, request: Request, request_id: PathVar[str], body: Valid[Body[RequestAnswer]]
    ) -> Response:
        kind, evidence = approval_evidence(body.evidence or [])
        command = AnswerRequest(
            current_principal(),
            path_id(request_id, "req", "request"),
            body.text,
            approve=body.approve,
            evidence=evidence,
            evidence_kind=kind,
            accept=body.accept,
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/requests/{request_id}:decline")
    @pre_authorize(INBOX)
    async def decline_request(
        self, request: Request, request_id: PathVar[str], body: Valid[Body[RequestDecline]]
    ) -> Response:
        command = DeclineRequest(current_principal(), path_id(request_id, "req", "request"), body.reason)
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/requests/{request_id}:withdraw")
    @pre_authorize(INBOX)
    async def withdraw_request(self, request: Request, request_id: PathVar[str]) -> Response:
        command = WithdrawRequest(current_principal(), path_id(request_id, "req", "request"))
        return await self._gateway.send(request, command, _versioned)

    # -- the inbox -----------------------------------------------------------------------------------------------

    @get_mapping("/inbox")
    @pre_authorize(READ)
    async def list_inbox(
        self,
        done: QueryParam[str | None] = None,
        kind: QueryParam[str | None] = None,
        project: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
    ) -> Response:
        query = ListInbox(
            current_principal(),
            limit=limit,
            cursor=cursor,
            done=query_bool(done, "done"),
            kind=kind,
            project_id=query_id(project, "prj", "project"),
        )
        return json_answer(await self._queries.query(query))

    @post_mapping("/inbox/{inbox_item_id}:done")
    @pre_authorize(INBOX)
    async def mark_inbox_done(self, request: Request, inbox_item_id: PathVar[str]) -> Response:
        command = MarkInboxDone(current_principal(), path_id(inbox_item_id, "inb", "inbox item"))
        return await self._gateway.send(request, command, lambda _: Answer(None, 204))

    @post_mapping("/inbox/{inbox_item_id}:take")
    @pre_authorize(INBOX)
    async def take_inbox_item(self, request: Request, inbox_item_id: PathVar[str]) -> Response:
        body = await _optional_body(request, TakeInboxItemBody)
        for_person = body.for_ == "person"
        command = TakeInboxItem(current_principal(), path_id(inbox_item_id, "inb", "inbox item"), for_person)
        return await self._gateway.send(request, command, Answer)


async def _optional_body[B: BaseModel](request: Request, model: type[B]) -> B:
    """A JSON body the contract makes optional: none reads as the model's defaults; a malformed one is 422."""
    raw = await request.body()
    try:
        return model.model_validate_json(raw) if raw.strip() else model()
    except PydanticValidationError as invalid:
        errors = [("/" + "/".join(str(part) for part in error["loc"]), error["msg"]) for error in invalid.errors()]
        raise ValidationFailed("The body does not match the operation.", errors=errors) from None
