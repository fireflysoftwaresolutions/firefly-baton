"""The claim sweeper feeds ``baton_claim_expiry_lag_seconds`` (ADR 0037): after each pass it observes how long the
oldest granted claim the pass left past its end has waited, so the gauge grows while the sweeper is stopped and drops
once a pass expires what was due."""

from __future__ import annotations

import datetime as dt

import pytest
from pyfly.observability.metrics import MetricsRegistry

from baton_server.coordination.application.jobs import ClaimSweeper
from baton_server.coordination.domain.claims import ClaimState
from baton_server.shared.observability.metrics import BatonMetrics, ExpiryLag
from packages.server.tests.unit.coordination.test_claim_service import BEN, World
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.unit.shared.transactions import memory_transactions


class Monotonic:
    """The process clock the gauge reads at a scrape, in seconds."""

    def __init__(self) -> None:
        self.now = 5000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def metrics() -> BatonMetrics:
    return BatonMetrics(MetricsRegistry())


async def test_the_lag_grows_while_the_sweeper_is_stopped_and_drops_after_a_pass(metrics: BatonMetrics) -> None:
    world = World()
    held = await world.claim(BEN, "chapters/**")
    world.store.lease_ends[BEN.session_id] = START + dt.timedelta(minutes=1)  # type: ignore[index]
    seconds = Monotonic()
    lag = ExpiryLag(metrics, clock=seconds)
    sweeper = ClaimSweeper(world.service, world.clock, lag)
    with memory_transactions():
        await sweeper.sweep()
    assert lag.value() == 0.0, "nothing was due at the first pass"

    world.clock.advance(minutes=3)
    seconds.now += 60
    stopped_a_minute = lag.value()
    seconds.now += 60
    assert lag.value() == stopped_a_minute + 60, "a stopped sweeper's lag grows by a second each second"
    assert stopped_a_minute == 59.0

    with memory_transactions():
        await sweeper.sweep()
    assert world.store.rows[held.claim.id].state is ClaimState.EXPIRED
    assert lag.value() == 0.0, "the pass expired the claim that was due"


async def test_a_pass_that_leaves_a_claim_due_reports_how_long_it_has_waited(
    metrics: BatonMetrics, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = World()
    held = await world.claim(BEN, "chapters/**")
    world.store.lease_ends[BEN.session_id] = START + dt.timedelta(minutes=1)  # type: ignore[index]
    world.clock.advance(minutes=3)

    async def failing(*_: object, **__: object) -> int:
        raise RuntimeError("the scope's unit failed")

    monkeypatch.setattr(world.service, "sweep_scope", failing)
    seconds = Monotonic()
    lag = ExpiryLag(metrics, clock=seconds)
    with memory_transactions():
        await ClaimSweeper(world.service, world.clock, lag).sweep()
    assert world.store.rows[held.claim.id].state is ClaimState.GRANTED
    assert lag.value() == 120.0, "the claim ended two minutes before the pass and is still due"
    seconds.now += 5
    assert lag.value() == 125.0
