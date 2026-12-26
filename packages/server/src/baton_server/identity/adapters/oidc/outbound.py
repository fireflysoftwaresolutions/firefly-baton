"""One outbound wrapper per dependency of sign-in (ADR 0037 decision 6, R52.4; ADR 0049 decision 7).

Every call to an identity provider, Keycloak's admin API or the MCP authorization server goes through the
``Outbound`` of its dependency:

- a pyfly ``Bulkhead`` of 10 concurrent calls: an 11th fails at once with ``BulkheadException`` (503);
- a pyfly ``CircuitBreaker`` that opens after 5 consecutive failures for 30 seconds: while open every call fails at
  once with ``CircuitBreakerException`` (503), and then one trial call decides;
- at most 3 retries with exponential backoff and full jitter, for idempotent calls only (discovery, key sets, the
  admin API's reads), never for a token POST, whose code works once;
- the ``baton_breaker_open`` gauge (``BatonMetrics.breaker_open``), set on each change of the breaker's state.

Each call keeps the fetchers' own bounds (``httpx.Timeout(5.0, connect=2.0)``, 64 KiB). A failure the breaker
counts is one of the dependency (unreachable, a timeout, 5xx, 429), never a refusal it answered on purpose (400,
401, 404).

The deployment's dependencies have one wrapper each; each organization provider gets its own breaker and bulkhead
(``for_provider``), so one organization's failing provider never opens another's, and has no operator gauge.
"""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Protocol

from pyfly.container import component
from pyfly.kernel.exceptions import BulkheadException, CircuitBreakerException
from pyfly.resilience import Bulkhead, CircuitBreaker, CircuitState

from baton_server.identity.adapters.oidc.fetcher import TOTAL_SECONDS, Fetched, FetchRefused
from baton_server.shared.kernel.errors import Unavailable
from baton_server.shared.observability.metrics import BatonMetrics

FAILURE_THRESHOLD = 5
RECOVERY_SECONDS = 30.0
MAX_CONCURRENT = 10
MAX_RETRIES = 3
BACKOFF_SECONDS = 0.2
BACKOFF_CAP_SECONDS = 2.0
RETRY_BUDGET_SECONDS = 10.0
"""The most one call may take with its retries: a retry starts only when its pause and a whole attempt's deadline
(the fetcher's ``TOTAL_SECONDS``) still fit, so the bulkhead slot is held at most about this long."""
MAX_PROVIDERS = 1000


class Dependency(StrEnum):
    IDENTITY_PROVIDER = "identity-provider"
    KEYCLOAK_ADMIN = "keycloak-admin"
    MCP_AUTHORIZATION_SERVER = "mcp-authorization-server"


class BreakerGauge(Protocol):
    """The operator's ``baton_breaker_open`` gauge (shared observability): 1 while ``dependency``'s breaker is open."""

    def breaker_open(self, dependency: str, open: bool) -> None: ...


class DependencyFailed(Exception):  # noqa: N818 - a failed answer, raised so the breaker and the retry see it
    """An answer of the dependency that counts as its failure (5xx, 429, 408): carried out of the wrapper as the
    response, so the caller still decides what to tell its own caller."""

    def __init__(self, fetched: Fetched) -> None:
        super().__init__(f"the dependency answered {fetched.status}")
        self.fetched = fetched


def _counts(error: BaseException) -> bool:
    if isinstance(error, FetchRefused):
        return error.transient
    return isinstance(error, DependencyFailed | Unavailable | TimeoutError)


class Outbound:
    def __init__(
        self,
        dependency: str,
        *,
        gauge: BreakerGauge | None = None,
        failure_threshold: int = FAILURE_THRESHOLD,
        recovery_seconds: float = RECOVERY_SECONDS,
        max_concurrent: int = MAX_CONCURRENT,
        max_retries: int = MAX_RETRIES,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter: Callable[[], float] = random.random,
        budget_seconds: float = RETRY_BUDGET_SECONDS,
        attempt_seconds: float = TOTAL_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.dependency = dependency
        self.breaker = CircuitBreaker(failure_threshold=failure_threshold, recovery_timeout=recovery_seconds)
        self.bulkhead = Bulkhead(max_concurrent=max_concurrent)
        self._gauge = gauge
        self._max_retries = max_retries
        self._sleep = sleep
        self._jitter = jitter
        self._budget = budget_seconds
        self._attempt = attempt_seconds
        self._monotonic = monotonic
        self._reported_open = False
        if gauge is not None:
            gauge.breaker_open(dependency, False)

    def _report(self) -> None:
        is_open = self.breaker.state is CircuitState.OPEN
        if self._gauge is not None and is_open != self._reported_open:
            self._gauge.breaker_open(self.dependency, is_open)
        self._reported_open = is_open

    async def _once[T](self, operation: Callable[[], Awaitable[T]]) -> T:
        try:
            self.breaker.before_call()
        finally:
            self._report()
        try:
            result = await operation()
        except BaseException as error:
            if _counts(error):
                self.breaker.on_failure()
            elif not isinstance(error, asyncio.CancelledError):
                self.breaker.on_success()
            self._report()
            raise
        self.breaker.on_success()
        self._report()
        return result

    async def call[T](self, operation: Callable[[], Awaitable[T]], *, idempotent: bool) -> T:
        """Run ``operation`` under the bulkhead and the breaker; retry an idempotent one up to 3 times on a failure
        of the dependency. ``operation`` raises ``DependencyFailed`` for a 5xx or 429 answer it wants retried.

        An open breaker or a full bulkhead answers ``Unavailable`` (503 with ``Retry-After``) without calling."""
        try:
            return await self._guarded(operation, idempotent=idempotent)
        except CircuitBreakerException:
            raise Unavailable("The identity service is not taking calls for now.", retry_after_seconds=30) from None
        except BulkheadException:
            raise Unavailable("The identity service is busy; try again shortly.", retry_after_seconds=1) from None

    async def _guarded[T](self, operation: Callable[[], Awaitable[T]], *, idempotent: bool) -> T:
        await self.bulkhead.acquire()
        try:
            attempt = 0
            started = self._monotonic()
            while True:
                try:
                    return await self._once(operation)
                except BaseException as error:
                    if not idempotent or attempt >= self._max_retries or not _counts(error):
                        raise
                    if self.breaker.state is CircuitState.OPEN:
                        raise
                    attempt += 1
                    ceiling = min(BACKOFF_CAP_SECONDS, BACKOFF_SECONDS * 2 ** (attempt - 1))
                    pause = ceiling * self._jitter()
                    if self._monotonic() - started + pause + self._attempt > self._budget:
                        raise  # another attempt would not fit in the budget: the last failure stands
                await self._sleep(pause)
        finally:
            self.bulkhead.release()

    async def fetch(self, operation: Callable[[], Awaitable[Fetched]], *, idempotent: bool) -> Fetched:
        """``call`` for a request: a retryable answer (5xx, 429, 408) counts as a failure, and the last one is
        returned when the retries run out, so the caller reads its status."""

        async def checked() -> Fetched:
            fetched = await operation()
            if fetched.retryable:
                raise DependencyFailed(fetched)
            return fetched

        try:
            return await self.call(checked, idempotent=idempotent)
        except DependencyFailed as failed:
            return failed.fetched


@component
class OutboundCalls:
    """The wrappers of sign-in's dependencies, reporting ``baton_breaker_open`` through the operator's metrics."""

    def __init__(self, metrics: BatonMetrics) -> None:
        gauge: BreakerGauge = metrics
        self.identity_provider = Outbound(Dependency.IDENTITY_PROVIDER, gauge=gauge)
        self.keycloak_admin = Outbound(Dependency.KEYCLOAK_ADMIN, gauge=gauge)
        self.mcp_authorization_server = Outbound(Dependency.MCP_AUTHORIZATION_SERVER, gauge=gauge)
        self._providers: OrderedDict[uuid.UUID, Outbound] = OrderedDict()

    def for_provider(self, provider_id: uuid.UUID) -> Outbound:
        """The breaker and bulkhead of one organization provider (no gauge: its health is the organization's)."""
        found = self._providers.get(provider_id)
        if found is None:
            found = Outbound(f"provider:{provider_id}")
            self._providers[provider_id] = found
            while len(self._providers) > MAX_PROVIDERS:
                self._providers.popitem(last=False)
        self._providers.move_to_end(provider_id)
        return found
