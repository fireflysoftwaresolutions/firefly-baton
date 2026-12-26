"""The hook endpoints (contracts/hooks.md "Endpoints"): ``startSession``, ``postSessionEvent``, ``postGitEvent`` and
``replaySession``. Each sends its command through the command gateway: one unit with the event's idempotency key,
retried whole on a transient database failure. A replayed start answers its stored body with a new session token.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, cast

from pyfly.container import rest_controller
from pyfly.cqrs import CommandBus
from pyfly.security import pre_authorize
from pyfly.web import Body, PathVar, Valid, post_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import Response

from baton_protocol.ids import decode
from baton_server.integration.hooks.commands import (
    PostGitEvent,
    PostSessionEvent,
    ReissueSessionToken,
    ReplaySession,
    StartSession,
)
from baton_server.integration.hooks.models import GitEventBody, HookEventBody, ReplayBatchBody, StartBody
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import path_id

CLAIMS = "hasPermission('scope:claims')"
SECRET = ("session_token",)


@rest_controller
@request_mapping("/v1")
class HookController:
    def __init__(self, gateway: CommandGateway, commands: CommandBus) -> None:
        self._gateway = gateway
        self._commands = commands

    @post_mapping("/sessions")
    @pre_authorize(CLAIMS)
    async def start_session(self, request: Request, body: Valid[Body[StartBody]]) -> Response:
        principal = current_principal()
        return await self._gateway.send(
            request,
            StartSession(principal, body.wire(), cloud_on_connector=True),
            lambda started: Answer(started, 200 if started["resumed"] else 201),
            omit=SECRET,
            on_replay=self._reissued(principal),
        )

    def _reissued(self, principal: Principal) -> Callable[[Answer], Awaitable[Answer]]:
        async def reissue(stored: Answer) -> Answer:
            body = dict(cast("dict[str, Any]", stored.body))
            session_id = decode(str(body["session"]["id"]), "ses")
            body["session_token"] = await self._commands.send(ReissueSessionToken(principal, session_id))
            return Answer(body, stored.status, stored.headers)

        return reissue

    @post_mapping("/sessions/{session_id}/events")
    @pre_authorize(CLAIMS)
    async def post_session_event(
        self, request: Request, session_id: PathVar[str], body: Valid[Body[HookEventBody]]
    ) -> Response:
        command = PostSessionEvent(current_principal(), path_id(session_id, "ses", "session"), body.wire())
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/git-events")
    @pre_authorize(CLAIMS)
    async def post_git_event(self, request: Request, body: Valid[Body[GitEventBody]]) -> Response:
        return await self._gateway.send(request, PostGitEvent(current_principal(), body.wire()), Answer)

    @post_mapping("/replay")
    @pre_authorize(CLAIMS)
    async def replay_session(self, request: Request, body: Valid[Body[ReplayBatchBody]]) -> Response:
        return await self._gateway.send(request, ReplaySession(current_principal(), body.wire()), Answer)
