"""A session of another project never stands for a run's step on the live board (R16.24, R54.12, D531): the
snapshot ``baton_board`` sends and ``baton_who``'s rows name a step only for a session of the run's own project.

The work is EU fee launch's market study: Ben runs its first step, and his only session is then in Fee pricing study.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import connected
from packages.server.tests.mcp.test_live_board_snapshot import VERSION, board_of, call, join_team
from packages.server.tests.mcp.test_playbook_runs import body, frame_of, key_of, market_study, session_in

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def fee_pricing_study(baton: Any, org: Organization) -> str:
    """A second project of the organization's team, which Ana and Ben both see; answers its key."""
    key = f"{org.slug}/fee-pricing"
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id, visibility) "
            "VALUES ($1, $2, $3, 'Fee pricing study', $4, 'team')",
            org.id,
            uuid.uuid4(),
            key,
            org.team_id,
        )
    return key


async def move_session(baton: Any, org: Organization, session: str, key: str) -> None:
    """The session now works in the project of ``key``; the step it started still records it."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE sessions SET project_id = (SELECT id FROM projects WHERE org_id = $1 AND key = $2) "
            "WHERE org_id = $1 AND id = $3",
            org.id,
            key,
            decode(session, "ses"),
        )


async def test_a_session_in_another_project_is_named_on_neither_board_for_the_runs_step(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-431 (in part: the server's live board snapshot and who rows): A session of another project never stands for
    this project's step.

    Ben's session starts the first step of EU fee launch's market study, then works in Fee pricing study, where it is
    his only session. Ana reads both boards: in EU fee launch no session is named for the step and Ben's session is
    not listed; in Fee pricing study his session is listed with no step; and the run still gives the step to Ben."""
    await join_team(baton, organization)
    ben = await add_member(baton, organization, "Ben")
    bens, ana = await issue(organization, member=ben), await issue(organization)
    fee_pricing = await fee_pricing_study(baton, organization)
    async with connected(application.url, bens, VERSION) as client:
        session = await session_in(client, organization)
        run = await market_study(client, organization, session)
        step = frame_of(run)
        body(
            await client.call_tool(
                "baton_step", {"session": session, "run": run["id"], "step": step["id"], "action": "start"}
            )
        )
    await move_session(baton, organization, session, fee_pricing)

    launch_board = await board_of(application, ana, {"project": key_of(organization)})
    pricing_board = await board_of(application, ana, {"project": fee_pricing})
    launch_who = await call(application, ana, "baton_who", {"project": key_of(organization)})
    pricing_who = await call(application, ana, "baton_who", {"project": fee_pricing})
    async with connected(application.url, ana, VERSION) as client:
        read = body(await client.call_tool("baton_run", {"run": run["id"]}))

    assert session not in {listed["id"] for listed in launch_board["sessions"]}
    assert launch_board["run_steps"] == {}
    assert [row["run_step"] for row in launch_who["sessions"] if row["session"]["id"] == session] == []
    assert session in {listed["id"] for listed in pricing_board["sessions"]}
    assert pricing_board["run_steps"] == {}
    assert [row["run_step"] for row in pricing_who["sessions"] if row["session"]["id"] == session] == [None]
    (running,) = [found for found in read["steps"] if found["id"] == step["id"]]
    assert running["state"] == "running"
    assert running["assignee"]["member"]["display_name"] == "Ben"
