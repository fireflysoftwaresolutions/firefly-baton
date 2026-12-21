"""The live stream reader parses server-sent events as browsers do and waits for an event that comes later."""

from __future__ import annotations

import json
import secrets
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler

import pytest

from e2e.harness.sse import EventStream, ServerEvent, parse_events
from e2e.harness.tests.servers import http_server

RELEASE_SECOND_EVENT = threading.Event()


def test_joins_data_lines_and_keeps_the_last_id_and_the_event_name() -> None:
    lines = ["id: 7", "event: io.firefly.baton.claim.granted", "data: {", 'data: "a": 1}', "", ": keep-alive", ""]
    parsed = list(parse_events(lines))
    event = parsed[0]
    assert isinstance(event, ServerEvent)
    assert (event.id, event.type, event.json(), parsed[1]) == ("7", "claim.granted", {"a": 1}, None)


def test_an_id_persists_until_the_next_one_and_a_bare_field_is_ignored() -> None:
    parsed = [item for item in parse_events(["id: 3", "data: a", "", "retry", "data: b", ""]) if item is not None]
    assert [(event.id, event.data) for event in parsed] == [("3", "a"), ("3", "b")]


class Stream(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # the name http.server dispatches to
        after = int(self.headers.get("Last-Event-ID") or 0)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b": keep-alive\n\n")
        for number in range(after + 1, after + 3):
            if number == after + 2:
                RELEASE_SECOND_EVENT.wait(10)
            data = json.dumps({"n": number, "auth": self.headers.get("Authorization")})
            self.wfile.write(f"id: {number}\nevent: io.firefly.baton.claim.granted\ndata: {data}\n\n".encode())
            self.wfile.flush()

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture
def port() -> Iterator[int]:
    RELEASE_SECOND_EVENT.clear()
    with http_server(Stream) as listening:
        yield listening


def test_waits_for_an_event_that_arrives_after_the_wait_began(port: int) -> None:
    token = f"btn_ses_{secrets.token_hex(8)}"
    with EventStream(f"http://127.0.0.1:{port}", token=token) as stream:
        first = stream.wait_for(lambda event: event.json()["n"] == 1, timeout=5, what="the first event")
        RELEASE_SECOND_EVENT.set()
        second = stream.wait_for(lambda event: event.json()["n"] == 2, timeout=5, what="the second event")
    assert (first.json()["auth"], second.id, stream.comments) == (f"Bearer {token}", "2", 1)


def test_a_reconnect_sends_the_last_event_id(port: int) -> None:
    RELEASE_SECOND_EVENT.set()
    with EventStream(f"http://127.0.0.1:{port}", last_event_id="41") as stream:
        event = stream.wait_for(lambda item: True, timeout=5, what="an event after 41")
    assert event.json()["n"] == 42


def test_waiting_for_an_event_that_never_comes_fails_with_what_was_seen(port: int) -> None:
    RELEASE_SECOND_EVENT.set()
    with EventStream(f"http://127.0.0.1:{port}") as stream, pytest.raises(AssertionError, match=r"claim\.granted"):
        stream.wait_for(lambda event: event.type == "claim.expired", timeout=1, what="an expiry")
