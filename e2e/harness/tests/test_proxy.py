"""The fault proxy really cuts the client off, the way each mode claims, and really brings it back."""

from __future__ import annotations

import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler

import httpx
import pytest

from e2e.harness.proxy import FaultProxy
from e2e.harness.tests.servers import http_server


class Hello(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # the name http.server dispatches to
        body = f"hello {self.path}".encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # keep test output quiet
        return


@pytest.fixture
def proxy() -> Iterator[FaultProxy]:
    with http_server(Hello) as port, FaultProxy(port) as running:
        yield running


def get(proxy: FaultProxy, path: str = "/v1/meta", *, timeout: float = 2.0) -> httpx.Response:
    with httpx.Client(timeout=timeout) as client:
        return client.get(proxy.url + path)


def test_forwards_requests_and_answers(proxy: FaultProxy) -> None:
    answer = get(proxy, "/v1/meta")
    assert (answer.status_code, answer.text, proxy.connections) == (200, "hello /v1/meta", 1)


def test_a_black_hole_lets_the_client_time_out(proxy: FaultProxy) -> None:
    proxy.blackhole()
    started = time.monotonic()
    with pytest.raises(httpx.ReadTimeout):
        get(proxy, timeout=0.5)
    assert time.monotonic() - started < 2.0


def test_a_reset_fails_the_call_at_once(proxy: FaultProxy) -> None:
    proxy.reset()
    started = time.monotonic()
    with pytest.raises((httpx.RemoteProtocolError, httpx.ReadError, httpx.ConnectError)):
        get(proxy)
    assert time.monotonic() - started < 1.0


def test_refusing_means_nothing_listens(proxy: FaultProxy) -> None:
    proxy.refuse()
    with pytest.raises(httpx.ConnectError):
        get(proxy)


def test_forwarding_resumes_after_an_outage(proxy: FaultProxy) -> None:
    proxy.refuse()
    with pytest.raises(httpx.ConnectError):
        get(proxy)
    proxy.forward()
    assert get(proxy, "/back").text == "hello /back"


def test_a_delay_holds_each_answer(proxy: FaultProxy) -> None:
    proxy.delay(0.6)
    started = time.monotonic()
    answer = get(proxy)
    assert (answer.status_code, time.monotonic() - started >= 0.6) == (200, True)
