"""``GET /v1/stream`` (``streamEvents``, contracts/events.md "Live stream"): the reader's live events as
``text/event-stream``.

A reconnect with ``Last-Event-ID`` first replays every later event of the last 2 hours in order, none twice, or one
``stream.reload`` when the id is older than the table holds (R10.2); then live events follow as the replica's LISTEN
connection delivers them, with a ``: keep-alive`` comment every 15 seconds. Each event reaches the reader only when
the reader may see it, checked per event (C-BE-17); the stream limits answer 429 or 503 before it opens (C-BE-18).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from pyfly.container import rest_controller
from pyfly.security import pre_authorize
from pyfly.web import Header, QueryParam, request_mapping
from pyfly.web.sse import sse_mapping
from starlette.requests import Request

from baton_server.integration.live.components import LiveFanOut
from baton_server.integration.live.stream import (
    KEEP_ALIVE_FRAME,
    KEEP_ALIVE_SECONDS,
    RELOAD_FRAME,
    StreamFilter,
    StreamHub,
    Subscriber,
    parse_last_event_id,
    project_filter,
    sse_frame,
)
from baton_server.shared.web.principal import current_principal

READ = "hasPermission('scope:read')"


async def events(
    hub: StreamHub, subscriber: Subscriber, last_event_id: int | None, *, keep_alive: float = KEEP_ALIVE_SECONDS
) -> AsyncIterator[str]:
    """The stream's frames: a keep-alive at once, then the replay after ``last_event_id``, then live events and
    keep-alives until the stream closes (a revocation, a full queue, the reader leaving, or the replica stopping,
    which sends a last ``stream.reload`` so the reader reconnects elsewhere).

    The first keep-alive is what sends the answer's headers: pyfly's filter chain holds a response's start until its
    first body frame, so a quiet stream would otherwise answer nothing until the first event or keep-alive tick."""
    sent = last_event_id or 0
    try:
        yield KEEP_ALIVE_FRAME
        if last_event_id is not None:
            async for replayed in hub.replay(subscriber, last_event_id):
                if isinstance(replayed, str):
                    yield RELOAD_FRAME
                    sent = 0
                    break
                row, event = replayed
                sent = max(sent, row.id)
                yield sse_frame(row, event)
        while not subscriber.closed:
            try:
                item = await asyncio.wait_for(subscriber.queue.get(), timeout=keep_alive)
            except TimeoutError:
                yield KEEP_ALIVE_FRAME
                continue
            if item is None:
                break
            row, event = item
            if row.id <= sent:
                continue
            sent = row.id
            yield sse_frame(row, event)
        if subscriber.reconnect_elsewhere:
            yield RELOAD_FRAME
    finally:
        hub.close(subscriber)


@rest_controller
@request_mapping("/v1")
class LiveController:
    def __init__(self, fan_out: LiveFanOut) -> None:
        self._hub = fan_out.hub

    @sse_mapping("/stream")
    @pre_authorize(READ)
    async def stream_events(
        self,
        request: Request,
        types: QueryParam[str | None] = None,
        member: QueryParam[str | None] = None,
        last_event_id: Header[str | None] = None,
    ) -> AsyncIterator[str]:
        """``project`` repeats, so it is read from the query string itself."""
        wanted = StreamFilter(
            projects=project_filter(request.query_params.getlist("project")),
            type_prefixes=tuple(prefix.strip() for prefix in (types or "").split(",") if prefix.strip()),
            mine_only=member == "me",
        )
        subscriber = self._hub.open(current_principal(), wanted)
        return events(self._hub, subscriber, parse_last_event_id(last_event_id))
