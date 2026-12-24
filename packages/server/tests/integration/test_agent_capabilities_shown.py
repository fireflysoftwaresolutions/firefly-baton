"""An agent's capabilities are recorded and shown (R46.1, R46.4), through the whole served application on PostgreSQL
17: Ana sets her Codex agent's capabilities from the console; the journal records the change with her, and the team
view lists the agent, which ran a session in the team's project, with those capabilities and its surfaces."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_console_claim_release import console_headers
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
    start_session,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

SURFACES = ["Codex CLI", "Codex cloud"]


async def codex_agent(baton: Any, org: Organization) -> uuid.UUID:
    async with baton.transaction("baton_app", org.id) as connection:
        return await connection.fetchval(
            "SELECT id FROM agents WHERE org_id = $1 AND member_id = $2 AND host_kind = 'codex'", org.id, org.member_id
        )


async def journal_count(baton: Any, org: Organization, agent: uuid.UUID) -> int:
    async with baton.transaction("baton_app", org.id) as connection:
        return int(
            await connection.fetchval(
                "SELECT count(*) FROM journal_entries WHERE org_id = $1 AND subject_id = $2", org.id, str(agent)
            )
        )


async def test_ana_sets_her_codex_agents_capabilities_and_the_team_view_shows_them_with_its_surfaces(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-246 (in part: the console's team page words): Ana's Codex agent ran a session in the team's project.
    She sets its capabilities to code and review in the console: the journal records agent.capabilities_changed
    attributed to Ana, and the team view answers the agent with "code, review" and its surfaces."""
    async with baton.transaction("baton_app", organization.id) as connection:  # Ana is a member of the team
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member') "
            "ON CONFLICT DO NOTHING",
            organization.id,
            organization.team_id,
            organization.member_id,
        )
    device = await issue(organization)
    await start_session(device, organization, host_kind="codex", project_id=organization.project_id)
    agent = await codex_agent(baton, organization)
    console = await console_headers(application, organization)
    async with httpx.AsyncClient(base_url=application.url, headers=console, timeout=30) as ana:
        path = f"/v1/agents/{encode('agt', agent)}"

        async def change(body: dict[str, Any]) -> dict[str, Any]:
            listed = (await ana.get("/v1/agents", params={"member": encode("mbr", organization.member_id)})).json()
            [current] = [one for one in listed["items"] if one["id"] == encode("agt", agent)]
            answer = await ana.patch(
                path, json=body, headers={"Idempotency-Key": uuid.uuid4().hex, "If-Match": f'"{current["version"]}"'}
            )
            assert answer.status_code == 200, answer.text
            return answer.json()

        await change({"surfaces": SURFACES})  # the agent's surfaces, set before
        marks = await journal_count(baton, organization, agent)
        await change({"capabilities": ["code", "review"]})
        view = await ana.get("/v1/reports/team", params={"team": encode("team", organization.team_id)})
    assert view.status_code == 200, view.text

    async with baton.transaction("baton_app", organization.id) as connection:
        entries = await connection.fetch(
            "SELECT type, member_id, payload FROM journal_entries WHERE org_id = $1 AND subject_id = $2 "
            "ORDER BY recorded_at, seq OFFSET $3",
            organization.id,
            str(agent),
            marks,
        )
    assert [(row["type"], row["member_id"]) for row in entries] == [
        ("agent.capabilities_changed", organization.member_id)
    ], "the change is journaled, and it is Ana's"
    payload = entries[0]["payload"]
    assert ["code", "review"] in (json.loads(payload) if isinstance(payload, str) else payload).values()

    [row] = [row for row in view.json()["rows"] if row["member"]["id"] == encode("mbr", organization.member_id)]
    [shown] = [one["agent"] for one in row["agents"] if one["agent"]["id"] == encode("agt", agent)]
    assert shown["capabilities"] == ["code", "review"]
    assert shown["surfaces"] == SURFACES
    assert shown["host_kind"] == "codex"
