"""Pushed commits on the running server and PostgreSQL 17 (contracts/hooks.md "Pushed commits"): a ``push.intent``
batch queues the commits it names that baton has not recorded and answers without recording them; a retried push
queues nothing twice, and the recorder records each queued commit once, as an unattributed commit result, and none
that a hook recorded after the push queued it.

The server runs with its scheduler off, so the queue holds what the batches left until the test runs the recorder.
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from pyfly.core import PyFlyApplication

from baton_server.app import BatonApplication, configuration_path, create_application
from baton_server.ledger.application.jobs import PushedCommitRecorder
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, environment
from packages.server.tests.mcp.support import http, serving

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, organization, issue = served.port, served.organization, served.issue


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def application(baton: Any, port: int) -> AsyncIterator[Running]:
    """The served application as the suite's, with its scheduler off: no recorder runs unless the test runs it."""
    values = {
        "PYFLY_PROFILES_ACTIVE": "test",
        "PYFLY_DATA_RELATIONAL_URL": baton.url("baton_app", driver="asyncpg"),
        "PYFLY_BATON_PUBLIC_URL": f"http://127.0.0.1:{port}",
        "PYFLY_SCHEDULING_ENABLED": "false",
    }
    with environment(values):
        pyfly = PyFlyApplication(BatonApplication, config_path=configuration_path())
        running = serving(create_application(pyfly), port)
        url = await running.__aenter__()
    try:
        yield Running(url, pyfly)
    finally:
        await running.__aexit__(None, None, None)


def git_event(org: Organization, event: str, key: str, **fields: Any) -> dict[str, Any]:
    return {
        "v": 1,
        "event": event,
        "repo": {"remote": f"github.com/{org.slug}/repo", "branch": "main", "head": "c" * 40},
        "session_hint": {"session": None, "host_kind": None, "host_session_id": None},
        "paths": [{"path": "reports/pricing-survey.md", "op": "modify"}],
        "held_tokens": [],
        "commit": None,
        "batch": {"index": 0, "count": 1},
        "client": {"idempotency_key": key},
        **fields,
    }


async def post(application: Running, token: str, body: dict[str, Any]) -> None:
    key = body["client"]["idempotency_key"]
    async with http(token, **{"Idempotency-Key": key}) as rest:
        answered = await rest.post(f"{application.url}/v1/git-events", json=body)
    assert answered.status_code == 200, answered.text


async def queued(baton: Any, org: Organization) -> list[str]:
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch("SELECT sha FROM pushed_commits ORDER BY sha")
    return [row["sha"] for row in rows]


async def commit_results(baton: Any, org: Organization) -> dict[str, list[tuple[Any, ...]]]:
    """Each commit's live results as (session, session resolution, author), and its ``result.recorded`` entries."""
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT commit_sha, session_id, details ->> 'session_resolution' AS resolution, "
            "details ->> 'author' AS author FROM results WHERE kind = 'commit' AND state <> 'superseded' "
            "ORDER BY commit_sha, id"
        )
        entries = await connection.fetch(
            "SELECT payload -> 'details' ->> 'sha' AS sha FROM journal_entries WHERE type = 'result.recorded'"
        )
    found: dict[str, list[tuple[Any, ...]]] = {}
    for row in rows:
        found.setdefault(row["commit_sha"], []).append((row["session_id"], row["resolution"], row["author"]))
    for entry in entries:
        found.setdefault(entry["sha"], []).append(("entry",))
    return found


async def test_a_retried_push_queues_nothing_twice_and_the_recorder_records_each_commit_once(
    baton: Any, application: Running, organization: Organization, issue: Any
) -> None:
    token = await issue(organization)
    hooked, unseen, other = (secrets.token_hex(20) for _ in range(3))
    done = git_event(organization, "commit.done", "git-done", commit={"sha": hooked, "parents": []})
    await post(application, token, done)
    push = {"remote_ref": "refs/heads/main", "commits": [hooked, unseen, other, unseen]}

    await post(application, token, git_event(organization, "push.intent", "git-push-first", push=push))
    first = await queued(baton, organization)
    await post(application, token, git_event(organization, "push.intent", "git-push-retried", push=push))
    assert (first, await queued(baton, organization)) == (sorted([unseen, other]), sorted([unseen, other]))
    # A post-commit that arrives late records one of them before the recorder runs: the recorder skips it.
    late = git_event(organization, "commit.done", "git-done-late", commit={"sha": other, "parents": [hooked]})
    await post(application, token, late)

    recorder = application.bean(PushedCommitRecorder)
    assert await recorder.record() == 2
    recorded = await commit_results(baton, organization)
    unattributed = [(None, "none", None), ("entry",)]
    assert (recorded[unseen], recorded[other], len(recorded[hooked])) == (unattributed, unattributed, 2)

    await post(application, token, git_event(organization, "push.intent", "git-push-again", push=push))
    assert (await queued(baton, organization), await recorder.record()) == ([], 0)
    assert await commit_results(baton, organization) == recorded
