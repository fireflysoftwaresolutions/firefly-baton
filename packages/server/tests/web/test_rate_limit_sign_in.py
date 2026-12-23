"""Sign-in starts are limited per client address (C-BE-20): each anonymous ``GET /auth/broker/authorize`` or
``GET /auth/login`` may write a 10-minute login attempt, and the deployment holds at most 1,000 of them, so one
address spends its own bucket of 20 and never the whole deployment's sign-ins. The address is the one
``baton.trusted-proxies`` gives, also when the server that ``baton-server serve`` starts sits in front. Each start the
limit refuses counts in ``baton_sign_in_starts_rate_limited_total`` under its route."""

from __future__ import annotations

import asyncio
import dataclasses
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pyfly.server
import pytest
from fastapi import FastAPI
from pyfly.config.properties.server import ServerProperties
from pyfly.core import Config
from pyfly.data.transaction.registry import TransactionManagerRegistry, bind_registry
from pyfly.observability.metrics import MetricsRegistry
from pyfly.server import ApplicationServerPort, select_server
from pyfly.testing.slice_context import slice_context
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from baton_server import main
from baton_server.app import web_application
from baton_server.configuration import BatonProperties
from baton_server.shared.kernel.idempotency import IdempotencyGate
from baton_server.shared.kernel.principal import CallerAuthenticator
from baton_server.shared.observability.metrics import SIGN_IN_ROUTES, SIGN_IN_STARTS_RATE_LIMITED, BatonMetrics
from baton_server.shared.web.security import SIGN_IN_STARTS, RateLimitFilter
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager
from packages.server.tests.web import test_broker
from packages.server.tests.web.support import CONFIG, PLATFORM, MemoryIdempotency, TokenCallers, web_client
from packages.server.tests.web.test_broker import Broker, _authorize, _query

broker = test_broker.broker
"""The broker's web slice of ``test_broker``, where an anonymous authorization request holds a login attempt."""


def _limiter(proxies: str = "") -> RateLimitFilter:
    properties = Config(
        {"baton": {"profile": "test", "public-url": "http://127.0.0.1:8080", "trusted-proxies": proxies}}
    ).bind(BatonProperties)
    return RateLimitFilter(properties)


def _request(method: str, path: str, *, peer: str = "198.51.100.4", forwarded: str = "") -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": headers,
        "query_string": b"",
        "client": (peer, 50000),
        "state": {},
    }
    return Request(scope)


def test_both_sign_in_starts_share_one_bucket_per_client_address() -> None:
    limiter = _limiter("198.51.100.4")
    broker_start = limiter.keys(_request("GET", "/auth/broker/authorize", forwarded="203.0.113.9"))
    console_start = limiter.keys(_request("GET", "/auth/login", forwarded="203.0.113.9"))
    elsewhere = limiter.keys(_request("GET", "/auth/login", forwarded="203.0.113.10"))

    assert broker_start == [("sign-in:203.0.113.9", SIGN_IN_STARTS)]
    assert console_start == broker_start
    assert elsewhere == [("sign-in:203.0.113.10", SIGN_IN_STARTS)]
    assert (SIGN_IN_STARTS.tokens, SIGN_IN_STARTS.seconds) == (20, 600)


def test_the_callback_and_the_token_endpoint_take_no_sign_in_bucket() -> None:
    limiter = _limiter()
    assert limiter.keys(_request("GET", "/auth/callback")) == []
    assert limiter.keys(_request("POST", "/auth/broker/token")) == []


def test_an_address_past_twenty_sign_in_starts_gets_429_and_writes_no_more_attempts(broker: Broker) -> None:
    statuses = [_authorize(broker, _query()).status_code for _ in range(20)]
    limited = _authorize(broker, _query())
    console = broker.client.get("/auth/login", follow_redirects=False)

    assert statuses == [302] * 20
    assert len(broker.attempts.rows) == 20
    assert limited.status_code == 429
    assert limited.json()["slug"] == "rate-limited"
    assert 1 <= int(limited.headers["retry-after"]) <= 30
    assert "location" not in limited.headers
    # The console's sign-in start spends the same bucket.
    assert console.status_code == 429


def _refused(route: str) -> float:
    return BatonMetrics.sample(SIGN_IN_STARTS_RATE_LIMITED.name, route=route) or 0.0


async def test_each_sign_in_start_refused_for_its_rate_limit_counts_once_under_its_route() -> None:
    async with web_client(callers={}, overrides={BatonMetrics: BatonMetrics(MetricsRegistry())}) as client:
        before = {route: _refused(route) for route in SIGN_IN_ROUTES}
        allowed = [client.get("/auth/login", follow_redirects=False).status_code for _ in range(20)]
        after_allowed = {route: _refused(route) for route in SIGN_IN_ROUTES}
        console = client.get("/auth/login", follow_redirects=False)
        connector = client.get("/auth/broker/authorize", follow_redirects=False)
        # Another bucket of the same address refusing its eleventh device code is not a sign-in start.
        device_codes = [client.post("/v1/auth/device/code", json={}).status_code for _ in range(11)]

    assert 429 not in allowed
    assert after_allowed == before
    assert (console.status_code, connector.status_code, device_codes[-1]) == (429, 429, 429)
    assert _refused("/auth/login") == before["/auth/login"] + 1
    assert _refused("/auth/broker/authorize") == before["/auth/broker/authorize"] + 1


@pytest.fixture
def served_by_baton(monkeypatch: pytest.MonkeyPatch) -> tuple[ApplicationServerPort, ServerProperties]:
    """The application server ``baton-server serve`` runs, with the properties it gives it: the server it hands
    pyfly's ``launch``, else the one ``launch`` selects from ``pyfly.server.type``, as ``launch`` does."""
    handed: list[tuple[ServerProperties, ApplicationServerPort | None]] = []

    def launch(
        app: object,
        properties: ServerProperties,
        *,
        server: ApplicationServerPort | None = None,
        event_loop: object | None = None,
    ) -> None:
        handed.append((properties, server))

    monkeypatch.setattr(pyfly.server, "launch", launch)
    monkeypatch.setenv("PYFLY_PROFILES_ACTIVE", "test")
    assert main.serve() == 0
    [(properties, server)] = handed
    return (server if server is not None else select_server(properties.type)), properties


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@asynccontextmanager
async def _no_lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield


async def _listening(port: int, serving: asyncio.Task[None]) -> None:
    """Until the server accepts connections on ``port``; raises what stopped it if it stops first."""
    async with asyncio.timeout(10):
        while True:
            if serving.done():
                serving.result()
                raise RuntimeError("the server stopped before it listened")
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", port)
            except OSError:
                await asyncio.sleep(0.005)
                continue
            writer.close()
            await writer.wait_closed()
            return


@asynccontextmanager
async def _serving(
    served: tuple[ApplicationServerPort, ServerProperties], app: object
) -> AsyncIterator[httpx.AsyncClient]:
    """``app`` served on a loopback port by ``served``, until the block ends; answers a client that connects from
    127.0.0.1."""
    server, server_properties = served
    port = _free_port()
    serving = asyncio.create_task(
        server.serve_async(app, dataclasses.replace(server_properties, host="127.0.0.1", port=port))
    )
    try:
        await _listening(port, serving)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
            yield client
    finally:
        server.shutdown()
        await serving


@asynccontextmanager
async def _served_platform(
    served: tuple[ApplicationServerPort, ServerProperties], *, trusted_proxies: str
) -> AsyncIterator[httpx.AsyncClient]:
    """The platform's web slice, its rate limits included, with ``baton.trusted-proxies`` set to
    ``trusted_proxies``, served on a loopback port by ``served``."""
    properties = Config(
        {"baton": {"profile": "test", "public-url": "http://127.0.0.1:8080", "trusted-proxies": trusted_proxies}}
    ).bind(BatonProperties)
    bound = {
        CallerAuthenticator: TokenCallers({}),
        IdempotencyGate: MemoryIdempotency(),
        BatonProperties: properties,
    }
    async with await slice_context(*PLATFORM, config=CONFIG, overrides=bound) as context:
        registry = context.get_bean(TransactionManagerRegistry)
        registry.register(MemoryTransactionManager(), default=True)
        with bind_registry(registry):
            async with _serving(served, web_application(context, _no_lifespan)) as client:
                yield client


async def _sign_in_starts(client: httpx.AsyncClient, *forwarded: str) -> list[int]:
    """One ``GET /auth/login`` for each ``X-Forwarded-For`` value, in order; answers their statuses."""
    return [(await client.get("/auth/login", headers={"X-Forwarded-For": value})).status_code for value in forwarded]


@pytest.mark.parametrize("forwarded_allow_ips", [None, "*"], ids=["uvicorn-default", "uvicorn-trusts-all"])
async def test_a_loopback_peer_cannot_name_its_own_address_when_no_proxy_is_trusted(
    served_by_baton: tuple[ApplicationServerPort, ServerProperties],
    monkeypatch: pytest.MonkeyPatch,
    forwarded_allow_ips: str | None,
) -> None:
    # Uvicorn's own proxy trust setting, which an image or a shell could set; baton.trusted-proxies alone counts.
    if forwarded_allow_ips is None:
        monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    else:
        monkeypatch.setenv("FORWARDED_ALLOW_IPS", forwarded_allow_ips)
    async with _served_platform(served_by_baton, trusted_proxies="") as client:
        statuses = await _sign_in_starts(client, *(f"203.0.113.{n}" for n in range(1, 22)))

    # A new X-Forwarded-For on every request still spends the one bucket of 127.0.0.1.
    assert [status == 429 for status in statuses] == [False] * 20 + [True]


async def test_a_listed_trusted_proxy_still_names_the_caller_it_forwards(
    served_by_baton: tuple[ApplicationServerPort, ServerProperties],
) -> None:
    async with _served_platform(served_by_baton, trusted_proxies="127.0.0.1") as client:
        caller = await _sign_in_starts(client, *(["203.0.113.9"] * 21))
        another = await _sign_in_starts(client, "203.0.113.10")

    # Each caller the proxy names has a bucket of its own; the proxy's address has none.
    assert [status == 429 for status in caller] == [False] * 20 + [True]
    assert another != [429]


async def test_the_server_hands_on_the_direct_peer_and_scheme_whatever_the_forwarded_headers_say(
    served_by_baton: tuple[ApplicationServerPort, ServerProperties], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)

    async def seen(request: Request) -> JSONResponse:
        peer = request.client
        return JSONResponse({"client": peer.host if peer else None, "scheme": request.url.scheme})

    async with _serving(served_by_baton, Starlette(routes=[Route("/", seen)])) as client:
        answer = await client.get("/", headers={"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"})

    # Uvicorn's own rule trusts a loopback peer by default: it would hand on 203.0.113.7 over https.
    assert answer.json() == {"client": "127.0.0.1", "scheme": "http"}
