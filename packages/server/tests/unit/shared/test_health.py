"""Readiness turns out of service once the context starts closing (R52.2); pyfly's event bus check is in readiness
only and answers within its deadline (R52.1)."""

import asyncio
from typing import Any, cast

from pyfly.actuator import HealthAggregator, HealthStatus
from pyfly.context import ApplicationContext, ContextClosedEvent
from pyfly.core import Config
from pyfly.eda.health import EventPublisherHealthIndicator

from baton_server.shared.web.health import EventBusInReadiness, EventBusReadiness, ShutdownReadiness


async def test_readiness_is_up_until_the_context_closes() -> None:
    """AC-510 (in part: no two replicas): Readiness fails while PostgreSQL is unreachable."""
    context = ApplicationContext(Config({"pyfly": {"data": {"enabled": False}}}))
    context.register_bean(ShutdownReadiness)
    await context.start()
    readiness = context.get_bean(ShutdownReadiness)
    assert (await readiness.health()).status == "UP"
    await context.stop()
    assert (await readiness.health()).status == "OUT_OF_SERVICE"


async def test_a_closed_event_alone_turns_it_out_of_service() -> None:
    readiness = ShutdownReadiness()
    await readiness.closing(ContextClosedEvent())
    assert (await readiness.health()).status == "OUT_OF_SERVICE"


class StoppedBus:
    """An event bus whose relay ended: pyfly's check reports it DOWN."""

    async def health_status(self) -> HealthStatus:
        return HealthStatus("DOWN", {"reason": "the relay's task ended"})


async def test_the_event_bus_check_fails_readiness_and_never_liveness() -> None:
    """A database that stops answering must not fail liveness, or the platform restarts every replica at once."""
    built = EventPublisherHealthIndicator(cast(Any, StoppedBus()))
    aggregator = HealthAggregator()
    aggregator.add_indicator("eda_health", EventBusInReadiness().after_init(built, "eda_health"))

    liveness, readiness = await aggregator.check_liveness(), await aggregator.check_readiness()

    assert (liveness.status, set(liveness.components)) == ("UP", set())
    assert (readiness.status, readiness.components["eda_health"].details) == (
        "DOWN",
        {"reason": "the relay's task ended"},
    )


class SilentCheck:
    """A check that answers only once ``answer`` is set, counting the checks started."""

    def __init__(self) -> None:
        self.answer = asyncio.Event()
        self.started = 0

    async def health(self) -> HealthStatus:
        self.started += 1
        await self.answer.wait()
        return HealthStatus("UP")


async def test_a_late_event_bus_check_answers_unknown_and_the_next_probe_waits_for_it() -> None:
    silent = SilentCheck()
    readiness = EventBusReadiness(silent, deadline=0.01)

    first, second = await readiness.health(), await readiness.health()
    silent.answer.set()
    third = await readiness.health()
    fourth = await readiness.health()

    assert (first.status, second.status, third.status, fourth.status) == ("UNKNOWN", "UNKNOWN", "UP", "UP")
    assert silent.started == 2  # the second and third probes waited for the first check; the fourth started anew
