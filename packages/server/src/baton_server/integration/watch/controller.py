"""``postWatchEvents`` (contracts/openapi.yaml, ADR 0039 decision 4): ``baton watch`` reports what it observed in the
folder sources mapped on the device, and gets back the conflicts to show as desktop notifications. The device token
with the claims scope; idempotent by device and ``client_seq``, so the operation takes no ``Idempotency-Key``."""

from __future__ import annotations

from pyfly.container import rest_controller
from pyfly.security import pre_authorize
from pyfly.web import Body, Valid, post_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import Response

from baton_server.integration.watch.commands import PostWatchEvents
from baton_server.integration.watch.models import WatchEventBatchBody
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal

CLAIMS = "hasPermission('scope:claims')"


@rest_controller
@request_mapping("/v1")
class WatchController:
    def __init__(self, gateway: CommandGateway) -> None:
        self._gateway = gateway

    @post_mapping("/watch/events")
    @pre_authorize(CLAIMS)
    async def post_watch_events(self, request: Request, body: Valid[Body[WatchEventBatchBody]]) -> Response:
        return await self._gateway.send(request, PostWatchEvents(current_principal(), body.wire()), Answer)
