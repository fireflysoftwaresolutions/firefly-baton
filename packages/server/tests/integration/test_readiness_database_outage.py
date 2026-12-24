"""Two replicas through a PostgreSQL outage (R52.1, ADR 0037): two ``baton-server`` processes, started as an operator
starts them, reach the integration suite's PostgreSQL 17 through a TCP proxy that stops answering for 30 seconds and
then answers again. Each replica's management port is read throughout: liveness stays up, readiness fails while the
database does not answer and passes again after. A client's request goes to replica 1 before the outage and its next
one to replica 2 after it: replica 2 serves it from the database alone.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
import pytest

from baton_protocol.ids import encode
from e2e.harness.proxy import FaultProxy
from packages.server.tests.integration.conftest import BatonDatabase, Cluster, Organization, drop_database
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    port,
)
from packages.server.tests.mcp.support import free_port

pytestmark = [
    pytest.mark.asyncio(loop_scope="module"),
    pytest.mark.skipif(sys.platform == "win32", reason="the replicas run as POSIX processes"),
]

STARTUP_SECONDS = 90.0
OUTAGE_SECONDS = 30.0
RECOVERY_SECONDS = 60.0


@dataclass(frozen=True)
class Replica:
    process: subprocess.Popen[bytes]
    url: str
    management: str
    log: Path

    def probe(self, group: str) -> int:
        try:
            return httpx.get(f"{self.management}/actuator/health/{group}", timeout=3).status_code
        except httpx.HTTPError:
            return 0

    def body(self, group: str) -> Any:
        """The probe's answer with its components, to name the check that failed."""
        try:
            return httpx.get(f"{self.management}/actuator/health/{group}", timeout=3).json()
        except httpx.HTTPError as error:
            return repr(error)

    def logs(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")[-3000:]


def through(database_url: str, proxy: FaultProxy) -> str:
    """The database URL with the proxy's address in place of PostgreSQL's."""
    parts = urlsplit(database_url)
    credentials = parts.netloc.rsplit("@", 1)[0]
    return urlunsplit(parts._replace(netloc=f"{credentials}@127.0.0.1:{proxy.port}"))


def start(database_url: str, log: Path) -> Replica:
    web, management = free_port(), free_port()
    environment = {key: value for key, value in os.environ.items() if not key.startswith(("PYFLY_", "BATON_"))}
    environment.update(
        {
            "PYFLY_PROFILES_ACTIVE": "test",
            "PYFLY_DATA_RELATIONAL_URL": database_url,
            "PYFLY_SERVER_HOST": "127.0.0.1",
            "PYFLY_SERVER_PORT": str(web),
            "PYFLY_MANAGEMENT_SERVER_PORT": str(management),
            "PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_COMPONENTS": "always",
            "PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_DETAILS": "always",
            "PYFLY_BATON_PUBLIC_URL": f"http://127.0.0.1:{web}",
            "PYTHONUTF8": "1",
        }
    )
    with log.open("wb") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "baton_server.main"], env=environment, stdout=output, stderr=subprocess.STDOUT
        )
    return Replica(process, f"http://127.0.0.1:{web}", f"http://127.0.0.1:{management}", log)


@pytest.fixture(scope="module")
def baton(cluster: Cluster, database_factory: Callable[..., BatonDatabase]) -> Iterator[BatonDatabase]:
    """This file's database, which the replicas and the suite's in-process server share (overrides the suite's)."""
    database = database_factory("baton_outage")
    yield database
    drop_database(cluster, database)


@pytest.fixture
def replicas(baton: BatonDatabase, tmp_path: Path) -> Iterator[tuple[FaultProxy, Replica, Replica]]:
    upstream = urlsplit(baton.url("baton_app"))
    assert upstream.port is not None
    with FaultProxy(upstream.port, upstream_host=upstream.hostname or "127.0.0.1") as proxy:
        url = through(baton.url("baton_app", driver="asyncpg"), proxy)
        both = (start(url, tmp_path / "replica-1.log"), start(url, tmp_path / "replica-2.log"))
        try:
            deadline = time.monotonic() + STARTUP_SECONDS
            for replica in both:
                while replica.probe("readiness") != 200:
                    if replica.process.poll() is not None or time.monotonic() > deadline:
                        pytest.fail(f"a replica did not become ready: {replica.logs()}")
                    time.sleep(0.2)
            yield proxy, *both
        finally:
            for replica in both:
                if replica.process.poll() is None:
                    replica.process.kill()
                    replica.process.wait()


def until(condition: Callable[[], bool], seconds: float, what: Callable[[], str]) -> float:
    """Wait for ``condition``; answers when it held, on the monotonic clock."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, what()
        time.sleep(0.2)
    return time.monotonic()


async def test_both_replicas_fail_readiness_while_postgresql_does_not_answer_and_pass_it_again_after(
    application: Running,  # noqa: F811 - the fixture imported above
    issue: Callable[..., Any],  # noqa: F811
    organization: Organization,
    replicas: tuple[FaultProxy, Replica, Replica],
) -> None:
    """AC-510: replicas 1 and 2 are ready; PostgreSQL stops answering for 30 seconds and comes back, and a client's
    next request goes to replica 2 after one to replica 1. Both replicas stay healthy (liveness up, the process
    running), fail readiness while PostgreSQL does not answer and pass it again after, and the request on replica 2
    needs nothing replica 1 kept: the session the client started on replica 1 and its claim's idempotency key are
    the database's, so replica 2 heartbeats that session and replays that claim's answer."""
    token = await issue(organization)
    await asyncio.to_thread(ride_out_the_outage, replicas, organization, {"Authorization": f"Bearer {token}"})


def ride_out_the_outage(
    replicas: tuple[FaultProxy, Replica, Replica], organization: Organization, headers: dict[str, str]
) -> None:
    """The test's steps, off the event loop: they wait on the replicas with blocking calls."""
    proxy, one, two = replicas
    started = httpx.post(
        f"{one.url}/v1/sessions",
        json={"host_kind": "claude-code", "host_session_id": uuid.uuid4().hex, "hooks": "active"},
        headers=headers,
        timeout=10,
    )
    assert started.status_code == 201, started.text
    session = started.json()["session"]["id"]
    key = f"outage-{uuid.uuid4().hex}"
    claim = {
        "resource": {"kind": "named", "project": encode("prj", organization.project_id), "named": "release:outage"},
        "mode": "exclusive",
        "session": session,
    }
    first = httpx.post(f"{one.url}/v1/claims", json=claim, headers={**headers, "Idempotency-Key": key}, timeout=10)
    assert first.status_code == 200, first.text

    proxy.blackhole()
    cut = time.monotonic()
    seen: list[tuple[int, int, int, int]] = []

    def both_unready() -> bool:
        probes = (one.probe("readiness"), two.probe("readiness"), one.probe("liveness"), two.probe("liveness"))
        seen.append(probes)
        return probes[0] != 200 and probes[1] != 200

    until(
        both_unready,
        OUTAGE_SECONDS - 5,
        lambda: f"readiness kept passing while PostgreSQL did not answer: {seen[-3:]}",
    )
    while time.monotonic() - cut < OUTAGE_SECONDS:
        seen.append((one.probe("readiness"), two.probe("readiness"), one.probe("liveness"), two.probe("liveness")))
        time.sleep(0.5)
    during = one.body("liveness")
    proxy.forward()
    until(
        lambda: one.probe("readiness") == 200 and two.probe("readiness") == 200,
        RECOVERY_SECONDS,
        lambda: f"readiness did not pass again once PostgreSQL answered: {one.logs()}",
    )

    liveness_failed = f"liveness failed during the outage: {sorted(set(seen))} {during}"
    assert all(probe == 200 for probes in seen for probe in probes[2:]), liveness_failed
    unready = [probes for probes in seen if probes[0] != 200 and probes[1] != 200]
    assert unready, seen
    assert all(probes[0] == 503 and probes[1] == 503 for probes in unready), seen
    assert (one.process.poll(), two.process.poll()) == (None, None), "a replica stopped"
    beat = httpx.post(f"{two.url}/v1/sessions/{session}/heartbeat", json={}, headers=headers, timeout=10)
    assert beat.status_code in (200, 204), beat.text
    again = httpx.post(f"{two.url}/v1/claims", json=claim, headers={**headers, "Idempotency-Key": key}, timeout=10)
    assert again.status_code == 200, again.text
    assert again.headers.get("idempotency-replayed") == "true"
    assert again.json()["claim"]["id"] == first.json()["claim"]["id"]
