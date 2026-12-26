"""What the NFR-1 release check measures in and with: the data set's monorepo and its people, NFR-6's sustained load,
and the server's access log, where each request's server time is.

- **The people** are the members of the team of the data set's busiest source (the monorepo): one measures, the
  others (19 in the data set) make the load. Their device tokens are written through the server's own token
  repository, as the NFR-6 data set's tests write them: the data set's organization has no identity provider to sign
  in at.
- **The load** sends one-path checks of that source at 100 a second from the other members' devices, NFR-6's
  sustained rate, from the session's start to its end; a measurement names the rate the load reached while it ran.
- **The access log** is pyfly's ``http_request`` line per request, in JSON: its ``duration_ms`` is the server time,
  and its ``transaction_id`` the request's ``X-Transaction-Id``, which is how a measurement finds its own requests
  among the load's.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import threading
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

import httpx

from e2e.harness.paths import REPO_ROOT
from e2e.harness.postgres import BatonDatabase

DATA_SET = REPO_ROOT / "packages" / "server" / "tests" / "integration" / "nfr6_data.sql"
KEEP_LIVE = REPO_ROOT / "packages" / "server" / "tests" / "integration" / "perf" / "keep_live.sql"
ORG = uuid.UUID("0193f000-0000-7000-8000-00000000000a")
"""The data set's large organization."""
LOAD_RATE = 100.0
"""NFR-6: claim checks a second, sustained."""
LOAD_WAITING = 400
"""Load checks waiting for their answers at once, past which the load counts a check as dropped."""
FREE = "docs/claims"
"""A folder no claim of the data set covers: its paths are free in every source."""

MONOREPO = """
SELECT c.source_id, s.normalized_url
  FROM baton.claims c JOIN baton.sources s ON s.org_id = c.org_id AND s.id = c.source_id
 WHERE c.org_id = $1 AND c.state IN ('granted', 'waiting') GROUP BY c.source_id, s.normalized_url
 ORDER BY count(*) DESC, c.source_id LIMIT 1
"""
TEAM = """
SELECT DISTINCT ON (m.id) m.id AS member_id, d.id AS device_id
  FROM baton.source_bindings b
  JOIN baton.projects p ON p.org_id = b.org_id AND p.id = b.project_id
  JOIN baton.team_members tm ON tm.org_id = p.org_id AND tm.team_id = p.team_id
  JOIN baton.members m ON m.org_id = tm.org_id AND m.id = tm.member_id AND m.status = 'active' AND m.org_role = 'member'
  JOIN baton.devices d ON d.org_id = m.org_id AND d.member_id = m.id
 WHERE b.org_id = $1 AND b.source_id = $2
 ORDER BY m.id, d.id
"""
HELD = """
SELECT cp.pattern FROM baton.claims c
  JOIN baton.claim_patterns cp ON cp.org_id = c.org_id AND cp.claim_id = c.id AND cp.ord = 0 AND cp.is_literal
 WHERE c.org_id = $1 AND c.source_id = $2 AND c.state = 'granted' AND c.mode = 'exclusive' AND c.holder_member_id <> $3
 ORDER BY c.id
"""


@dataclass(frozen=True)
class World:
    url: str
    source: str
    remote: str
    member: uuid.UUID
    token: str
    load_tokens: tuple[str, ...]
    held: tuple[str, ...]
    """Paths of the monorepo that other members hold exclusively: each one a conflict in a check."""
    log: Path


@dataclass(frozen=True)
class AppRole:
    """The database as the integration suite's units ask for it: ``baton_app``'s URL."""

    database: BatonDatabase

    def url(self, role: str, driver: str = "") -> str:
        assert (role, driver) == ("baton_app", "asyncpg"), (role, driver)
        return self.database.app_url


async def device_tokens(database: BatonDatabase, people: Sequence[tuple[uuid.UUID, uuid.UUID]]) -> list[str]:
    """Real device tokens of ``(member, device)`` pairs of the data set, written through the server's repository, with
    the scopes a device login gives (every scope but admin): a push that names commits records them in the ledger."""
    from baton_server.identity.adapters.persistence.identity import SqlTokens
    from baton_server.identity.domain.tokens import AGENT_SCOPES, TokenKind, generate_token, new_token
    from baton_server.shared.kernel.ids import uuid7
    from baton_server.shared.kernel.transactions import TransactionSettings
    from packages.server.tests.integration.units import in_unit, slice_of

    tokens = SqlTokens()
    plaintexts: list[str] = []
    async with slice_of(AppRole(database), SqlTokens, pool_size=2):
        for member_id, device_id in people:
            secret = generate_token(TokenKind.DEVICE)
            token = new_token(
                org_id=ORG,
                token_id=uuid7(),
                secret=secret,
                scopes=AGENT_SCOPES,
                now=dt.datetime.now(dt.UTC),
                subject_member_id=member_id,
                device_id=device_id,
            )
            await in_unit(TransactionSettings(ORG, member_id, "perf-release-check"), partial(tokens.add, token))
            plaintexts.append(secret.plaintext)
    return plaintexts


@dataclass
class Load:
    """One-path checks of the monorepo at ``rate`` a second from the load members' devices, in a thread of its own,
    until it is stopped or for ``seconds``.

    Each check is sent on schedule whether the ones before it answered or not, up to :data:`LOAD_WAITING` at once (a
    check past that is counted as dropped): a server that cannot keep up shows as a lower rate, not a slower load."""

    world: World
    rate: float
    seconds: float | None = None
    """How long to send checks for; ``None`` sends until :meth:`stop`."""
    answered: list[tuple[float, int, float]] = field(default_factory=list[tuple[float, int, float]])
    """(monotonic time it answered, status, milliseconds the client waited) of each check; status 0 when the request
    failed."""
    dropped: int = 0
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=lambda: asyncio.run(self._run()), name="nfr6-load", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.join()

    def join(self) -> None:
        """Wait until the load has sent its checks and every one of them answered or failed."""
        if self._thread is not None:
            self._thread.join(timeout=(self.seconds or 0) + 60)

    def rate_between(self, start: float, end: float) -> float:
        """Checks answered 200 a second between two monotonic times."""
        ok = sum(1 for at, status, _ in list(self.answered) if start <= at <= end and status == 200)
        return ok / max(end - start, 1e-9)

    def failures_between(self, start: float, end: float) -> int:
        return sum(1 for at, status, _ in list(self.answered) if start <= at <= end and status != 200)

    def client_times(self) -> list[float]:
        """What the client waited for each check that answered 200, in milliseconds."""
        return [took for _, status, took in list(self.answered) if status == 200]

    async def _run(self) -> None:
        paths = [*self.world.held[:200], *(f"{FREE}/load/{index}.md" for index in range(200))]
        clients = [
            httpx.AsyncClient(base_url=self.world.url, headers={"Authorization": f"Bearer {token}"}, timeout=30)
            for token in self.world.load_tokens
        ]
        waiting: set[asyncio.Task[None]] = set()
        loop = asyncio.get_running_loop()
        due = loop.time()
        until = due + self.seconds if self.seconds is not None else None
        sent = 0
        try:
            while not self._stop.is_set() and (until is None or due < until):
                if len(waiting) < LOAD_WAITING:
                    body = {
                        "source": self.world.source,
                        "branch": "main",
                        "mode": "exclusive",
                        "paths": [paths[sent % len(paths)]],
                    }
                    task = loop.create_task(self._check(clients[sent % len(clients)], body))
                    waiting.add(task)
                    task.add_done_callback(waiting.discard)
                else:
                    self.dropped += 1
                sent += 1
                due += 1 / self.rate
                await asyncio.sleep(max(due - loop.time(), 0))
            await asyncio.gather(*waiting, return_exceptions=True)
        finally:
            for client in clients:
                await client.aclose()

    async def _check(self, client: httpx.AsyncClient, body: dict[str, Any]) -> None:
        began = time.perf_counter()
        try:
            status = (await client.post("/v1/checks", json=body)).status_code
        except httpx.HTTPError:
            status = 0
        self.answered.append((time.monotonic(), status, (time.perf_counter() - began) * 1000))


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    status: int
    server_ms: float
    transaction_id: str


def access_log(log: Path) -> list[Request]:
    """The server's ``http_request`` lines, and its ``http_request_failed`` lines (status 0: an error escaped the
    request), in the order it wrote them."""
    requests: list[Request] = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("{"):
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if entry.get("event") in ("http_request", "http_request_failed"):
            requests.append(
                Request(
                    str(entry["method"]),
                    str(entry["path"]),
                    int(entry.get("status_code", 0)),
                    float(entry["duration_ms"]),
                    str(entry.get("transaction_id")),
                )
            )
    return requests


def server_times(log: Path, transaction_ids: Sequence[str]) -> list[float]:
    """The server time of each request, in the order of ``transaction_ids``, once the log holds them all."""
    deadline = time.monotonic() + 10
    while True:
        found = {request.transaction_id: request.server_ms for request in access_log(log)}
        missing = [each for each in transaction_ids if each not in found]
        if not missing:
            return [found[each] for each in transaction_ids]
        assert time.monotonic() < deadline, f"{len(missing)} requests are not in the server's access log"
        time.sleep(0.2)


def requests_to(log: Path, path: str, *, after: int, count: int, seconds: float = 15) -> list[Request]:
    """The requests to ``path`` the server logged after its first ``after`` lines, once it logged ``count`` of them
    or ``seconds`` passed: a request the client stopped waiting for may still be running on the server."""
    deadline = time.monotonic() + seconds
    while True:
        found = [request for request in access_log(log)[after:] if request.path == path]
        if len(found) >= count or time.monotonic() >= deadline:
            return found
        time.sleep(0.2)


def load_problems(load: Load, start: float, end: float) -> list[str]:
    """What kept a measurement between two monotonic times from being under the NFR-6 load: the load's checks
    answered below 95 % of its rate, or failed."""
    rate, failures = load.rate_between(start, end), load.failures_between(start, end)
    problems = []
    if rate < 0.95 * load.rate:
        problems.append(f"NFR-6 load: {rate:.0f} checks a second answered of the {load.rate:g} sent")
    if failures:
        problems.append(f"NFR-6 load: {failures:,} checks failed")
    return problems
