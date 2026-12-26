"""A run's calibration on PostgreSQL 17 with row-level security (AC-109, R28.9, OQ-171): the finished runs of a project
and kind of work are numbered by their close, in fixed blocks of 20, and the calibration is the median ratio of the
last complete block, never a sliding last 20, so a calibration read before and after one more run finishes cannot be
subtracted to show that run's time.

The work is a series of desk research briefs; the other contexts are the in-memory gateways of the services test."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from pyfly.context import ApplicationContext

from baton_server.execution.domain.calibration import Calibration
from baton_server.execution.domain.work import RunMode
from packages.server.tests.integration.test_execution_services import (
    Services,
    context,
    device_principal,
    services_for,
    started,
)

__all__ = ["context"]  # the execution repositories on the test database

KIND = "desk-research"
CLOSED = dt.datetime(2026, 11, 2, 9, 0, tzinfo=dt.UTC)


async def finished_runs(
    services: Services, baton: Any, ratios: list[float], *, first: int = 0, kind: str = KIND
) -> None:
    """One done run per ratio, its estimate 60 minutes and its actual time ``60 * ratio``, closed a minute apart in the
    order of ``ratios`` from minute ``first``; the runs close in the reverse of the order they start in."""
    principal = device_principal(services.org, await started(services))
    runs: list[uuid.UUID] = []
    for _ in ratios:

        async def finish() -> uuid.UUID:
            run = await services.runs.start_run(
                principal,
                goal="Heat pump subsidy brief",
                mode=RunMode.AUTO,
                kind_of_work=kind,
                estimate_minutes=60,
                project_id=None,
                session_id=None,
            )
            return (await services.runs.end_run(principal, run.id, reason=None, base_version=None)).id

        runs.append(await services.unit(finish))
    async with baton.transaction("baton_app", services.org.id) as connection:
        for position, (run_id, ratio) in enumerate(zip(reversed(runs), ratios, strict=True)):
            await connection.execute(
                "UPDATE progress_runs SET ended_at = $3, actual_active_minutes = $4 WHERE org_id = $1 AND id = $2",
                services.org.id,
                run_id,
                CLOSED + dt.timedelta(minutes=first + position),
                Decimal(str(60 * ratio)),
            )


async def calibration(services: Services) -> Calibration:
    principal = device_principal(services.org)
    return await services.unit(
        lambda: services.runs.calibration(principal, project_id=services.org.project_id, kind_of_work=KIND, estimate=60)
    )


async def test_the_calibration_is_the_last_complete_block_of_twenty_runs_numbered_by_their_close(
    context: ApplicationContext, organization: Any, baton: Any
) -> None:
    """Nineteen finished runs complete no block and show nothing. Runs closed with ratios 3.0 (the first), 1.0 (the
    next 9), 2.0 (the next 10) and 0.5 (the 21st) show the median of runs 1 to 20, 2.0, and a suggested 120 minutes;
    the 21st run opens the block being filled. A sliding last 20 (runs 2 to 21), or runs numbered by their start
    (which leaves out the 20th to close), would show 1.5."""
    services = services_for(organization)
    await finished_runs(services, baton, [3.0] + [1.0] * 9 + [2.0] * 9)
    assert await calibration(services) == Calibration(0, None, None, None)

    await finished_runs(services, baton, [2.0, 0.5], first=19)
    found = await calibration(services)
    assert (found.runs_counted, found.median_ratio, found.suggested_minutes, found.suppressed) == (20, 2.0, 120, None)
