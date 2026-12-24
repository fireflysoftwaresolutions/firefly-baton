"""Identity's access reads as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51): agents,
devices, tokens, delegations and service accounts, each as they were at a journal position, with the position and its
commit time in the headers; a device registered after the moment answers 404 with the moment.

The example is Ana's research setup: after the moment read, she renames her laptop, adds a desktop with a Codex agent
on it and a token for it, and an admin adds a pricing bot she delegates a project to.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def after_the_moment(baton: Any, org: Organization) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Ana's laptop renamed, a desktop with a Codex agent, and a pricing bot with a delegation: written as the server
    writes them; the desktop's, the bot's and the delegation's ids."""
    desktop, agent, bot, delegation = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE devices SET name = 'ana-laptop' WHERE org_id = $1 AND id = $2", org.id, org.device_id
        )
        await connection.execute(
            "INSERT INTO devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', 'ana-desktop', 'linux')",
            org.id,
            desktop,
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO agents (org_id, id, member_id, host_kind, device_id) VALUES ($1, $2, $3, 'codex', $4)",
            org.id,
            agent,
            org.member_id,
            desktop,
        )
        await connection.execute(
            "INSERT INTO service_accounts (org_id, id, name, created_by) VALUES ($1, $2, 'Pricing bot', $3)",
            org.id,
            bot,
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO delegations (org_id, id, member_id, service_account_id, scopes, project_ids, expires_at) "
            "VALUES ($1, $2, $3, $4, ARRAY['read'], ARRAY[$5::uuid], now() + interval '1 day')",
            org.id,
            delegation,
            org.member_id,
            bot,
            org.project_id,
        )
    return desktop, bot, delegation


async def test_agents_devices_tokens_delegations_and_service_accounts_read_as_they_were(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=frozenset(Scope))
    url = application.url
    async with http(admin) as rest:
        moment = (await rest.get(f"{url}/v1/devices")).headers["Baton-Journal-Position"]
        desktop, bot, delegation = await after_the_moment(baton, organization)
        await issue(organization, member=Member(organization.member_id, desktop, organization.agent_id))
        reads = {
            "agents": f"{url}/v1/agents",
            "devices": f"{url}/v1/devices",
            "tokens": f"{url}/v1/tokens",
            "delegations": f"{url}/v1/delegations",
            "service accounts": f"{url}/v1/service-accounts",
        }
        now = {name: await rest.get(path) for name, path in reads.items()}
        then = {name: await rest.get(path, params={"as_of": moment}) for name, path in reads.items()}
        laptop = f"{url}/v1/devices/{encode('dev', organization.device_id)}"
        laptop_then = await rest.get(laptop, params={"as_of": moment})
        desktop_then = await rest.get(f"{url}/v1/devices/{encode('dev', desktop)}", params={"as_of": moment})
    assert {name: answer.status_code for name, answer in then.items()} == dict.fromkeys(reads, 200), then
    assert {name: answer.headers["Baton-Journal-Position"] for name, answer in then.items()} == dict.fromkeys(
        reads, moment
    )
    assert all(answer.headers.get("Baton-As-Of") for answer in then.values())

    def ids(answer: Any) -> list[str]:
        return [row["id"] for row in answer.json()["items"]]

    assert encode("dev", desktop) in ids(now["devices"])
    assert encode("dev", desktop) not in ids(then["devices"])
    assert len(ids(now["agents"])) == len(ids(then["agents"])) + 1
    assert len(ids(now["tokens"])) == len(ids(then["tokens"])) + 1
    assert (encode("dlg", delegation) in ids(now["delegations"]), ids(then["delegations"])) == (True, [])
    assert (encode("sva", bot) in ids(now["service accounts"]), ids(then["service accounts"])) == (True, [])
    assert laptop_then.status_code == 200, laptop_then.text
    assert laptop_then.json()["name"] == "ana-mbp"
    assert laptop_then.headers["Baton-Journal-Position"] == moment
    assert desktop_then.status_code == 404, desktop_then.text
    assert "did_not_exist_as_of" in desktop_then.json()
