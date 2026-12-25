"""The statements a one-path check sends on PostgreSQL 17, through the whole served application: each costs about
0.3-0.45 ms of the server's CPU, and NFR-6's load sends 100 one-path checks a second to one replica of 4 workers. A
check reads the database clock, the source, its bindings, their projects and the policies once each, and a check in
conflict names its holder's source from that same read; it never reads one of them twice in its unit.

The check is the load's (e2e/perf/world.py): a device token, no session, ``exclusive``, one path. Only the
statements of the check's own task count: the live events reader and the scheduler send theirs on the same engine
while the check runs.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.engine import Engine

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
    start_session,
)
from packages.server.tests.mcp.support import path_claim

pytestmark = pytest.mark.asyncio(loop_scope="module")

READ_ONCE = ("SELECT now()", "baton.sources", "baton.source_bindings", "baton.projects", "baton.policies")
"""What a check reads in one statement each: the database clock, the source, its bindings, their projects and the
organization's and the project's policies."""


@contextlib.contextmanager
def captured(request_id: str) -> Iterator[list[str]]:
    """The statements the request ``request_id`` sends, from its unit's settings on, in its own task."""
    sent: list[tuple[asyncio.Task[Any] | None, str, tuple[Any, ...]]] = []

    def record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        sent.append((asyncio.current_task(), statement, tuple(parameters or ())))

    found: list[str] = []
    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield found
    finally:
        event.remove(Engine, "before_cursor_execute", record)
    first = next(index for index, (_, sql, args) in enumerate(sent) if "set_config" in sql and request_id in args)
    task = sent[first][0]
    found.extend(sql for each_task, sql, _ in sent[first:] if each_task is task)


def statements_reading(sent: list[str], name: str) -> int:
    """How many of ``sent`` read ``name``: the clock's own statement, or a table (``baton.projects``, never
    ``baton.project_grants``) wherever a statement names it."""
    if name == "SELECT now()":
        return sum(1 for sql in sent if sql.strip() == name)
    return sum(1 for sql in sent if re.search(rf"{re.escape(name)}\b(?!_)", sql))


def listed(sent: list[str]) -> str:
    return "\n".join(" ".join(sql.split())[:160] for sql in sent)


async def checked(application: Running, token: str, source: str, path: str) -> tuple[list[str], dict[str, Any]]:  # noqa: F811
    """The statements of a one-path check of ``path``, the second of two (the first warms what a server keeps), and
    the check's answer for the path."""
    body = {"source": source, "branch": "main", "mode": "exclusive", "paths": [path]}
    async with httpx.AsyncClient(base_url=application.url, headers={"Authorization": f"Bearer {token}"}) as client:
        warm = await client.post("/v1/checks", json=body)
        assert warm.status_code == 200, warm.text
        request_id = f"req-statements-{uuid.uuid4().hex[:12]}"
        with captured(request_id) as sent:
            answer = await client.post("/v1/checks", json=body, headers={"X-Request-Id": request_id})
    assert answer.status_code == 200, answer.text
    return sent, answer.json()["results"][0]


@pytest_asyncio.fixture(loop_scope="module")
async def world(
    baton: Any,
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
) -> tuple[str, str]:
    """Ana's device token and the source in which Ben's session holds ``chapters/one.md``."""
    ben = await add_member(baton, organization, "Ben")
    ben_token = await issue(organization, member=ben)
    ben_session = await start_session(ben_token, organization)
    claim = {**path_claim(organization, "chapters/one.md"), "session": encode("ses", ben_session)}
    async with httpx.AsyncClient(base_url=application.url, headers={"Authorization": f"Bearer {ben_token}"}) as client:
        claimed = await client.post("/v1/claims", json=claim, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert claimed.status_code == 200, claimed.text
    return await issue(organization), encode("src", organization.source_id)


async def test_a_free_one_path_check_reads_the_clock_source_projects_and_policies_once_in_7_statements(
    application: Running,  # noqa: F811
    world: tuple[str, str],
) -> None:
    token, source = world

    sent, answer = await checked(application, token, source, "drafts/new.md")

    assert (answer["status"], answer["conflicts"]) == ("ok", [])
    assert {name: statements_reading(sent, name) for name in READ_ONCE} == dict.fromkeys(READ_ONCE, 1), listed(sent)
    assert len(sent) == 7, listed(sent)


async def test_a_one_path_check_in_conflict_names_its_holders_source_from_the_checks_own_read_in_12_statements(
    application: Running,  # noqa: F811
    world: tuple[str, str],
) -> None:
    token, source = world

    sent, answer = await checked(application, token, source, "chapters/one.md")

    assert (answer["status"], [conflict["patterns"] for conflict in answer["conflicts"]]) == (
        "conflict",
        [["chapters/one.md"]],
    )
    assert {name: statements_reading(sent, name) for name in READ_ONCE} == dict.fromkeys(READ_ONCE, 1), listed(sent)
    assert len(sent) == 12, listed(sent)
