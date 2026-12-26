"""The NFR-1 release check's fixtures (ADR 0038, R53.2): the NFR-6 data set on PostgreSQL 17, a real ``baton-server``
on it, NFR-6's sustained load running through every measurement, and the budget check that keeps each verdict.

- **The data set** is ``nfr6_data.sql``, loaded into a database prepared as a deployment prepares one (the suite's
  ``postgres``), at ``BATON_NFR6_SCALE`` of its row counts: 1, the v1 scale of NFR-6, unless set lower to try the
  check on a small machine. ``perf/keep_live.sql`` stands in for its 300 live sessions' clients, once before the
  server starts and then every 30 seconds, so their sessions and claims stay live through the run.
- **The server** runs from source with the test profile and the prod profile's access log (JSON, request logging on),
  which ``world.access_log`` reads the server times from. It is one replica of a v1 deployment (ADR 0057): 4 Uvicorn
  workers, each with a pool of 10 connections and an overflow of 5 (:data:`MEASURED_REPLICA`).

Times depend on the host, so every test marked ``perf`` runs only with ``BATON_PERF=1``: on a quiet machine, or in
``performance.yml``, the release check. ``BATON_PERF_RESULTS`` names the JSON file the verdicts go to; the run's
summary lists them too.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from importlib import metadata
from pathlib import Path
from typing import Any

import pytest

from baton_protocol.ids import encode
from e2e.harness.paths import REPO_ROOT
from e2e.harness.postgres import BatonDatabase, PostgresEndpoint
from e2e.harness.server import BatonServer, ServerSettings, base_environment
from e2e.perf.budgets import Budget, Results, Verdict, blocking, judge, load_waivers
from e2e.perf.world import (
    DATA_SET,
    HELD,
    KEEP_LIVE,
    LOAD_RATE,
    MONOREPO,
    ORG,
    TEAM,
    Load,
    World,
    device_tokens,
)

PERF = os.environ.get("BATON_PERF") == "1"
SCALE = float(os.environ.get("BATON_NFR6_SCALE", "1"))
KEEP_LIVE_SECONDS = 30.0
STARTUP_SECONDS = 180.0
MEASURED_REPLICA = {
    "PYFLY_SERVER_WORKERS": "4",
    "PYFLY_DATA_RELATIONAL_POOL_SIZE": "10",
    "PYFLY_DATA_RELATIONAL_POOL_MAX_OVERFLOW": "5",
}
"""One replica as ADR 0057 sizes a v1 deployment: 4 workers, a pool of 10 and an overflow of 5 per worker."""
WARM_LOAD_SECONDS = 10
RESULTS = pytest.StashKey[Results]()


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "perf: NFR-1 timed on a real server under the NFR-6 load, a release check (BATON_PERF=1)"
    )
    config.addinivalue_line(
        "markers", "burst: a measurement that saturates the server, run after every other one (ADR 0057)"
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    # The check burst leaves the server working off its backlog: no gated time is measured in its wake.
    items.sort(key=lambda item: item.get_closest_marker("burst") is not None)
    if PERF:
        return
    skip = pytest.mark.skip(reason="a release check that measures time budgets: set BATON_PERF=1")
    for item in items:
        if item.get_closest_marker("perf"):
            item.add_marker(skip)


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter, config: pytest.Config) -> None:
    results = config.stash.get(RESULTS, None)
    if results is None or not results.lines:
        return
    terminalreporter.section("NFR-1 budgets")
    for key, value in results.context.items():
        terminalreporter.write_line(f"{key}: {value}")
    for line in results.lines:
        terminalreporter.write_line(line)


@pytest.fixture(scope="session")
def results(request: pytest.FixtureRequest) -> Results:
    named = os.environ.get("BATON_PERF_RESULTS")
    kept = Results(Path(named) if named else None, metadata.version("firefly-baton-server"))
    request.config.stash[RESULTS] = kept
    return kept


@pytest.fixture(scope="session")
def nfr6_database(postgres: PostgresEndpoint, artifacts: Path, results: Results) -> Iterator[BatonDatabase]:
    from tools.restore_drill import scaled_data_set

    database = BatonDatabase.prepare(postgres, environment=base_environment(), log=artifacts / "perf-migrations.log")
    try:
        started = time.monotonic()
        database.execute(scaled_data_set(DATA_SET.read_text(encoding="utf-8"), SCALE))
        database.execute("VACUUM ANALYZE")
        results.context.update(
            data_set_scale=SCALE,
            data_set_load_seconds=round(time.monotonic() - started),
            database_megabytes=round(database.fetchval("SELECT pg_database_size(current_database())") / 2**20),
            server="one replica of 4 workers, a pool of 10 and an overflow of 5 each (ADR 0057)",
            load=f"{LOAD_RATE:g} one-path checks a second",
        )
        results.write()
        yield database
    finally:
        database.drop()


@pytest.fixture(scope="session")
def keeper(nfr6_database: BatonDatabase) -> Iterator[None]:
    """``keep_live.sql`` once now and every 30 seconds until the session ends."""
    script = KEEP_LIVE.read_text(encoding="utf-8")
    nfr6_database.execute(script)
    stop = threading.Event()

    def keep() -> None:
        while not stop.wait(KEEP_LIVE_SECONDS):
            nfr6_database.execute(script)

    thread = threading.Thread(target=keep, name="keep-live", daemon=True)
    thread.start()
    yield
    stop.set()
    thread.join(timeout=60)


@pytest.fixture(scope="session")
def world(nfr6_database: BatonDatabase, keeper: None, artifacts: Path) -> Iterator[World]:
    del keeper
    (monorepo,) = nfr6_database.fetch(MONOREPO, ORG)
    team = [(row["member_id"], row["device_id"]) for row in nfr6_database.fetch(TEAM, ORG, monorepo["source_id"])]
    assert len(team) >= 2, f"the monorepo's team has {len(team)} members with a device"
    member = team[0][0]
    held = tuple(row["pattern"] for row in nfr6_database.fetch(HELD, ORG, monorepo["source_id"], member))
    tokens = asyncio.run(device_tokens(nfr6_database, team))
    log = artifacts / "perf-server.log"
    settings = ServerSettings(
        database_url=nfr6_database.app_url,
        extra={
            # The prod profile's access log: a JSON line per request, with its server time.
            "PYFLY_WEB_REQUEST_LOGGING_ENABLED": "true",
            "PYFLY_LOGGING_FORMAT": "json",
            "PYFLY_LOGGING_LEVEL_ROOT": "INFO",
            **MEASURED_REPLICA,
        },
    )
    server = BatonServer(settings, log=log)
    server.start(timeout=STARTUP_SECONDS)
    try:
        yield World(
            url=server.url,
            source=encode("src", monorepo["source_id"]),
            remote=f"https://{monorepo['normalized_url']}.git",
            member=member,
            token=tokens[0],
            load_tokens=tuple(tokens[1:]),
            held=held,
            log=log,
        )
    finally:
        server.stop()


@pytest.fixture(scope="session")
def load(world: World) -> Iterator[Load]:
    """NFR-6's load, from 10 seconds before the first measurement to the end of the session."""
    running = Load(world, LOAD_RATE)
    running.start()
    deadline = time.monotonic() + 60
    while len(running.answered) < WARM_LOAD_SECONDS * LOAD_RATE:
        assert time.monotonic() < deadline, f"the load got {len(running.answered)} answers in 60 seconds"
        time.sleep(0.5)
    yield running
    running.stop()


@pytest.fixture(scope="session")
def hold(results: Results) -> Callable[..., list[Verdict]]:
    """Judge each ``(budget, times)``, keep every verdict and each of ``problems`` (what else the measurement saw go
    wrong), and fail the release check, naming every budget it missed without a waiver and every problem.

    A measurement none of whose budgets gate (ADR 0057's check burst) blocks nothing: its misses and problems are kept
    as reported, and the test ends as an expected failure that names them."""
    waivers = load_waivers()

    def check(
        measured: Sequence[tuple[Budget, Sequence[float]]], *, problems: Sequence[str] = (), **extra: Any
    ) -> list[Verdict]:
        gates = any(budget.gates for budget, _ in measured)
        verdicts: list[Verdict] = []
        found = [*problems]
        for budget, times in measured:
            if not times:
                found.append(f"{budget.name}: no {budget.statistic} to judge, nothing measured answered")
                continue
            verdict = judge(budget, times, version=results.version, waivers=waivers, root=REPO_ROOT)
            results.keep(verdict, times, **extra)
            verdicts.append(verdict)
        for line in found:
            results.problem(line, gates=gates, **extra)
        missed = [blocking(verdict) for verdict in verdicts if not verdict.passed]
        if found and gates:
            missed.append(f"{'; '.join(found)}. The release is blocked (R53.2)")
        if missed:
            pytest.fail("\n".join(missed))
        reported = [verdict.line() for verdict in verdicts if not verdict.within and not verdict.waiver]
        if reported or found:
            pytest.xfail(f"{'; '.join([*reported, *found])}. Reported, not gated (ADR 0057)")
        return verdicts

    return check
