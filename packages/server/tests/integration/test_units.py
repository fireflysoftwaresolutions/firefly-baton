"""The suite's own slice (units.py, D549): a slice of a bean with ``@scheduled`` jobs runs none of them unless the test
asks, so a job the test calls itself never races a run of the scheduler that started with the slice (lesson
L-iibjsab6ewfw: a concurrent cleanup emptied the test's batch and ended its loop early)."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from pyfly.container import service
from pyfly.scheduling import scheduled

from packages.server.tests.integration.conftest import BatonDatabase
from packages.server.tests.integration.units import slice_of


@service
class Ticking:
    """A bean whose job the scheduler runs at once when it starts, then every hour."""

    def __init__(self) -> None:
        self.ran = asyncio.Event()

    @scheduled(fixed_delay=timedelta(hours=1))
    async def tick(self) -> None:
        self.ran.set()


async def test_a_slice_runs_none_of_its_beans_jobs_unless_the_test_asks(baton: BatonDatabase) -> None:
    async with slice_of(baton, Ticking, pool_size=1) as quiet:
        assert quiet.wiring_counts["scheduled"] == 0
        assert not quiet.get_bean(Ticking).ran.is_set()
    async with slice_of(baton, Ticking, pool_size=1, scheduling=True) as ticking:
        assert ticking.wiring_counts["scheduled"] == 1
        await asyncio.wait_for(ticking.get_bean(Ticking).ran.wait(), timeout=30)
