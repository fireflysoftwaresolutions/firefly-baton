"""A replica stopped with 50 requests in flight (R52.2; ADR 0037, graceful shutdown): ``baton-server`` runs as its own
process, started the way an operator starts it, on a database of its own in the integration suite's PostgreSQL 17.

Fifty item creations are in flight: 12 wait inside their units for the organization's journal heads, which the test
holds locked, as writes wait behind a slow one, and 38 are still sending their bodies. Only 12 hold a database
connection, so the worker's pool keeps some for readiness's own check. On ``SIGTERM`` readiness fails at once; after
the drain delay the replica takes no new connection; 3 seconds later the test lets the writes go and sends the rest of
the bodies, and each of the fifty ends committed, its item with its one journal entry, or rolled back with neither,
within the server's 30-second grace, and the process exits 0.
"""

from __future__ import annotations

import asyncio
import json
import signal
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest

from baton_protocol.ids import encode
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.integration.conftest import BatonDatabase, create_organization
from packages.server.tests.integration.test_shutdown import (
    _accepts,
    _status,
    _until,
    database,  # noqa: F401 - the shutdown tests' own database fixture
    device_token,
    started,
)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM is a POSIX signal")

IN_FLIGHT = 50
WAITING_IN_UNITS = 12
"""The requests that wait inside their units, each holding one of the worker's 15 pooled connections (10 and an
overflow of 5, ADR 0057), so 3 stay free for readiness's own read of the revision."""
DRAIN_SECONDS = 1.0
GRACE_SECONDS = 30.0
"""``pyfly.server.graceful-timeout``: how long requests in flight have to end once the replica stops taking new ones."""
READINESS_FAILS_WITHIN = 1.0
SLOW_WRITE_SECONDS = 3.0
"""How long the slow write keeps the heads once the replica takes no new connection: well inside the grace."""


async def created(installed: BatonDatabase, org_id: uuid.UUID, titles: list[str]) -> dict[str, tuple[int, int]]:
    """Each title's count of items and of ``item.created`` entries naming such an item, read as the superuser."""
    async with installed.connect() as connection:
        rows = await connection.fetch(
            "SELECT i.title, count(DISTINCT i.id) AS items, count(j.id) AS entries FROM baton.work_items i "
            "LEFT JOIN baton.journal_entries j ON j.org_id = i.org_id AND j.type = 'item.created' "
            "AND j.subject_id = i.id::text WHERE i.org_id = $1 AND i.title = ANY($2::text[]) GROUP BY i.title",
            org_id,
            titles,
        )
    found = {row["title"]: (int(row["items"]), int(row["entries"])) for row in rows}
    return {title: found.get(title, (0, 0)) for title in titles}


async def sending(port: int, token: str, body: bytes) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, bytes]:
    """A ``POST /v1/items`` whose head and the start of its body are sent; answers the stream and the body's rest."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    head = (
        "POST /v1/items HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
        f"Authorization: Bearer {token}\r\nIdempotency-Key: {uuid.uuid4().hex}\r\nContent-Length: {len(body)}\r\n\r\n"
    )
    writer.write(head.encode() + body[:20])
    await writer.drain()
    return reader, writer, body[20:]


async def finished(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, rest: bytes) -> int | str:
    """The status the server answers once the body's rest is sent, or how the connection ended."""
    try:
        writer.write(rest)
        await writer.drain()
        status = await reader.readline()
    except OSError as error:
        return type(error).__name__
    finally:
        writer.close()
    return int(status.split()[1]) if status.startswith(b"HTTP/1.1 ") else f"closed: {status!r}"


async def test_fifty_writes_in_flight_at_sigterm_each_end_committed_or_rolled_back_within_the_grace(
    database: BatonDatabase,  # noqa: F811 - the shutdown tests' own database fixture
    tmp_path: Path,
) -> None:
    """AC-238 (R52.2): replica 1 holds 50 requests in flight when it receives SIGTERM: it fails readiness at once,
    takes no new connection once its drain delay ends, and every one of the 50 ends committed or rolled back within 30
    seconds, with no client getting a partial effect: an answer of 201 has its item and its journal entry, any other
    end has neither."""
    org = await create_organization(database)
    token = await device_token(database, org, frozenset({Scope.READ, Scope.WORK}))
    project = encode("prj", org.project_id)
    titles = [f"Survey the fee tables, part {n}" for n in range(IN_FLIGHT)]
    with started(database, tmp_path, drain_delay=DRAIN_SECONDS) as served:
        readiness = f"{served.management_url}/actuator/health/readiness"
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(base_url=served.url, headers=headers, timeout=GRACE_SECONDS + 10) as client:

            async def create(title: str) -> int | str:
                body = {"project": project, "type": "task", "title": title}
                try:
                    sent = await client.post("/v1/items", json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
                except httpx.HTTPError as error:
                    return type(error).__name__
                return sent.status_code

            assert await create("Warm up the project's journal chain") == 201, served.logs()
            async with database.connect() as holder:
                held = holder.transaction()
                await held.start()
                await holder.execute("SELECT 1 FROM baton.journal_heads WHERE org_id = $1 FOR UPDATE", org.id)
                writes = [asyncio.create_task(create(title)) for title in titles[:WAITING_IN_UNITS]]
                bodies = [
                    await sending(
                        served.port, token, json.dumps({"project": project, "type": "task", "title": title}).encode()
                    )
                    for title in titles[WAITING_IN_UNITS:]
                ]
                await asyncio.sleep(0.5)  # every request reaches the server: in its unit, or reading its body
                assert not any(write.done() for write in writes), [write.result() for write in writes if write.done()]
                assert await asyncio.to_thread(_status, readiness) == 200

                served.process.send_signal(signal.SIGTERM)
                signalled = time.monotonic()
                assert await asyncio.to_thread(_until, lambda: _status(readiness) == 503, READINESS_FAILS_WITHIN), (
                    served.logs()
                )
                assert await asyncio.to_thread(_until, lambda: not _accepts(served.port), DRAIN_SECONDS + 2), (
                    served.logs()
                )
                await asyncio.sleep(SLOW_WRITE_SECONDS)
                assert not any(write.done() for write in writes), "a request ended before the writes were let go"
                await held.rollback()  # the slow write ends: the fifty go on
                writes += [asyncio.create_task(finished(*sent)) for sent in bodies]

                ended = await asyncio.wait_for(asyncio.gather(*writes), GRACE_SECONDS)
                within = time.monotonic() - signalled
        exited = await asyncio.to_thread(served.process.wait, GRACE_SECONDS)

    assert within < GRACE_SECONDS
    assert exited == 0, served.logs()
    effects = await created(database, org.id, titles)
    partial = {title: (end, effects[title]) for title, end in zip(titles, ended, strict=True)}
    assert {title: seen for title, seen in partial.items() if seen[1] != ((1, 1) if seen[0] == 201 else (0, 0))} == {}
    assert ended.count(201) == IN_FLIGHT, partial  # with the writes let go inside the grace, every one commits
