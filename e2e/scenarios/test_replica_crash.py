"""A replica that dies in the middle of a transaction leaves nothing of it, and the client's retry on another replica
has one effect (R52.3, EC-65).

The scenario stops replica 1's claim transaction just before its commit, where it waits for the live lock (the last
lock a writing transaction takes, claims.md "Scopes and lock keys"; locks.py's lock order) that a database session
of the scenario holds. It finds that transaction by the claim's scope lock, kills replica 1 the way a crash does
(SIGKILL, no shutdown), lets the database end the orphaned transaction, and retries the same idempotency key on the
suite's own server.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest

from baton_protocol import ids
from e2e.harness import processes
from e2e.harness.api import Api
from e2e.harness.postgres import BatonDatabase
from e2e.harness.server import BatonServer, ServerSettings
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import journal, start_session

IN_FLIGHT_SECONDS = 15.0  # replica 1 starts the transaction and reaches the live lock
ROLLBACK_SECONDS = 15.0  # the database notices the dead client once the lock is free, and rolls back

# pg_locks splits an advisory lock's bigint key in two 32-bit halves: classid the high one, objid the low one.
# The backend that holds the claim's scope lock ($1 the organization, $2 the scope) and waits for the live lock:
# replica 1's claim, before its commit.
_IN_FLIGHT = (
    "SELECT w.pid FROM pg_locks w WHERE w.locktype = 'advisory' AND NOT w.granted AND w.objsubid = 1 "
    "AND ((w.classid::bigint << 32) | w.objid::bigint) = hashtextextended('baton:live', 0) "
    "AND w.pid IN (SELECT l.pid FROM pg_locks l WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 1 "
    "AND ((l.classid::bigint << 32) | l.objid::bigint) "
    "= hashtextextended('baton:claim-scope:' || $1::text || ':' || $2::text, 0))"
)
_OWN_KEYS = (
    "SELECT ((l.classid::bigint << 32) | l.objid::bigint) AS key FROM pg_locks l "
    "WHERE l.locktype = 'advisory' AND l.objsubid = 1 AND l.pid = pg_backend_pid() ORDER BY 1"
)


@pytest.fixture
def replica_one(baton_settings: ServerSettings, artifacts: Path) -> Iterator[BatonServer]:
    """Another server process on the same database, the replica that dies."""
    settings = replace(baton_settings, port=processes.free_port())
    with BatonServer(settings, log=artifacts / "replica-killed.log") as replica:
        yield replica


def org_id(api: Api) -> str:
    return str(ids.decode(api.call("getMe").expect(200).json()["organization"]["id"], "org"))


def claim_once(api: Api, body: dict[str, Any], key: str) -> httpx.Response | BaseException:
    """The client's request; a replica that dies under it gives no answer, only a broken connection."""
    try:
        return httpx.post(
            f"{api.base_url}/v1/claims",
            json=body,
            headers={"Authorization": f"Bearer {api.token}", "Idempotency-Key": key},
            timeout=IN_FLIGHT_SECONDS + ROLLBACK_SECONDS,
        )
    except httpx.TransportError as error:
        return error


@pytest.mark.criteria("AC-236")
async def test_a_replica_killed_before_its_commit_leaves_one_grant_after_the_retry_on_another(
    acme: Acme, ben: Seat, replica_one: BatonServer, baton_database: BatonDatabase
) -> None:
    project = acme.project()
    session = start_session(ben, project=project)
    name = f"release:crash-{uuid.uuid4().hex[:8]}"
    body = {
        "resource": {"kind": "named", "project": project.id, "named": name},
        "mode": "exclusive",
        "session": session,
    }
    key = f"e2e-{uuid.uuid4().hex}"
    organization, scope = org_id(ben.api), f"named:{name}"
    on_replica_one = ben.device.api(replica_one.url)

    connection = await asyncpg.connect(baton_database.endpoint.dsn(database=baton_database.name))
    try:
        async with connection.transaction():
            await connection.execute("SELECT pg_advisory_xact_lock(hashtextextended('baton:live', 0))")
            request = asyncio.create_task(asyncio.to_thread(claim_once, on_replica_one, body, key))

            async def in_flight() -> int | None:
                # A module constant; the organization and the scope go in as bind parameters $1 and $2.
                # nosemgrep: python.lang.security.audit.sqli.asyncpg-sqli.asyncpg-sqli
                return await connection.fetchval(_IN_FLIGHT, organization, scope)

            deadline = asyncio.get_running_loop().time() + IN_FLIGHT_SECONDS
            orphan = await in_flight()
            while orphan is None and not request.done() and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.05)
                orphan = await in_flight()
            assert orphan is not None, f"replica 1's claim never waited before its commit: {request}"
            replica_one.kill()
        # The scenario's transaction ends here: the live lock is free, and the orphan finds its client gone.
        answered = await request
        assert isinstance(answered, httpx.TransportError), f"the killed replica answered: {answered!r}"

        async def gone() -> bool | None:
            alive = await connection.fetchval("SELECT count(*) FROM pg_stat_activity WHERE pid = $1", orphan)
            return True if alive == 0 else None

        deadline = asyncio.get_running_loop().time() + ROLLBACK_SECONDS
        while await gone() is None:
            assert asyncio.get_running_loop().time() < deadline, "the killed replica's transaction outlived it"
            await asyncio.sleep(0.05)
        # A literal; the key goes in as the bind parameter $1.
        # nosemgrep: python.lang.security.audit.sqli.asyncpg-sqli.asyncpg-sqli
        left = await connection.fetchval("SELECT count(*) FROM baton.idempotency_keys WHERE key = $1", key)
        assert left == 0, "nothing of the killed transaction remains, its idempotency key neither"
    finally:
        await connection.close()

    retried = ben.api.call("createClaim", body=body, idempotency_key=key).expect(200)
    granted = retried.json()
    assert granted["outcome"] == "granted", granted
    replayed = ben.api.call("createClaim", body=body, idempotency_key=key).expect(200)
    assert replayed.headers.get("idempotency-replayed") == "true"
    assert replayed.json()["claim"]["id"] == granted["claim"]["id"]
    grants = [entry for entry in journal(ben.api, type="claim.granted") if name in str(entry)]
    assert [entry["subject"] for entry in grants] == [{"type": "claim", "id": granted["claim"]["id"]}], grants
    claim = granted["claim"]
    ben.api.call("releaseClaim", path={"claimId": claim["id"]}, body={"fencing_token": claim["fencing_token"]}).expect(
        200
    )


def test_the_scope_key_of_a_lock_reads_back_from_pg_locks_signed_keys_too(baton_database: BatonDatabase) -> None:
    """The scenario finds replica 1's transaction by the key of its scope lock, which pg_locks splits in two 32-bit
    halves: a negative key must read back whole, or the scenario would wait for a transaction it can never see."""

    async def held() -> list[int]:
        connection = await asyncpg.connect(baton_database.endpoint.dsn(database=baton_database.name))
        try:
            async with connection.transaction():
                keys = [-(2**62) - 7, 2**40 + 3, -1]
                for one in keys:
                    await connection.execute("SELECT pg_advisory_xact_lock($1::bigint)", one)
                rows = await connection.fetch(_OWN_KEYS)
                return [int(row["key"]) for row in rows]
        finally:
            await connection.close()

    assert asyncio.run(held()) == sorted([-(2**62) - 7, 2**40 + 3, -1])
