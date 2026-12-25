"""NFR-6's check burst on the measured replica (ADR 0057): a v1 deployment holds NFR-6's burst of 500 one-path checks
a second for one minute on its two replicas, 250 a second each. So the release check offers its one replica of 4
workers 250 checks a second for one minute on the full NFR-6 data set: the sustained load's 100 and 150 more from the
same members' devices, the same mix of paths in conflict and free paths. Every check the server answered while the
burst ran is judged against NFR-1's one-path budgets, beside the rate it answered, the checks that failed and the
checks the load could not send because 400 were already waiting.

The release check's free runner shares 4 vCPUs between the server, PostgreSQL and the load, so ADR 0057 reports the
burst without gating the release until a larger runner is bought: its verdicts are kept in the results and the summary
like the others, and a miss ends this test as an expected failure that names it. It runs after every other
measurement (``burst``), so none is taken while the server works off the burst's backlog.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import pytest

from e2e.perf.budgets import BURST_ONE_PATH_P50, BURST_ONE_PATH_P99, Budget
from e2e.perf.world import LOAD_WAITING, Load, World, access_log

pytestmark = [pytest.mark.perf, pytest.mark.burst]

BURST_RATE = 250.0
"""ADR 0057: one replica's share of NFR-6's burst of 500 checks a second on two replicas."""
BURST_SECONDS = 60.0


def test_one_replica_answers_its_share_of_the_check_burst_within_nfr1(
    world: World, load: Load, hold: Callable[..., Any]
) -> None:
    logged = len(access_log(world.log))
    dropped = load.dropped
    burst = Load(world, BURST_RATE - load.rate, seconds=BURST_SECONDS)
    started = time.monotonic()
    burst.start()
    burst.join()
    ended = time.monotonic()

    checks = [each for each in access_log(world.log)[logged:] if (each.method, each.path) == ("POST", "/v1/checks")]
    server_ms = [each.server_ms for each in checks if each.status == 200]
    rate = load.rate_between(started, ended) + burst.rate_between(started, ended)
    failed = load.failures_between(started, ended) + burst.failures_between(started, ended)
    not_sent = load.dropped - dropped + burst.dropped
    problems = []
    if rate < 0.95 * BURST_RATE:
        problems.append(f"Check burst: {rate:.0f} checks a second answered of the {BURST_RATE:g} sent")
    if failed:
        problems.append(f"Check burst: {failed:,} checks failed")
    if not_sent:
        problems.append(f"Check burst: {not_sent:,} checks not sent, {LOAD_WAITING} already waiting")
    client_ms = burst.client_times()
    seen = {
        "burst_rate": BURST_RATE,
        "burst_seconds": round(ended - started, 1),
        "answered_rate": round(rate, 1),
        "failed": failed,
        "not_sent": not_sent,
        "client_p50_ms": round(BURST_ONE_PATH_P50.measure(client_ms), 1) if client_ms else None,
        "client_p99_ms": round(BURST_ONE_PATH_P99.measure(client_ms), 1) if client_ms else None,
    }
    measured: list[tuple[Budget, list[float]]] = [(BURST_ONE_PATH_P50, server_ms), (BURST_ONE_PATH_P99, server_ms)]
    hold(measured, problems=problems, **seen)
