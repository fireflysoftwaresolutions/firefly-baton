"""NFR-1's claim checks at its three sizes on a real server and PostgreSQL 17, under the NFR-6 load (R53.2, ADR 0038):
one path (p50 under 50 ms, p99 under 200 ms), 1,000 paths (p95 under 1 s) and 10,000 paths (every check under 3 s),
each check's server time read from the server's access log and judged against its row of the budget table.

The member who checks belongs to the team of the data set's busiest source, and every check asks about paths other
members hold exclusively (each one a conflict) beside paths nobody claimed, so the check does its whole work. While
each measurement runs, the NFR-6 load sends 100 one-path checks a second. A measured check that fails, and a load whose
checks were answered below 95 a second or failed, block the release beside the budgets: the times would no longer be
under the NFR-6 load.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from e2e.perf.budgets import ONE_PATH_P50, ONE_PATH_P99, TEN_THOUSAND_PATHS, THOUSAND_PATHS
from e2e.perf.world import FREE, Load, World, load_problems, server_times

pytestmark = pytest.mark.perf

HOOK_BATCH_BUDGET_MS = 1_500
GIVE_UP_AFTER = 10
"""Failed checks after which a measurement stops: the release is blocked already, and each one may wait 30 seconds."""
"""What the git hook waits for each batch of 10,000 paths (baton_cli.hook.git_hook.BATCH_BUDGET)."""


def paths(world: World, held: int, free: int, tag: str) -> list[str]:
    assert len(world.held) >= held, f"the data set holds {len(world.held)} paths of the monorepo, not {held}"
    return [*world.held[:held], *(f"{FREE}/{tag}/{index}.md" for index in range(free))]


@dataclass(frozen=True)
class Measured:
    server_ms: list[float]
    """The server time of each measured check that answered 200."""
    problems: list[str]
    """What blocks the release beside the budget: checks that failed, a load that did not hold."""
    seen: dict[str, Any]


def measure(world: World, load: Load, checked: list[str], *, conflicts: int, runs: int, warm: int) -> Measured:
    """``runs`` checks of ``checked`` after ``warm`` ones, each answer with ``conflicts`` paths in conflict."""
    body = {"source": world.source, "branch": "main", "mode": "exclusive", "paths": checked}
    measured: list[str] = []
    client_ms: list[float] = []
    failed: list[int] = []
    started = time.monotonic()
    sent = 0
    with httpx.Client(base_url=world.url, headers={"Authorization": f"Bearer {world.token}"}, timeout=30) as client:
        for run in range(warm + runs):
            if len(failed) >= GIVE_UP_AFTER:
                break
            sent += 1
            transaction = f"perf-{uuid.uuid4().hex}"
            began = time.perf_counter()
            try:
                answer = client.post("/v1/checks", json=body, headers={"X-Transaction-Id": transaction})
            except httpx.TransportError:  # timed out, or the server reset the connection
                failed.append(0)
                continue
            took = (time.perf_counter() - began) * 1000
            if answer.status_code != 200:
                failed.append(answer.status_code)
                continue
            found = sum(1 for result in answer.json()["results"] if result["status"] == "conflict")
            assert found == conflicts, f"{found} paths in conflict, not {conflicts}"
            if run >= warm:
                measured.append(transaction)
                client_ms.append(took)
    ended = time.monotonic()
    problems = load_problems(load, started, ended)
    if failed:
        size = f"{len(checked):,} path{'s' if len(checked) != 1 else ''}"
        problems.append(f"{len(failed)} of {sent} checks of {size} failed (0: no answer): {sorted(set(failed))}")
    seen = {
        "paths": len(checked),
        "client_ms": [round(each, 1) for each in client_ms],
        "failed": len(failed),
        "load_rate": round(load.rate_between(started, ended), 1),
        "load_dropped": load.dropped,
    }
    return Measured(server_times(world.log, measured), problems, seen)


def test_a_one_path_check_answers_within_nfr1_under_the_nfr6_load(
    world: World, load: Load, hold: Callable[..., Any]
) -> None:
    run = measure(world, load, paths(world, 1, 0, "one"), conflicts=1, runs=200, warm=20)
    hold([(ONE_PATH_P50, run.server_ms), (ONE_PATH_P99, run.server_ms)], problems=run.problems, **run.seen)


def test_a_check_of_1000_paths_answers_within_nfr1_under_the_nfr6_load(
    world: World, load: Load, hold: Callable[..., Any]
) -> None:
    run = measure(world, load, paths(world, 300, 700, "thousand"), conflicts=300, runs=20, warm=2)
    hold([(THOUSAND_PATHS, run.server_ms)], problems=run.problems, **run.seen)


def test_a_check_of_10000_paths_answers_within_nfr1_under_the_nfr6_load(
    world: World, load: Load, hold: Callable[..., Any]
) -> None:
    held = min(1_000, len(world.held))
    run = measure(world, load, paths(world, held, 10_000 - held, "ten-thousand"), conflicts=held, runs=10, warm=1)
    over_hook = sum(1 for each in run.server_ms if each >= HOOK_BATCH_BUDGET_MS)
    hold([(TEN_THOUSAND_PATHS, run.server_ms)], problems=run.problems, over_hook_batch_budget=over_hook, **run.seen)
