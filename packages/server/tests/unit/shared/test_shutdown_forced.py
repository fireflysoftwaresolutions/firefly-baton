"""The server ``baton-server`` serves on waits for a request in flight when it is asked to stop, and stops at once,
ending that request, when the stop is forced. A forced stop still ends the application's lifespan: its shutdown runs
when it is quick, and is cut short with a warning when it is not, never with an error and a traceback.

The stop flags are set as Uvicorn's signal handler sets them for a first and a second Ctrl+C, so no signal is sent and
the case runs on Windows as on macOS and Linux. ``tests/integration/test_shutdown.py`` sends the signals to a real
``baton-server``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
import uvicorn

from baton_server import main
from baton_server.main import FORCED_SHUTDOWN_SECONDS, BatonServer

FORCED_STOP_SECONDS = 2.0
GRACEFUL_TIMEOUT = 30
"""The graceful-shutdown timeout of the server under test: far longer than a forced stop may take."""
WAITING = "Waiting for connections to close"
"""What Uvicorn logs once it waits for the open connections, after it has stopped taking new ones."""

type Receive = Callable[[], Awaitable[dict[str, Any]]]
type Send = Callable[[dict[str, Any]], Awaitable[None]]


class Held:
    """An application that holds each request until its client disconnects, and says when it got one and when it
    saw the disconnect. With a lifespan, its shutdown takes ``shutdown_seconds`` (forever when ``None``)."""

    def __init__(self, shutdown_seconds: float | None = 0.0) -> None:
        self.received = asyncio.Event()
        self.disconnected = asyncio.Event()
        self.shutdown_seconds = shutdown_seconds
        self.shut_down = False
        self.lifespan: asyncio.Task[Any] | None = None

    async def __call__(self, scope: dict[str, Any], receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
            return
        if scope["type"] != "http":
            return
        self.received.set()
        while (await receive())["type"] != "http.disconnect":
            pass
        self.disconnected.set()

    async def _lifespan(self, receive: Receive, send: Send) -> None:
        self.lifespan = asyncio.current_task()
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                if self.shutdown_seconds is None:
                    await asyncio.Event().wait()  # a shutdown that never ends
                await asyncio.sleep(self.shutdown_seconds or 0)
                self.shut_down = True
                await send({"type": "lifespan.shutdown.complete"})
                return


class Logged(logging.Handler):
    """Says when a record whose message holds ``text`` is logged."""

    def __init__(self, text: str) -> None:
        super().__init__(logging.INFO)
        self.text = text
        self.seen = asyncio.Event()

    def emit(self, record: logging.LogRecord) -> None:
        if self.text in record.getMessage():
            self.seen.set()


class Warned:
    """Stands for ``baton_server.main``'s logger: the warnings it was given."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def warning(self, event: str, **fields: Any) -> None:
        self.events.append(event)


async def _started(server: uvicorn.Server, serving: asyncio.Task[None]) -> None:
    async with asyncio.timeout(5):
        # Uvicorn marks its start with a flag only, so the wait looks, bounded by the timeout.
        while not (server.started or serving.done()):  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    assert server.started, "the server did not start"


async def test_a_forced_stop_ends_a_request_still_in_flight_at_once(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="uvicorn.error")  # restored when the test ends
    waiting = Logged(WAITING)
    logging.getLogger("uvicorn.error").addHandler(waiting)
    application = Held()
    server = BatonServer(
        uvicorn.Config(
            application,
            host="127.0.0.1",
            port=0,
            lifespan="off",
            log_config=None,
            timeout_graceful_shutdown=GRACEFUL_TIMEOUT,
        )
    )
    serving = asyncio.create_task(server.serve())
    try:
        await _started(server, serving)
        port = server.servers[0].sockets[0].getsockname()[1]
        _, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 400\r\n\r\nthe rest never comes")
        async with asyncio.timeout(5):
            await application.received.wait()

        server.should_exit = True  # a first Ctrl+C: the request in flight may still finish
        async with asyncio.timeout(5):
            await waiting.seen.wait()
        assert not application.disconnected.is_set(), "the first stop ended the request in flight"
        assert not serving.done(), "the first stop did not wait for the request in flight"

        server.force_exit = True  # a second Ctrl+C
        async with asyncio.timeout(FORCED_STOP_SECONDS):
            await serving
        assert application.disconnected.is_set()
        writer.close()
    finally:
        serving.cancel()
        logging.getLogger("uvicorn.error").removeHandler(waiting)


def _errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    """What Uvicorn logged at error or above, with any traceback it attached."""
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR]


async def _forced_stop_in_flight(application: Held) -> tuple[BatonServer, asyncio.Task[None]]:
    """A server on ``application`` with its lifespan on, stopped as by a first and a second Ctrl+C while a request
    is in flight; the server's task is still stopping when this returns."""
    server = BatonServer(
        uvicorn.Config(
            application,
            host="127.0.0.1",
            port=0,
            lifespan="on",
            log_config=None,
            timeout_graceful_shutdown=GRACEFUL_TIMEOUT,
        )
    )
    serving = asyncio.create_task(server.serve())
    await _started(server, serving)
    port = server.servers[0].sockets[0].getsockname()[1]
    _, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(b"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 400\r\n\r\nthe rest never comes")
    async with asyncio.timeout(5):
        await application.received.wait()
    server.should_exit = True
    server.force_exit = True
    return server, serving


async def test_a_forced_stop_runs_a_quick_application_shutdown_and_ends_the_lifespan_cleanly(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    warned = Warned()
    monkeypatch.setattr(main, "_log", warned)
    application = Held(shutdown_seconds=0.05)
    _, serving = await _forced_stop_in_flight(application)
    try:
        async with asyncio.timeout(FORCED_STOP_SECONDS):
            await serving
    finally:
        serving.cancel()
    assert application.shut_down, "the forced stop skipped the application's shutdown"
    assert application.lifespan is not None
    assert application.lifespan.done(), "the lifespan was left running"
    assert _errors(caplog) == []
    assert "a forced stop cuts the application's shutdown short" not in warned.events


async def test_a_forced_stop_cuts_a_slow_application_shutdown_short_with_one_warning_and_no_traceback(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    warned = Warned()
    monkeypatch.setattr(main, "_log", warned)
    application = Held(shutdown_seconds=None)
    _, serving = await _forced_stop_in_flight(application)
    try:
        async with asyncio.timeout(FORCED_SHUTDOWN_SECONDS + 1):
            await serving
    finally:
        serving.cancel()
    assert warned.events.count("a forced stop cuts the application's shutdown short") == 1
    lifespan = application.lifespan
    assert lifespan is not None
    assert not lifespan.done()
    lifespan.cancel()  # as asyncio.run cancels what is left once the server has stopped
    with contextlib.suppress(asyncio.CancelledError):
        await lifespan
    assert not application.shut_down
    assert _errors(caplog) == [], "the lifespan's cancellation was logged as an error"
