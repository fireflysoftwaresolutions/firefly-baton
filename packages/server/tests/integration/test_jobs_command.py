"""``baton-server job run`` on PostgreSQL 17, as an operator runs it on the server host: a process of its own with the
server's configuration in the environment, on a database of its own (a job reads every organization of its database,
so no other test's rows reach it).

- ``job run SignInRefusalsCounted.run`` journals the counted refusals of an hour that ended as one
  ``sign_in.refusals_counted``, removes the count, and exits 0;
- it runs no other job: an idempotency key past its 24 hours, which the 10-minute cleanup removes as soon as the
  scheduler starts, is still there after the run.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

JOB_SECONDS = 180


@dataclass(frozen=True)
class Ran:
    completed: subprocess.CompletedProcess[str]
    database: Any
    org: Any


def server_environment(database: Any) -> dict[str, str]:
    """The server's configuration as a deployment sets it: the test profile and the runtime role's database URL."""
    environment = {key: value for key, value in os.environ.items() if not key.startswith(("PYFLY_", "BATON_"))}
    environment.update(
        PYFLY_PROFILES_ACTIVE="test",
        PYFLY_DATA_RELATIONAL_URL=database.url("baton_app", driver="asyncpg"),
    )
    return environment


async def seed(database: Any, org: Any) -> None:
    """Three refusals past the first 60 of the hour before last, and an idempotency key dated 2 days back."""
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sign_in_refusal_counts (org_id, hour, reason, provider_id, count) "
            "VALUES ($1, date_trunc('hour', now(), 'UTC') - interval '2 hours', 'not_a_member', NULL, 3)",
            org.id,
        )
        await connection.execute(
            "INSERT INTO baton.idempotency_keys (org_id, principal_id, key, method, route, body_sha256) "
            "VALUES ($1, $2, 'job-run', 'POST', '/v1/items', $3)",
            org.id,
            uuid.uuid4(),
            hashlib.sha256(b"job-run").digest(),
        )
    async with database.connect() as connection, connection.transaction():
        # dating a row back, as a restore would
        await connection.execute("SET LOCAL session_replication_role = replica")
        await connection.execute(
            "UPDATE baton.idempotency_keys SET created_at = created_at - interval '2 days' WHERE org_id = $1", org.id
        )


async def refusal_entries(database: Any, org: Any) -> list[dict[str, Any]]:
    async with database.connect() as connection:
        rows = await connection.fetch(
            "SELECT payload::text AS payload FROM baton.journal_entries "
            "WHERE org_id = $1 AND type = 'sign_in.refusals_counted' ORDER BY recorded_at, seq",
            org.id,
        )
    return [json.loads(row["payload"]) for row in rows]


async def rows_of(database: Any, org: Any, table: str) -> int:
    async with database.connect() as connection:
        return int(await connection.fetchval(f"SELECT count(*) FROM baton.{table} WHERE org_id = $1", org.id))  # noqa: S608


@pytest.fixture(scope="module")
def counted(database_factory: Callable[..., Any], make_organization: Callable[[Any], Any]) -> Ran:
    database = database_factory("baton_jobs")
    org = database.run(make_organization(database))
    database.run(seed(database, org))
    completed = subprocess.run(
        [sys.executable, "-m", "baton_server.main", "job", "run", "SignInRefusalsCounted.run"],
        env=server_environment(database),
        capture_output=True,
        text=True,
        timeout=JOB_SECONDS,
        check=False,
    )
    return Ran(completed, database, org)


def test_job_run_journals_the_counted_refusals_of_the_hours_that_ended_and_exits_0(counted: Ran) -> None:
    assert counted.completed.returncode == 0, counted.completed.stderr[-3000:]
    # pyfly's log shares standard output in the test profile: the result is the command's own line among it
    assert re.search(
        r"^SignInRefusalsCounted\.run finished in \d+\.\d\d s; it answered 1$", counted.completed.stdout, re.M
    ), counted.completed.stdout
    entries = counted.database.run(refusal_entries(counted.database, counted.org))
    assert [(entry["counts"], entry["providers"]) for entry in entries] == [({"not_a_member": 3}, [])]
    assert counted.database.run(rows_of(counted.database, counted.org, "sign_in_refusal_counts")) == 0


def test_job_run_starts_no_other_job(counted: Ran) -> None:
    assert counted.completed.returncode == 0, counted.completed.stderr[-3000:]
    assert counted.database.run(rows_of(counted.database, counted.org, "idempotency_keys")) == 1
