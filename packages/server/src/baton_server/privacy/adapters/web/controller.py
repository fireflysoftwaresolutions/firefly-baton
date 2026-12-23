"""``/v1/data-requests`` (ADR 0016 decision 7, D55): each operation sends its command or query on pyfly's buses, the
mutating ones through the command gateway (one unit with the idempotency key). Authorization follows each
operation's ``x-baton-authorization``; whose request it is, the admin's recent sign-in and the person behind the
call are the service's to check.

The link is never stored under its idempotency key: a replay of the key issues a new reference (the earlier one
stops working) and answers its new link. The download streams the artifact's bytes as they were stored, with
``Cache-Control: no-store``. Data requests keep no versions, so their reads answer the present only: ``as_of``
answers 422.
"""

from __future__ import annotations

from typing import Any, cast

from pyfly.container import rest_controller
from pyfly.cqrs import CommandBus, QueryBus
from pyfly.cqrs.exceptions import CommandProcessingException
from pyfly.security import pre_authorize
from pyfly.web import Body, PathVar, QueryParam, Valid, get_mapping, post_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import Response

from baton_server.privacy.adapters.web.models import DataRequestAnswerBody, DataRequestCreateBody
from baton_server.privacy.application.commands import (
    ApproveDataRequest,
    CreateDataRequest,
    CreateDataRequestLink,
    DownloadDataRequestArtifact,
    GetDataRequest,
    ListDataRequests,
)
from baton_server.privacy.domain.requests import RequestKind
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.web.as_of import StateReads
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.problems import unwrap
from baton_server.shared.web.representation import body_id, json_answer, path_id

READ = "hasPermission('scope:read')"
ADMIN = "hasPermission('scope:admin') and hasPermission('role:admin')"
PREFIX = "dsr"
KIND = "data request"


def _present_only(as_of: str | None) -> None:
    if as_of is not None:
        raise ValidationFailed(
            "Data requests keep no past versions; leave as_of out to read the present.",
            errors=[("/query/as_of", "not supported")],
        )


@rest_controller
@request_mapping("/v1")
class DataRequestController:
    def __init__(self, gateway: CommandGateway, commands: CommandBus, queries: QueryBus, reads: StateReads) -> None:
        self._gateway = gateway
        self._commands = commands
        self._queries = queries
        self._reads = reads

    @get_mapping("/data-requests")
    @pre_authorize(READ)
    async def list_data_requests(
        self,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        _present_only(as_of)
        principal = current_principal()
        body, at = await self._reads.read(
            principal, None, lambda _: self._queries.query(ListDataRequests(principal, limit, cursor))
        )
        answer = json_answer(body)
        answer.headers.update(at.headers())
        return answer

    @post_mapping("/data-requests")
    @pre_authorize(READ)
    async def create_data_request(self, request: Request, body: Valid[Body[DataRequestCreateBody]]) -> Response:
        command = CreateDataRequest(
            current_principal(),
            RequestKind(body.kind),
            body_id(body.member, "mbr", "/member"),
            body.reason,
        )
        return await self._gateway.send(request, command, lambda answer: Answer(answer, 201))

    @get_mapping("/data-requests/{data_request_id}")
    @pre_authorize(READ)
    async def get_data_request(self, data_request_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        _present_only(as_of)
        principal, found = current_principal(), path_id(data_request_id, PREFIX, KIND)
        body, at = await self._reads.read(
            principal, None, lambda _: self._queries.query(GetDataRequest(principal, found))
        )
        answer = json_answer(body)
        answer.headers.update(at.headers())
        return answer

    @post_mapping("/data-requests/{data_request_id}:approve")
    @pre_authorize(ADMIN)
    async def approve_data_request(
        self, request: Request, data_request_id: PathVar[str], body: Valid[Body[DataRequestAnswerBody]]
    ) -> Response:
        command = ApproveDataRequest(
            current_principal(), path_id(data_request_id, PREFIX, KIND), body.approve, body.reason
        )
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/data-requests/{data_request_id}:link")
    @pre_authorize(READ)
    async def create_data_request_link(self, request: Request, data_request_id: PathVar[str]) -> Response:
        command = CreateDataRequestLink(current_principal(), path_id(data_request_id, PREFIX, KIND))

        async def anew(_: Answer) -> Answer:
            try:
                return Answer(await self._commands.send(command))
            except CommandProcessingException as wrapped:
                raise unwrap(wrapped) from wrapped

        return await self._gateway.send(request, command, Answer, omit=("url",), on_replay=anew)

    @get_mapping("/data-requests/{data_request_id}/artifact")
    @pre_authorize(READ)
    async def download_data_request_artifact(
        self, data_request_id: PathVar[str], ref: QueryParam[str | None] = None
    ) -> Response:
        command = DownloadDataRequestArtifact(current_principal(), path_id(data_request_id, PREFIX, KIND), ref)
        answer, _ = await self._gateway.run(command, Answer, call=None)
        content = cast("Any", answer.body)
        return Response(
            content=bytes(content),
            media_type="application/json",
            headers={"Cache-Control": "no-store"},
        )
