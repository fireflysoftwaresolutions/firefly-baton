"""``/v1/handoffs`` (R35, claims.md P10): each operation sends its command or query on pyfly's buses, the mutating ones
through the command gateway (one unit with the idempotency key). ``@pre_authorize`` follows each operation's
``x-baton-authorization`` scopes; who sends, receives or may read a handoff is the service's to check, per handoff.

``getHandoff`` answers the handoff's ``ETag``; the contract guards the transitions by state (409
``transition-not-allowed``, ``already-accepted``), not by version, so they take no ``If-Match``.
"""

from __future__ import annotations

from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import Body, Header, PathVar, QueryParam, Valid, get_mapping, post_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_server.coordination.application.api import HeldToken
from baton_server.handoffs.adapters.web.models import (
    HandoffAcceptBody,
    HandoffCreateBody,
    HandoffDeclineBody,
    HeldTokenBody,
)
from baton_server.handoffs.adapters.web.representation import created_answer, handoff_answer, no_content
from baton_server.handoffs.application.commands import (
    AcceptHandoff,
    AcknowledgeHandoff,
    CreateHandoff,
    DeclineHandoff,
    DismissHandoff,
    GetHandoff,
    ListHandoffs,
    WithdrawHandoff,
)
from baton_server.handoffs.application.services import HandoffFilter, HandoffSpec, ReceiverSpec
from baton_server.handoffs.domain.handoffs import Evidence, HandoffState, ReceiverKind
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.versions import etag
from baton_server.shared.web.as_of import StateReads, parse_as_of
from baton_server.shared.web.commands import CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import body_id, path_id, query_bool, query_id

READ = "hasPermission('scope:read')"
HANDOFFS = "hasPermission('scope:handoffs')"
DIRECTIONS = ("sent", "received")


def _held(held: HeldTokenBody, index: int) -> HeldToken:
    claim = body_id(held.claim, "clm", f"/claims/{index}/claim")
    assert claim is not None  # noqa: S101 - the model requires it
    return HeldToken(claim, held.fencing_token)


def handoff_spec(body: HandoffCreateBody) -> HandoffSpec:
    receiver = body.receiver
    return HandoffSpec(
        receiver=ReceiverSpec(
            ReceiverKind(receiver.kind),
            member_id=body_id(receiver.member, "mbr", "/receiver/member"),
            session_id=body_id(receiver.session, "ses", "/receiver/session"),
            agent_id=body_id(receiver.agent, "agt", "/receiver/agent"),
            team_id=body_id(receiver.team, "team", "/receiver/team"),
        ),
        context=body.context.model_dump(exclude_none=True),
        project_id=body_id(body.project, "prj", "/project"),
        claims=tuple(_held(held, index) for index, held in enumerate(body.claims or ())),
        item_human_ids=tuple(dict.fromkeys(body.items or ())),
        run_ids=tuple(
            run for index, value in enumerate(body.runs or ()) if (run := body_id(value, "run", f"/runs/{index}"))
        ),
        evidence=tuple(Evidence(link.kind, link.ref) for link in body.evidence or ()),
        window_hours=body.window_hours,
        session_id=body_id(body.session, "ses", "/session"),
        accept_now=body.accept_now,
    )


def _state(state: str | None) -> HandoffState | None:
    if state is None:
        return None
    try:
        return HandoffState(state)
    except ValueError:
        raise ValidationFailed("state is a handoff state.", errors=[("/query/state", "unknown state")]) from None


@rest_controller
@request_mapping("/v1")
class HandoffController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus, reads: StateReads) -> None:
        self._gateway = gateway
        self._queries = queries
        self._reads = reads

    @get_mapping("/handoffs")
    @pre_authorize(READ)
    async def list_handoffs(
        self,
        project: QueryParam[str | None] = None,
        direction: QueryParam[str | None] = None,
        state: QueryParam[str | None] = None,
        pending: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        if direction is not None and direction not in DIRECTIONS:
            raise ValidationFailed("direction is sent or received.", errors=[("/query/direction", "sent or received")])
        handoff_filter = HandoffFilter(
            project_id=query_id(project, "prj", "project"),
            direction=direction,
            state=_state(state),
            pending=query_bool(pending, "pending"),
            page=PageRequest.of(limit, cursor),
        )
        principal = current_principal()
        found, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(ListHandoffs(principal, handoff_filter, moment)),
        )
        return JSONResponse(found, headers=at.headers())

    @post_mapping("/handoffs")
    @pre_authorize(HANDOFFS)
    async def create_handoff(self, request: Request, body: Valid[Body[HandoffCreateBody]]) -> Response:
        command = CreateHandoff(current_principal(), handoff_spec(body))
        return await self._gateway.send(request, command, created_answer)

    @get_mapping("/handoffs/{handoff_id}")
    @pre_authorize(READ)
    async def get_handoff(
        self,
        handoff_id: PathVar[str],
        x_baton_access_reason: Header[str | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal, wanted = current_principal(), path_id(handoff_id, "hof", "handoff")
        found, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(GetHandoff(principal, wanted, x_baton_access_reason, moment)),
        )
        headers = {**at.headers(), "ETag": etag(int(found["version"]))}
        return JSONResponse(found, headers=headers)

    @post_mapping("/handoffs/{handoff_id}:acknowledge")
    @pre_authorize(HANDOFFS)
    async def acknowledge_handoff(self, request: Request, handoff_id: PathVar[str]) -> Response:
        command = AcknowledgeHandoff(current_principal(), path_id(handoff_id, "hof", "handoff"))
        return await self._gateway.send(request, command, handoff_answer)

    @post_mapping("/handoffs/{handoff_id}:accept")
    @pre_authorize(HANDOFFS)
    async def accept_handoff(
        self, request: Request, handoff_id: PathVar[str], body: Valid[Body[HandoffAcceptBody]]
    ) -> Response:
        command = AcceptHandoff(
            current_principal(),
            path_id(handoff_id, "hof", "handoff"),
            body_id(body.session, "ses", "/session"),
            park=body.park,
        )
        return await self._gateway.send(request, command, handoff_answer)

    @post_mapping("/handoffs/{handoff_id}:decline")
    @pre_authorize(HANDOFFS)
    async def decline_handoff(
        self, request: Request, handoff_id: PathVar[str], body: Valid[Body[HandoffDeclineBody]]
    ) -> Response:
        command = DeclineHandoff(current_principal(), path_id(handoff_id, "hof", "handoff"), body.reason)
        return await self._gateway.send(request, command, handoff_answer)

    @post_mapping("/handoffs/{handoff_id}:withdraw")
    @pre_authorize(HANDOFFS)
    async def withdraw_handoff(self, request: Request, handoff_id: PathVar[str]) -> Response:
        command = WithdrawHandoff(current_principal(), path_id(handoff_id, "hof", "handoff"))
        return await self._gateway.send(request, command, handoff_answer)

    @post_mapping("/handoffs/{handoff_id}:dismiss")
    @pre_authorize(HANDOFFS)
    async def dismiss_handoff(self, request: Request, handoff_id: PathVar[str]) -> Response:
        command = DismissHandoff(current_principal(), path_id(handoff_id, "hof", "handoff"))
        return await self._gateway.send(request, command, no_content)
