"""One outbound wrapper per dependency (ADR 0037 decision 6, R52.4): the bulkhead, the breaker and its gauge, retries
of idempotent calls only, and the call sites of the deployment provider and Keycloak going through them."""

from __future__ import annotations

import asyncio
import importlib
import uuid
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr
from pyfly.observability.metrics import MetricsRegistry

from baton_server.configuration import BatonProperties, OidcProperties
from baton_server.identity.adapters.oidc.fetcher import Fetched, FetchFailure, FetchRefused
from baton_server.identity.adapters.oidc.outbound import Dependency, Outbound, OutboundCalls
from baton_server.identity.adapters.oidc.provider import OidcClient
from baton_server.shared.kernel.errors import Unavailable
from baton_server.shared.observability.metrics import BatonMetrics

# The module, not the decorator of the same name that pyfly.resilience exports.
BREAKER_MODULE = importlib.import_module("pyfly.resilience.circuit_breaker")


class Gauge:
    def __init__(self) -> None:
        self.values: list[tuple[str, bool]] = []

    def breaker_open(self, dependency: str, open: bool) -> None:
        self.values.append((dependency, open))


async def no_wait(seconds: float) -> None:
    return None


def wrapper(gauge: Gauge | None = None, **options: object) -> Outbound:
    return Outbound("identity-provider", gauge=gauge, sleep=no_wait, jitter=lambda: 0.5, **options)  # type: ignore[arg-type]


def answers(*statuses: int) -> tuple[list[int], object]:
    calls: list[int] = []
    remaining = list(statuses)

    async def operation() -> Fetched:
        calls.append(1)
        return Fetched(remaining.pop(0), b"{}", "application/json")

    return calls, operation


async def test_an_idempotent_call_is_retried_at_most_three_times() -> None:
    calls, operation = answers(503, 503, 503, 503, 200)
    fetched = await wrapper().fetch(operation, idempotent=True)  # type: ignore[arg-type]
    assert (len(calls), fetched.status) == (4, 503)


async def test_a_retry_stops_at_the_first_answer_that_is_no_failure() -> None:
    calls, operation = answers(502, 200)
    assert (await wrapper().fetch(operation, idempotent=True)).status == 200  # type: ignore[arg-type]
    assert len(calls) == 2


async def test_a_token_post_is_never_retried() -> None:
    calls, operation = answers(503, 200)
    assert (await wrapper().fetch(operation, idempotent=False)).status == 503  # type: ignore[arg-type]
    assert len(calls) == 1


async def test_a_refusal_is_neither_retried_nor_counted() -> None:
    item = wrapper(failure_threshold=1)
    calls, operation = answers(400, 401, 404)
    for _ in range(3):
        await item.fetch(operation, idempotent=True)  # type: ignore[arg-type]
    assert len(calls) == 3
    assert item.breaker.state.value == "closed"

    async def refused() -> Fetched:
        raise FetchRefused(FetchFailure.ADDRESS)

    with pytest.raises(FetchRefused):
        await item.fetch(refused, idempotent=True)
    assert item.breaker.state.value == "closed"


async def test_five_failures_open_the_breaker_which_then_answers_unavailable_without_calling() -> None:
    """AC-239 (in part: console sign-in): An open circuit breaker fails at once."""
    gauge = Gauge()
    item = Outbound("keycloak-admin", gauge=gauge, max_retries=0, sleep=no_wait)
    calls: list[int] = []

    async def unreachable() -> Fetched:
        calls.append(1)
        raise FetchRefused(FetchFailure.TIMEOUT)

    for _ in range(5):
        with pytest.raises(FetchRefused):
            await item.fetch(unreachable, idempotent=True)
    with pytest.raises(Unavailable) as raised:
        await item.fetch(unreachable, idempotent=True)
    assert len(calls) == 5
    assert raised.value.retry_after_seconds == 30
    assert gauge.values == [("keycloak-admin", False), ("keycloak-admin", True)]


async def test_the_breaker_closes_after_a_successful_trial_and_the_gauge_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [1000.0]
    monkeypatch.setattr(BREAKER_MODULE, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    gauge = Gauge()
    item = Outbound("identity-provider", gauge=gauge, failure_threshold=1, recovery_seconds=30.0, max_retries=0)

    async def fails() -> Fetched:
        raise FetchRefused(FetchFailure.UNREACHABLE)

    with pytest.raises(FetchRefused):
        await item.fetch(fails, idempotent=True)
    assert gauge.values[-1] == ("identity-provider", True)
    clock[0] += 30.0
    _calls, works = answers(200)
    assert (await item.fetch(works, idempotent=True)).status == 200  # type: ignore[arg-type]
    assert gauge.values[-2:] == [("identity-provider", True), ("identity-provider", False)]


async def test_the_bulkhead_refuses_an_eleventh_concurrent_call() -> None:
    item = wrapper()
    release = asyncio.Event()

    async def slow() -> Fetched:
        await release.wait()
        return Fetched(200, b"", None)

    running = [asyncio.create_task(item.fetch(slow, idempotent=True)) for _ in range(10)]
    await asyncio.sleep(0)
    with pytest.raises(Unavailable):
        await item.fetch(slow, idempotent=True)
    release.set()
    assert [task.status for task in await asyncio.gather(*running)] == [200] * 10


async def test_each_organization_provider_has_its_own_breaker() -> None:
    calls = OutboundCalls(BatonMetrics(MetricsRegistry()))
    first, second = uuid.uuid4(), uuid.uuid4()
    assert calls.for_provider(first) is calls.for_provider(first)
    assert calls.for_provider(first) is not calls.for_provider(second)
    assert calls.for_provider(first).breaker is not calls.identity_provider.breaker


def test_the_deployment_wrappers_report_to_the_operators_gauge() -> None:
    metrics = BatonMetrics(MetricsRegistry())
    calls = OutboundCalls(metrics)
    wrappers = (calls.identity_provider, calls.keycloak_admin, calls.mcp_authorization_server)
    assert {wrapper.dependency for wrapper in wrappers} == set(Dependency)
    assert BatonMetrics.sample("baton_breaker_open", dependency="keycloak-admin") == 0.0


async def test_the_deployment_providers_discovery_is_retried_through_its_wrapper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[httpx.Request] = []
    statuses = [503, 200]

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(statuses.pop(0), json={"issuer": "https://id.example.org/realms/baton"})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **options: real(transport=httpx.MockTransport(handle), **options))
    properties = BatonProperties(
        profile="test",
        public_url="https://baton.example.org",
        oidc=OidcProperties(
            issuer="https://id.example.org/realms/baton", client_id="baton-console", client_secret=SecretStr("s" * 16)
        ),
    )
    client = OidcClient(properties)
    client._outbound = Outbound(Dependency.IDENTITY_PROVIDER, sleep=no_wait)
    document = await client._get_json("https://id.example.org/realms/baton/.well-known/openid-configuration")
    assert document["issuer"] == "https://id.example.org/realms/baton"
    assert len(seen) == 2
    assert seen[0].headers["accept-encoding"] == "identity"


async def test_no_retry_starts_once_the_call_has_spent_its_budget() -> None:
    """Each attempt takes 4 s of the fake clock: with a 10 s budget and a 5 s attempt deadline, a third attempt would
    not fit, so one call holds its bulkhead slot at most 10 s instead of four attempts' 20 s and more."""
    elapsed = [0.0]
    calls: list[int] = []

    async def slow_failure() -> Fetched:
        calls.append(1)
        elapsed[0] += 4.0
        raise FetchRefused(FetchFailure.TIMEOUT)

    item = Outbound(
        "identity-provider", sleep=no_wait, jitter=lambda: 0.5, budget_seconds=10.0, monotonic=lambda: elapsed[0]
    )
    with pytest.raises(FetchRefused):
        await item.call(slow_failure, idempotent=True)
    assert len(calls) == 2
