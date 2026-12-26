"""The hook path's HTTP client: budgets, no redirects, verified TLS, proxies (hooks.md budgets, C-DX-13)."""

from __future__ import annotations

import shutil
import socket
import ssl
import subprocess
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from baton_cli_testing.fake_server import FakeServer, Reply

from baton_cli.hook.transport import Unreachable, call


def test_a_call_sends_the_token_the_key_and_the_body_and_reads_the_answer(server: FakeServer) -> None:
    server.routes[("POST", "/v1/sessions/ses_1/events")] = Reply(200, {"decision": "allow"})

    response = call(
        "POST",
        server.origin,
        "/v1/sessions/ses_1/events",
        token="btn_ses_secret",  # noqa: S106 (a test token)
        body={"v": 1, "text": "Ana María"},
        idempotency_key="ses_1:7",
        environment={},
    )

    assert (response.status, response.json()) == (200, {"decision": "allow"})
    sent = server.requests[0]
    assert sent.headers["authorization"] == "Bearer btn_ses_secret"
    assert sent.headers["idempotency-key"] == "ses_1:7"
    assert sent.headers["content-type"] == "application/json"
    assert sent.body == {"v": 1, "text": "Ana María"}


def test_a_client_error_is_an_answer_not_an_outage(server: FakeServer) -> None:
    server.routes[("GET", "/v1/me")] = Reply(404, {"type": "x/not-found"})

    assert call("GET", server.origin, "/v1/me", token="t", environment={}).status == 404  # noqa: S106


@pytest.mark.parametrize("status", [500, 502, 503, 429])
def test_server_failures_and_rate_limits_count_as_unreachable(server: FakeServer, status: int) -> None:
    server.routes[("GET", "/v1/meta")] = Reply(status, {"type": "x/unavailable"})

    with pytest.raises(Unreachable) as raised:
        call("GET", server.origin, "/v1/meta", token=None, environment={})

    assert raised.value.outage == (status != 429)


def test_a_redirect_is_never_followed_so_the_token_never_leaves_its_origin(server: FakeServer) -> None:
    elsewhere = FakeServer()
    elsewhere.start()
    try:
        server.routes[("GET", "/v1/me")] = Reply(302, None, {"Location": f"{elsewhere.origin}/v1/me"})

        with pytest.raises(Unreachable):
            call("GET", server.origin, "/v1/me", token="btn_dev_secret", environment={})  # noqa: S106

        assert elsewhere.requests == []
    finally:
        elsewhere.stop()


def test_a_server_that_never_answers_fails_within_the_budget(server: FakeServer) -> None:
    server.routes[("POST", "/v1/sessions")] = Reply(200, {}, delay=3.0)
    started = time.monotonic()

    with pytest.raises(Unreachable) as raised:
        call("POST", server.origin, "/v1/sessions", token="t", body={}, budget=0.4, environment={})  # noqa: S106

    assert time.monotonic() - started < 0.9
    assert raised.value.outage
    assert raised.value.slow, "it took the connection: reachable, only slow"


def test_a_server_that_answers_byte_by_byte_past_the_budget_is_slow_not_gone() -> None:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def trickle() -> None:
        connection, _ = listener.accept()
        with connection:
            connection.recv(65536)
            for byte in b"HTTP/1.1 200 OK\r\n":
                connection.sendall(bytes([byte]))
                time.sleep(0.05)

    threading.Thread(target=trickle, daemon=True).start()
    try:
        with pytest.raises(Unreachable) as raised:
            call(
                "GET",
                f"http://127.0.0.1:{listener.getsockname()[1]}",
                "/v1/meta",
                token=None,
                budget=0.4,
                environment={},
            )
        assert (raised.value.outage, raised.value.slow) == (True, True)
    finally:
        listener.close()


def test_a_refused_connection_fails_fast() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    started = time.monotonic()

    with pytest.raises(Unreachable) as raised:
        call("GET", f"http://127.0.0.1:{port}", "/v1/meta", token=None, environment={})

    assert time.monotonic() - started < 0.5
    assert not raised.value.slow, "nothing took the connection: an outage"


def test_a_black_hole_proxy_fails_open_within_the_budget() -> None:
    hole = socket.socket()
    hole.bind(("127.0.0.1", 0))
    hole.listen(1)  # accepts connections, never answers
    try:
        environment = {"HTTPS_PROXY": f"http://127.0.0.1:{hole.getsockname()[1]}"}
        started = time.monotonic()

        with pytest.raises(Unreachable) as raised:
            call("GET", "https://baton.acme.dev", "/v1/meta", token=None, budget=0.4, environment=environment)

        assert time.monotonic() - started < 0.9
        assert not raised.value.slow, "no connection to baton within the budget: an outage"
    finally:
        hole.close()


def test_the_loopback_never_goes_through_a_proxy(server: FakeServer) -> None:
    server.routes[("GET", "/v1/meta")] = Reply(200, {"service": "firefly-baton"})

    response = call("GET", server.origin, "/v1/meta", token=None, environment={"HTTP_PROXY": "http://127.0.0.1:9"})

    assert response.status == 200


@pytest.fixture
def tls_server(tmp_path: Path) -> Iterator[tuple[str, Path]]:
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("openssl is needed to make a test certificate")
    key, certificate = tmp_path / "key.pem", tmp_path / "cert.pem"
    request = [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost"]
    subprocess.run(
        [
            *request,
            "-addext",
            "subjectAltName=DNS:localhost,IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(certificate),
        ],
        check=True,
        capture_output=True,
    )

    class _Meta(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_GET(self) -> None:
            body = b'{"service": "firefly-baton"}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = HTTPServer(("127.0.0.1", 0), _Meta)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    thread = threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    yield f"https://localhost:{httpd.server_address[1]}", certificate
    httpd.shutdown()
    httpd.server_close()


def test_an_untrusted_certificate_is_refused(tls_server: tuple[str, Path]) -> None:
    origin, _ = tls_server

    with pytest.raises(Unreachable):
        call("GET", origin, "/v1/meta", token="btn_dev_secret", environment={})  # noqa: S106


def test_a_custom_ca_comes_from_the_standard_variable(tls_server: tuple[str, Path]) -> None:
    origin, certificate = tls_server

    response = call("GET", origin, "/v1/meta", token=None, environment={"SSL_CERT_FILE": str(certificate)})

    assert response.json() == {"service": "firefly-baton"}
