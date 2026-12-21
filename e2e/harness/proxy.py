"""A TCP proxy between the clients and the server that can make baton unreachable, slow, or reachable again.

The CLI's ``BATON_URL`` points at the proxy, so a scenario can cut a laptop off (``blackhole``: connections hang;
``reset``: connections drop; ``refuse``: nothing listens), slow the server down (``delay``), and bring it back
(``forward``), while the server itself keeps running for the other members. The proxy counts the connections it
accepts, so a scenario can show that the CLI skipped the network during its back-off (contracts/hooks.md, "Timeouts
and budgets").
"""

from __future__ import annotations

import asyncio
import socket
import struct
import threading
from concurrent.futures import Future
from types import TracebackType
from typing import Literal, Self

from e2e.harness import processes

Mode = Literal["forward", "blackhole", "reset", "refuse", "delay"]
_CHUNK = 65536


class FaultProxy:
    def __init__(self, upstream_port: int, *, upstream_host: str = "127.0.0.1", port: int | None = None) -> None:
        self.upstream = (upstream_host, upstream_port)
        self.port = port or processes.free_port()
        self.mode: Mode = "forward"
        self.delay_seconds = 0.0
        self.connections = 0
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="fault-proxy", daemon=True)
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    # Modes.

    def forward(self) -> None:
        self._set("forward")

    def blackhole(self) -> None:
        """Accept and never answer: the client's own timeout is what ends the call."""
        self._set("blackhole")

    def reset(self) -> None:
        """Accept and drop at once with a TCP reset."""
        self._set("reset")

    def refuse(self) -> None:
        """Stop listening: connections are refused, as when the server's host is down."""
        self._set("refuse")

    def delay(self, seconds: float) -> None:
        """Forward, but hold every answer for ``seconds`` before passing it on."""
        self.delay_seconds = seconds
        self._set("delay")

    def _set(self, mode: Mode) -> None:
        was = self.mode
        self.mode = mode
        if mode == "refuse" and was != "refuse":
            self._call(self._close_listener())
        elif mode != "refuse" and was == "refuse":
            self._call(self._listen())
        if mode in {"blackhole", "reset", "refuse"}:
            self._call(self._drop_open_connections())

    # Lifecycle.

    def start(self) -> Self:
        self._thread.start()
        self._call(self._listen())
        return self

    def stop(self) -> None:
        self._call(self._close_listener())
        self._call(self._drop_open_connections())
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)
        self._loop.close()

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.stop()

    def _call(self, coroutine: object) -> None:
        future: Future[None] = asyncio.run_coroutine_threadsafe(coroutine, self._loop)  # pyright: ignore[reportArgumentType]
        future.result(timeout=10)

    async def _listen(self) -> None:
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", self.port, reuse_address=True)

    async def _close_listener(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _drop_open_connections(self) -> None:
        for task in list(self._tasks):
            task.cancel()

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        try:
            if self.mode == "reset":
                _abort(writer)
                return
            if self.mode == "blackhole":
                while await reader.read(_CHUNK):
                    pass
                return
            upstream_reader, upstream_writer = await asyncio.open_connection(*self.upstream)
            try:
                await asyncio.gather(
                    self._pipe(reader, upstream_writer, answers=False),
                    self._pipe(upstream_reader, writer, answers=True),
                )
            finally:
                upstream_writer.close()
        except (ConnectionError, asyncio.CancelledError, OSError):
            _abort(writer)
        finally:
            if task is not None:
                self._tasks.discard(task)
            writer.close()

    async def _pipe(self, source: asyncio.StreamReader, target: asyncio.StreamWriter, *, answers: bool) -> None:
        while chunk := await source.read(_CHUNK):
            if answers and self.mode == "delay":
                await asyncio.sleep(self.delay_seconds)
            if self.mode in {"blackhole", "reset", "refuse"}:
                return
            target.write(chunk)
            await target.drain()
        if target.can_write_eof():
            target.write_eof()


def _abort(writer: asyncio.StreamWriter) -> None:
    """Close with SO_LINGER 0, so the peer sees a reset rather than an orderly end."""
    connection = writer.get_extra_info("socket")
    if isinstance(connection, socket.socket):
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    writer.transport.abort()
