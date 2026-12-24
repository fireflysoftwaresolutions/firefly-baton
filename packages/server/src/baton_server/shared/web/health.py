"""Readiness beyond the database (R52.1, R52.2): pyfly's relational module reports PostgreSQL in the readiness group;
this indicator turns readiness ``OUT_OF_SERVICE`` from the first stop signal (``GracefulShutdown`` calls
:meth:`ShutdownReadiness.begin`), or at the latest when the application context starts closing, so a load balancer
stops sending this replica new requests while it drains.

pyfly's event bus check (the ``eda_health`` bean, which pings the outbox's PostgreSQL) declares no probe group, so
pyfly would run it in liveness too: a database that stops answering would fail liveness on every replica at once, and
the platform would restart them all (ADR 0037 decision 1: liveness answers while the process runs).
:class:`EventBusInReadiness` puts it in readiness only, as :class:`EventBusReadiness`, which also bounds its answer:
pyfly runs the readiness checks one after another, and the bus's own ping waits up to 2 seconds. Readiness answers
within 3 seconds while PostgreSQL does not answer: the database check's 1 second, the schema revision's 1 second and
the bus's :data:`EVENT_BUS_DEADLINE`.
"""

from __future__ import annotations

import asyncio
from typing import Any, Final

from pyfly.actuator import HealthIndicator, HealthStatus, ProbeGroup
from pyfly.container import component
from pyfly.context import ContextClosedEvent, app_event_listener
from pyfly.eda.health import EventPublisherHealthIndicator

EVENT_BUS_DEADLINE: Final = 0.25
"""Seconds readiness waits for the event bus's check before it answers ``UNKNOWN``."""


@component
class ShutdownReadiness:
    probe_groups = frozenset({ProbeGroup.READINESS})

    def __init__(self) -> None:
        self._closing = False

    def begin(self) -> None:
        """The replica is stopping: readiness fails from now on."""
        self._closing = True

    @app_event_listener
    async def closing(self, event: ContextClosedEvent) -> None:
        self.begin()

    async def health(self) -> HealthStatus:
        if self._closing:
            return HealthStatus("OUT_OF_SERVICE", {"reason": "shutting down"})
        return HealthStatus("UP")


class EventBusReadiness:
    """pyfly's event bus check, in readiness only, answered within ``deadline``.

    The bus's own failures (stopped, its relay ended) fail readiness as pyfly reports them. A check that has not
    answered by the deadline answers ``UNKNOWN``, which keeps readiness up: whether PostgreSQL answers is the database
    check's to decide, within its 1 second. The late check is not cancelled, since pyfly bounds it, and the next probe
    waits for it instead of starting another, so one check at most runs."""

    probe_groups = frozenset({ProbeGroup.READINESS})

    def __init__(self, check: HealthIndicator, deadline: float = EVENT_BUS_DEADLINE) -> None:
        self._check = check
        self._deadline = deadline
        self._running: asyncio.Task[HealthStatus] | None = None

    async def health(self) -> HealthStatus:
        running = self._running
        if running is None or running.get_loop() is not asyncio.get_running_loop():
            running = self._running = asyncio.get_running_loop().create_task(self._check.health())
            running.add_done_callback(self._ended)
        done, _ = await asyncio.wait({running}, timeout=self._deadline)
        if running in done:
            return running.result()
        late = f"the event bus did not answer within {self._deadline:g} s; the database check decides"
        return HealthStatus("UNKNOWN", {"reason": late})

    def _ended(self, task: asyncio.Task[HealthStatus]) -> None:
        if self._running is task:
            self._running = None


@component
class EventBusInReadiness:
    """A pyfly ``BeanPostProcessor``: replaces the ``eda_health`` bean with :class:`EventBusReadiness` once it is
    built, before the actuator registers it, so the actuator finds it in readiness only."""

    singletons_only = True
    """The actuator registers singletons only."""

    def before_init(self, bean: Any, bean_name: str) -> Any:
        return bean

    def after_init(self, bean: Any, bean_name: str) -> Any:
        if isinstance(bean, EventPublisherHealthIndicator):
            return EventBusReadiness(bean)
        return bean
