"""A team's standup on the running server and PostgreSQL 17 reads only the team's work before its caps: the results
it reads stop at 5,000 and each project's item transitions at one page of 500, so work of people outside the team,
or nobody's work, must not fill them and leave the team's own work out.

Ben and Carl work in the project's team; Ben is also in the desk research team, whose standup the tests read, and Carl
and Ana are not. The server runs with its scheduler off, so pushed commits are recorded only when the test runs the
recorder.
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from pyfly.core import PyFlyApplication

from baton_protocol.ids import encode
from baton_server.app import BatonApplication, configuration_path, create_application
from baton_server.ledger.application.jobs import PushedCommitRecorder
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member, environment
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


async def post_git(application: Running, token: str, body: dict[str, Any]) -> None:
    key = body["client"]["idempotency_key"]
    async with http(token, **{"Idempotency-Key": key}) as rest:
        answered = await rest.post(f"{application.url}/v1/git-events", json=body)
    assert answered.status_code == 200, answered.text


async def desk_research(baton: Any, organization: Organization, member_id: uuid.UUID) -> uuid.UUID:
    """A second team of the organization, desk research, with ``member_id`` its only member."""
    team = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO teams (org_id, id, name) VALUES ($1, $2, 'Desk research')", organization.id, team
        )
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
            organization.id,
            team,
            member_id,
        )
    return team


async def team_standup(application: Running, token: str, team: uuid.UUID) -> tuple[dict[str, Any], str]:
    """The team's standup over the last hour, as JSON and as the Markdown a reader copies."""
    since = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)).isoformat()
    params = {"since": since, "team": encode("team", team)}
    async with http(token) as rest:
        standup = await rest.get(f"{application.url}/v1/reports/standup", params=params)
        markdown = await rest.get(f"{application.url}/v1/reports/standup", params={**params, "format": "markdown"})
    assert (standup.status_code, markdown.status_code) == (200, 200), (standup.text, markdown.text)
    return standup.json(), markdown.text


async def item(application: Running, token: str, organization: Organization, title: str) -> str:
    async with http(token) as rest:
        created = await rest.post(
            f"{application.url}/v1/items",
            json={"type": "task", "title": title, "project": encode("prj", organization.project_id)},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


async def transition(application: Running, token: str, human_id: str, event: str, **fields: Any) -> None:
    async with http(token) as rest:
        moved = await rest.post(
            f"{application.url}/v1/items/{human_id}/transitions",
            json={"event": event, **fields},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    assert moved.status_code == 200, moved.text


async def test_a_first_push_of_5000_commits_leaves_the_teams_own_work_in_its_standup(
    baton: Any, application: Running, organization: Organization, issue: Any
) -> None:
    """Ben's hook records a commit he made and Carl's hook one of his, then Ben's first push brings 5,000 commits no
    hook saw, newer than both. The pushed commits are nobody's work, even though Ben brought them, and Carl's is not
    the team's: the team's standup, and its Markdown, list Ben's own commit under Ben and nothing else."""
    ben, carl = await add_member(baton, organization, "Ben"), await add_member(baton, organization, "Carl")
    team = await desk_research(baton, organization, ben.member_id)
    bens, carls = [await issue(organization, member=m) for m in (ben, carl)]
    anas = await issue(organization)
    made, carls_own = secrets.token_hex(20), secrets.token_hex(20)
    for token, sha in ((bens, made), (carls, carls_own)):
        await post_git(
            application,
            token,
            git_event(organization, "commit.done", f"made-{sha}", commit={"sha": sha, "parents": []}),
        )
    push = {"remote_ref": "refs/heads/main", "commits": [secrets.token_hex(20) for _ in range(5_000)]}
    await post_git(application, bens, git_event(organization, "push.intent", "ben-first-push", push=push))
    recorder, recorded = application.bean(PushedCommitRecorder), 0
    while taken := await recorder.record():
        recorded += taken
    async with baton.transaction("baton_app", organization.id) as connection:
        made_id = await connection.fetchval("SELECT id FROM results WHERE commit_sha = $1", made)

    standup, markdown = await team_standup(application, anas, team)

    listed = [((entry["member"] or {}).get("display_name"), entry["results"]) for entry in standup["entries"]]
    assert (recorded, listed) == (5_000, [("Ben", [encode("res", made_id)])])
    headed = [line for line in markdown.splitlines() if line.startswith(("## ", "- Results"))]
    assert headed == [f"## Ben · {organization.slug}/repo", "- Results: 1"]


async def test_500_transitions_outside_the_team_leave_the_teams_started_item_in_its_standup(
    baton: Any, application: Running, organization: Organization, issue: Any
) -> None:
    """Ben starts an item, then Carl, of the project's team but not of Ben's, blocks and unblocks his own item 250
    times: 500 transitions in the project, newer than Ben's, fill a page. They are not the team's work, so the team's
    standup, and its Markdown, still list Ben's started item."""
    ben, carl = await add_member(baton, organization, "Ben"), await add_member(baton, organization, "Carl")
    team = await desk_research(baton, organization, ben.member_id)
    bens, carls = [await issue(organization, member=m) for m in (ben, carl)]
    anas = await issue(organization)
    started = await item(application, bens, organization, "Compare the regional heat pump subsidies")
    await transition(application, bens, started, "start")
    busy = await item(application, carls, organization, "Draft the survey invitation")
    await transition(application, carls, busy, "start")
    for _ in range(250):
        await transition(application, carls, busy, "block", reason="Waiting for the panel")
        await transition(application, carls, busy, "unblock")

    standup, markdown = await team_standup(application, anas, team)

    listed = [(entry["member"]["display_name"], entry["started"]) for entry in standup["entries"]]
    assert listed == [("Ben", [started])]
    assert started in markdown
