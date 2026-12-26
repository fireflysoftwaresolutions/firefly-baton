"""Pushed commits on the running server and PostgreSQL 17 (contracts/hooks.md "Pushed commits"): a ``push.intent``
batch queues the commits it names that baton has not recorded and answers without recording them; a retried push
queues nothing twice, and the recorder records each queued commit once, as an unattributed commit result, and none
that a hook recorded after the push queued it.

The server runs with its scheduler off, so the queue holds what the batches left until the test runs the recorder.
"""

from __future__ import annotations

import datetime as dt
import secrets
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
import pytest_asyncio
from pyfly.core import PyFlyApplication

from baton_protocol.ids import encode
from baton_server.app import BatonApplication, configuration_path, create_application
from baton_server.identity.domain.tokens import TokenKind
from baton_server.ledger.application.jobs import PushedCommitRecorder
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member, environment
from packages.server.tests.mcp.support import http, serving

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, organization, issue, start_session = served.port, served.organization, served.issue, served.start_session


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
    pushed, hooked_late = [(None, "pushed", None), ("entry",)], [(None, "none", None), ("entry",)]
    assert (recorded[unseen], recorded[other], len(recorded[hooked])) == (pushed, hooked_late, 2)

    await post(application, token, git_event(organization, "push.intent", "git-push-again", push=push))
    assert (await queued(baton, organization), await recorder.record()) == ([], 0)
    assert await commit_results(baton, organization) == recorded


async def test_a_pushed_commit_is_nobodys_work_in_the_standup_and_the_project_report(
    baton: Any, application: Running, organization: Organization, issue: Any
) -> None:
    """Ben pushes a commit no hook recorded: its result keeps Ben as the member who brought it to baton, but the
    standup lists it in an entry with no member, never in Ben's card or in Ben's own standup, and the project report
    does not count Ben in its team for it. The commits Ben's hook saw him make outside any session, with no author
    baton knows, stay Ben's work: an empty commit on top of it, a first commit that changes a path, and an empty first
    commit, which has every field a pushed commit has and is still no pushed commit."""
    ben = await add_member(baton, organization, "Ben")
    token = await issue(organization, member=ben)
    since = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)).isoformat()
    unseen = secrets.token_hex(20)
    push = {"remote_ref": "refs/heads/main", "commits": [unseen]}
    await post(application, token, git_event(organization, "push.intent", "git-push-ben", push=push))
    assert await application.bean(PushedCommitRecorder).record() == 1
    empty, first, root = secrets.token_hex(20), secrets.token_hex(20), secrets.token_hex(20)
    for sha, parents, paths in ((empty, [unseen], []), (first, [], None), (root, [], [])):
        made = git_event(organization, "commit.done", f"git-done-{sha}", commit={"sha": sha, "parents": parents})
        await post(application, token, made if paths is None else {**made, "paths": paths})
    async with baton.transaction("baton_app", organization.id) as connection:
        ids = {row["commit_sha"]: row["id"] for row in await connection.fetch("SELECT commit_sha, id FROM results")}
    result, hooked = encode("res", ids[unseen]), [encode("res", ids[sha]) for sha in (empty, first, root)]
    project = encode("prj", organization.project_id)
    async with http(token) as rest:
        recorded = await rest.get(f"{application.url}/v1/results/{result}")
        standup = await rest.get(f"{application.url}/v1/reports/standup", params={"since": since, "project": project})
        own = await rest.get(
            f"{application.url}/v1/reports/standup",
            params={"since": since, "project": project, "member": encode("mbr", ben.member_id)},
        )
        report = await rest.get(f"{application.url}/v1/reports/project", params={"project": project, "days": 1})
        moment = own.headers["Baton-Journal-Position"]  # Ben's own standup as of a past moment reads the same
        then = await rest.get(
            f"{application.url}/v1/reports/standup",
            params={"since": since, "project": project, "member": encode("mbr", ben.member_id), "as_of": moment},
        )
    for answer in (recorded, standup, own, report, then):
        assert answer.status_code == 200, answer.text
    entries = standup.json()["entries"]
    listing = [entry["member"] for entry in entries if result in entry["results"]]
    in_own = [ref for answer in (own, then) for entry in answer.json()["entries"] for ref in entry["results"]]
    ben_made = [(entry["member"] or {}).get("id") for ref in hooked for entry in entries if ref in entry["results"]]
    team = [person["id"] for person in report.json()["team"]]
    assert recorded.json()["attribution"]["member"]["id"] == encode("mbr", ben.member_id)
    assert (listing, sorted(in_own)) == ([None], sorted(hooked * 2))
    assert ben_made == [encode("mbr", ben.member_id)] * 3
    assert encode("mbr", ben.member_id) not in team


async def test_a_first_push_of_5000_commits_leaves_the_pushers_own_work_in_their_standup(
    baton: Any, application: Running, organization: Organization, issue: Any
) -> None:
    """A member's standup reads at most 5,000 results: Ben's hook records a commit, then Ben's first push brings 5,000
    commits no hook saw, newer than it. They are nobody's work, so they are left out before that cap, and Ben's own
    standup still lists the commit he made."""
    ben = await add_member(baton, organization, "Ben")
    token = await issue(organization, member=ben)
    since = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)).isoformat()
    made = secrets.token_hex(20)
    done = git_event(organization, "commit.done", "git-done-made", commit={"sha": made, "parents": []})
    await post(application, token, done)
    push = {"remote_ref": "refs/heads/main", "commits": [secrets.token_hex(20) for _ in range(5_000)]}
    await post(application, token, git_event(organization, "push.intent", "git-push-first-5000", push=push))
    recorder, recorded = application.bean(PushedCommitRecorder), 0
    while taken := await recorder.record():
        recorded += taken
    async with baton.transaction("baton_app", organization.id) as connection:
        made_id = await connection.fetchval("SELECT id FROM results WHERE commit_sha = $1", made)
    member, project = encode("mbr", ben.member_id), encode("prj", organization.project_id)
    async with http(token) as rest:
        own = await rest.get(
            f"{application.url}/v1/reports/standup", params={"since": since, "project": project, "member": member}
        )
    assert own.status_code == 200, own.text
    listed = [ref for entry in own.json()["entries"] for ref in entry["results"]]
    assert (recorded, listed) == (5_000, [encode("res", made_id)])


async def test_a_push_sent_with_a_session_token_records_commits_of_no_session(
    baton: Any, application: Running, organization: Organization, issue: Any, start_session: Callable[..., Any]
) -> None:
    """A cloud session's git hooks send its session token first: the commits its push brings are still nobody's
    session's work. The result has no session, the standup lists it under no member, and the project report's
    journal coverage counts it as a commit without a session."""
    person = await issue(organization)
    agent = await issue(organization, kind=TokenKind.SESSION, session_id=await start_session(person, organization))
    since = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)).isoformat()
    unseen = secrets.token_hex(20)
    push = {"remote_ref": "refs/heads/main", "commits": [unseen]}
    await post(application, agent, git_event(organization, "push.intent", "git-push-session", push=push))
    assert await application.bean(PushedCommitRecorder).record() == 1
    async with baton.transaction("baton_app", organization.id) as connection:
        row = await connection.fetchrow("SELECT id, session_id FROM results WHERE commit_sha = $1", unseen)
    result, project = encode("res", row["id"]), encode("prj", organization.project_id)
    async with http(person) as rest:
        standup = await rest.get(f"{application.url}/v1/reports/standup", params={"since": since, "project": project})
        report = await rest.get(f"{application.url}/v1/reports/project", params={"project": project, "days": 1})
    for answer in (standup, report):
        assert answer.status_code == 200, answer.text
    listing = [entry["member"] for entry in standup.json()["entries"] if result in entry["results"]]
    coverage = report.json()["journal_coverage"]
    assert (row["session_id"], listing, coverage["commits"], coverage["with_session"]) == (None, [None], 1, 0)


async def test_a_commit_of_no_session_sent_with_a_session_token_has_no_session_in_a_source_split_by_prefixes(
    baton: Any, application: Running, organization: Organization, issue: Any, start_session: Callable[..., Any]
) -> None:
    """The source binds only its ``reports`` folder to the project, so a commit no session made is recorded once per
    covering project, with no session: the session token that sent it does not make it that session's commit."""
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE source_bindings SET path_prefix = 'reports', prefix_range = '[reports/,reports0)' "
            "WHERE source_id = $1",
            organization.source_id,
        )
    person = await issue(organization)
    agent = await issue(organization, kind=TokenKind.SESSION, session_id=await start_session(person, organization))
    made = secrets.token_hex(20)
    done = git_event(organization, "commit.done", "git-done-split", commit={"sha": made, "parents": []})
    await post(application, agent, done)
    assert (await commit_results(baton, organization))[made] == [(None, "none", None), ("entry",)]
