"""An agent is one host for one person on one device or connector (R46.9, D528), through the running server on
PostgreSQL 17: parallel sessions of Claude Code on ana-mbp are one agent, ``listAgents`` names its device, and a new
label renames the agent, whose next session on the device keeps its id (AC-436, EC-150).

The same host on a second device is a second agent once the label key is gone with the split of agents by device
(D559, D624); this server finds and inserts agents by device and never names that key.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.application.devices import DeviceService
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import http
from packages.server.tests.web.support import schema_named, validate

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization = served.port, served.application, served.organization
issue, start_session = served.issue, served.start_session


async def agents_of_sessions(baton: Any, organization: Organization, *session_ids: uuid.UUID) -> set[uuid.UUID]:
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT agent_id FROM baton.sessions WHERE org_id = $1 AND id = ANY($2::uuid[])",
            organization.id,
            list(session_ids),
        )
    return {row["agent_id"] for row in rows}


async def listed_agents(application: Running, token: str, organization: Organization) -> list[dict[str, Any]]:
    async with http(token) as client:
        read = await client.get(
            f"{application.url}/v1/agents", params={"member": encode("mbr", organization.member_id)}
        )
    assert read.status_code == 200, read.text
    validate(read.json(), schema_named("AgentPage"))
    return [agent for agent in read.json()["items"] if agent["host_kind"] == "claude-code"]


async def test_parallel_sessions_on_one_device_are_one_agent_named_with_its_device(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    token = await issue(organization)

    first = await start_session(token, organization)
    second = await start_session(token, organization)

    assert await agents_of_sessions(baton, organization, first, second) == {organization.agent_id}
    (agent,) = await listed_agents(application, token, organization)
    assert agent["id"] == encode("agt", organization.agent_id)
    assert agent["device"] == {
        "id": encode("dev", organization.device_id),
        "name": "ana-mbp",
        "kind": "local",
        "platform": "macos",
    }


async def test_a_new_label_renames_the_agent_and_its_next_session_on_the_device_keeps_it(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    token = await issue(organization)
    before = await start_session(token, organization)
    lea = await application.bean(Authenticator).authenticate_bearer(token, "req-agents-by-device")
    devices = application.bean(DeviceService)
    await application.in_unit(
        organization.id,
        organization.member_id,
        lambda: devices.update_agent(
            lea, organization.agent_id, based_on=1, label="Ledger Claude", capabilities=None, surfaces=None
        ),
    )

    after = await start_session(token, organization)

    assert await agents_of_sessions(baton, organization, before, after) == {organization.agent_id}
    (agent,) = await listed_agents(application, token, organization)
    assert (agent["id"], agent["label"], agent["version"]) == (encode("agt", organization.agent_id), "Ledger Claude", 2)


async def test_a_seat_whose_agent_has_no_device_yet_still_starts_its_sessions(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
) -> None:
    """Ana's Codex agent from before agents named a device: her next Codex session on ana-mbp starts, under one of her
    Codex agents, and a second one runs under the same agent (until the split by device gives it its device, D559)."""
    legacy = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.agents (org_id, id, member_id, host_kind) VALUES ($1, $2, $3, 'codex')",
            organization.id,
            legacy,
            organization.member_id,
        )
    token = await issue(organization)
    ana = await application.bean(Authenticator).authenticate_bearer(token, "req-agents-by-device")
    sessions = application.bean(SessionService)

    async def codex() -> uuid.UUID:
        request = SessionStartRequest(host_kind="codex", host_session_id=uuid.uuid4().hex, branch="main")
        started = await application.in_unit(
            organization.id, organization.member_id, lambda: sessions.start(ana, request)
        )
        return started.session.id

    first, second = await codex(), await codex()

    (agent,) = await agents_of_sessions(baton, organization, first, second)
    async with baton.transaction("baton_app", organization.id) as connection:
        owner, host_kind = await connection.fetchrow(
            "SELECT member_id, host_kind FROM baton.agents WHERE org_id = $1 AND id = $2", organization.id, agent
        )
    assert (owner, host_kind) == (organization.member_id, "codex")
