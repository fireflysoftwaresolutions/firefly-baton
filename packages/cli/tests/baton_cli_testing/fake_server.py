"""A recording HTTP server standing in for the baton server in the CLI suites.

The real server comes from the Backend engineer and runs in the QA engineer's end-to-end harness; these tests
check what the CLI sends and how it reacts to each answer, on a loopback socket.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass
class Recorded:
    method: str
    path: str
    headers: dict[str, str]
    body: Any


@dataclass
class Reply:
    status: int = 200
    body: Any = None
    headers: dict[str, str] = field(default_factory=dict[str, str])
    delay: float = 0.0
    text: bool = False


Handler = Callable[[Recorded], Reply]


class FakeServer:
    """Answers each ``(method, path)`` with a programmed reply and records every request."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], Handler | Reply] = {}
        self.requests: list[Recorded] = []
        self.arrivals: list[float] = []
        self.down = False
        """While True, every connection is closed without an answer, as a server that went away (an outage); the
        origin stays the same, so the clients find it again once it is False."""
        self._lock = threading.Lock()
        server = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                del format, args

            def _serve(self) -> None:
                if server.down:
                    self.close_connection = True
                    return
                arrived = time.monotonic()
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                kind = self.headers.get("Content-Type", "")
                body = (json.loads(raw) if "json" in kind else raw.decode()) if raw else None
                recorded = Recorded(self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body)
                with server._lock:
                    server.requests.append(recorded)
                    server.arrivals.append(arrived)
                reply = server.route(recorded) or Reply(404, {"type": "not-found"})
                if reply.delay:
                    time.sleep(reply.delay)
                if reply.body is None:
                    payload = b""
                else:
                    payload = str(reply.body).encode() if reply.text else json.dumps(reply.body).encode()
                try:
                    self.send_response(reply.status)
                    for name, value in reply.headers.items():
                        self.send_header(name, value)
                    if payload and "Content-Type" not in reply.headers:
                        self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _serve  # noqa: N815

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._server.daemon_threads = True
        self.origin = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.01,), daemon=True)

    def route(self, recorded: Recorded) -> Reply | None:
        """The reply to one request: the programmed route of its method and path, if any."""
        route = self.routes.get((recorded.method, recorded.path.split("?", 1)[0]))
        return route(recorded) if callable(route) else route

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def paths(self) -> list[str]:
        return [f"{request.method} {request.path}" for request in self.requests]
