"""The hook path's HTTP client, on ``http.client`` so that a hook reaches the network fast (hooks.md budgets).

Rules:

- **Budgets.** Connect within ``connect`` seconds (500 ms) and finish within ``budget`` seconds in all; a hard
  deadline on a worker thread ends a server that answers byte by byte.
- **Never a redirect.** A 3xx answer is a failure, so a token never reaches another origin (TM-02).
- **Outages.** Network errors, timeouts and 5xx answers raise :class:`Unreachable` with ``outage=True`` (the
  CLI then skips the network for 30 seconds); 429 raises it with ``outage=False``. Other answers are returned.
  A server that took the connection and did not answer within the budget raises it with ``slow=True`` too: it is
  reachable, only slow for this request, so a caller with budget left may send its next request.
- **TLS** is always verified (C-DX-13): ``SSL_CERT_FILE`` and ``SSL_CERT_DIR`` name a custom CA, otherwise the
  certifi bundle, as httpx does. There is no switch to turn verification off.
- **Proxies** from ``HTTPS_PROXY``, ``HTTP_PROXY`` and ``NO_PROXY`` (lower case first); the loopback never uses one.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

if TYPE_CHECKING:
    import ssl

USER_AGENT = "baton-cli"
_contexts: dict[tuple[str, str], ssl.SSLContext] = {}


class Unreachable(Exception):  # noqa: N818 (named for the state it reports)
    """baton could not be reached within the budget; ``outage`` says whether to skip the network for a while."""

    def __init__(self, reason: str, *, outage: bool = True, slow: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.outage = outage
        self.slow = slow


@dataclass(frozen=True, slots=True)
class Response:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict[str, str])

    def json(self) -> object:
        """The decoded JSON body; None when the body is empty or not JSON."""
        if not self.body:
            return None
        try:
            return json.loads(self.body)
        except ValueError:
            return None


def call(
    method: str,
    origin: str,
    path: str,
    *,
    token: str | None,
    environment: Mapping[str, str],
    body: Mapping[str, object] | None = None,
    form: Mapping[str, str] | None = None,
    idempotency_key: str | None = None,
    budget: float = 1.5,
    connect: float = 0.5,
) -> Response:
    """Send one request to ``origin`` + ``path`` and return the answer, or raise :class:`Unreachable`."""
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    payload: bytes | None = None
    if body is not None:
        payload = json.dumps(body, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        headers["Content-Type"] = "application/json"
    elif form is not None:
        from urllib.parse import urlencode

        payload = urlencode(form).encode("ascii")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key

    outcome: list[Response | BaseException] = []
    reached = threading.Event()

    def work() -> None:
        try:
            outcome.append(_send(method, origin, path, headers, payload, budget, connect, environment, reached))
        except BaseException as error:  # handed to the caller's thread below
            outcome.append(error)

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(budget)
    if not outcome:
        raise Unreachable("no answer within the budget", slow=reached.is_set())
    result = outcome[0]
    if isinstance(result, Unreachable):
        raise result
    if isinstance(result, BaseException):
        raise Unreachable(type(result).__name__) from result
    if 300 <= result.status < 400:
        raise Unreachable("the server answered with a redirect, which baton never follows")
    if result.status == 429:
        raise Unreachable("rate limited", outage=False)
    if result.status >= 500:
        raise Unreachable(f"the server answered {result.status}")
    return result


def _send(
    method: str,
    origin: str,
    path: str,
    headers: dict[str, str],
    payload: bytes | None,
    budget: float,
    connect: float,
    environment: Mapping[str, str],
    reached: threading.Event | None = None,
) -> Response:
    import http.client  # here, not at the top: a hook that skips the network during an outage never loads it

    target = urlsplit(origin)
    secure = target.scheme == "https"
    host = target.hostname or ""
    port = target.port or (443 if secure else 80)
    proxy = _proxy(target.scheme, host, environment)
    request_path = path
    connection: http.client.HTTPConnection
    if proxy is None:
        connection = (
            # _tls is ssl.create_default_context, so the certificate and the host name are verified.
            # nosemgrep: python.lang.security.audit.httpsconnection-detected.httpsconnection-detected
            http.client.HTTPSConnection(host, port, timeout=connect, context=_tls(environment))
            if secure
            else http.client.HTTPConnection(host, port, timeout=connect)
        )
    else:
        proxy_host, proxy_port, proxy_headers = proxy
        if secure:
            # _tls is ssl.create_default_context, so the certificate and the host name are verified.
            # nosemgrep: python.lang.security.audit.httpsconnection-detected.httpsconnection-detected
            connection = http.client.HTTPSConnection(proxy_host, proxy_port, timeout=connect, context=_tls(environment))
            connection.set_tunnel(host, port, headers=proxy_headers)
        else:
            connection = http.client.HTTPConnection(proxy_host, proxy_port, timeout=connect)
            request_path = f"http://{host}:{port}{path}"
            headers = {**headers, **proxy_headers}
    try:
        try:
            connection.connect()
        except (OSError, http.client.HTTPException) as error:
            raise Unreachable(f"cannot connect: {type(error).__name__}") from error
        if reached is not None:
            reached.set()
        if connection.sock is not None:
            connection.sock.settimeout(budget)
        try:
            connection.request(method, request_path, body=payload, headers=headers)
            answer = connection.getresponse()
            body = answer.read()
        except (OSError, http.client.HTTPException) as error:
            # the worker's deadline usually ends the call first; when the socket's ends it, it is as slow
            raise Unreachable(f"no answer: {type(error).__name__}", slow=isinstance(error, TimeoutError)) from error
        return Response(answer.status, body, {name.lower(): value for name, value in answer.getheaders()})
    finally:
        connection.close()


def _tls(environment: Mapping[str, str]) -> ssl.SSLContext:
    cafile = environment.get("SSL_CERT_FILE", "")
    capath = environment.get("SSL_CERT_DIR", "")
    key = (cafile, capath)
    context = _contexts.get(key)
    if context is None:
        import ssl

        if cafile or capath:
            context = ssl.create_default_context(cafile=cafile or None, capath=capath or None)
        else:
            import certifi

            context = ssl.create_default_context(cafile=certifi.where())
        _contexts[key] = context
    return context


def _proxy(scheme: str, host: str, environment: Mapping[str, str]) -> tuple[str, int, dict[str, str]] | None:
    """The proxy for ``host``: ``(host, port, headers)``, or None for a direct connection."""
    if host in ("localhost", "127.0.0.1", "::1") or _bypassed(host, environment):
        return None
    name = f"{scheme}_proxy"
    value = environment.get(name) or environment.get(name.upper()) or ""
    if not value:
        return None
    proxy = urlsplit(value if "://" in value else f"http://{value}")
    if not proxy.hostname:
        return None
    headers: dict[str, str] = {}
    if proxy.username:
        import base64

        credentials = f"{unquote(proxy.username)}:{unquote(proxy.password or '')}".encode()
        headers["Proxy-Authorization"] = "Basic " + base64.b64encode(credentials).decode("ascii")
    return proxy.hostname, proxy.port or 80, headers


def _bypassed(host: str, environment: Mapping[str, str]) -> bool:
    listed = environment.get("no_proxy") or environment.get("NO_PROXY") or ""
    for entry in (item.strip().lower() for item in listed.split(",")):
        if not entry:
            continue
        if entry == "*":
            return True
        name = entry.lstrip(".").split(":", 1)[0]
        if host == name or host.endswith("." + name):
            return True
    return False
