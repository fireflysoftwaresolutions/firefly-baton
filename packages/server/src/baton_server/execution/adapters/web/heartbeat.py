"""Every call with a session token is its session's heartbeat (ADR 0037 decision 3).

A session that is active, idle or stale resumes on its next call: the call itself beats, as an MCP call does
(``TouchSession``, a heartbeat with activity), so a CLI session needs no beat of its own between its commands. The
filter runs once the caller is authenticated and inside the rate limit, before the operation, in a unit of its own.

Calls that beat on their own are left alone: the heartbeat and the end of the session, the hook events (the hook
service beats for each) and ``/mcp`` (each tool touches the session it resolves). A session the caller cannot touch
(it ended in the meantime) leaves the call to answer on its own terms.

A session beats at most once every 15 seconds on a replica (D358, ``shared.web.beats``): a session an SDK drives
(ADR 0050 decision 2) can call many times a second, reads included, and a call 15 seconds after the last beat still
wakes it.
"""

from __future__ import annotations

import contextlib
import re
from typing import Final, cast

from pyfly.container import component, order
from pyfly.web import OncePerRequestFilter
from pyfly.web.ports.filter import CallNext
from starlette.requests import Request
from starlette.responses import Response

from baton_server.execution.application.commands import TouchSession
from baton_server.execution.application.sessions import TOKEN_KIND_SESSION
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.web.beats import BeatThrottle
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import optional_principal
from baton_server.shared.web.security import RATE_LIMIT_ORDER

HEARTBEAT_ORDER: Final = RATE_LIMIT_ORDER + 50

BEATS_ON_ITS_OWN: Final = re.compile(r"^/v1/(sessions/[^/:]+(/heartbeat|:end|/events)|git-events|replay)/?$|^/mcp(/|$)")
"""The heartbeat, the end, the hook events and ``/mcp``: each touches the session itself, or must not."""


@component
@order(HEARTBEAT_ORDER)
class SessionCallHeartbeat(OncePerRequestFilter):
    def __init__(self, gateway: CommandGateway) -> None:
        self._gateway = gateway
        self.throttle = BeatThrottle()

    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        principal = optional_principal()
        if (
            principal is not None
            and principal.session_id is not None
            and principal.token_kind == TOKEN_KIND_SESSION
            and not BEATS_ON_ITS_OWN.match(request.url.path)
            and self.throttle.due(principal.session_id)
        ):
            # a session that ended in the meantime leaves the call to answer as it would without a session
            with contextlib.suppress(NotFound):
                await self._gateway.run(TouchSession(principal, principal.session_id), Answer, call=None)
        return cast("Response", await call_next(request))
