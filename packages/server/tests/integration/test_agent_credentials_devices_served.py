"""Only the person revokes another of the member's devices, through the running server on PostgreSQL 17 (ADR 0024,
ADR 0047, C-BE-07).

Ana works on two machines: the laptop her agents' credentials are bound to, and a desktop at the office. A
prompt-injected agent holding one of her credentials (the session token of her Claude Code session, her Claude
connector token, or the delegated token of the quarterly reporting program) tries to revoke the desktop, which would
end every token it holds and lock her out of it until she approves it again: each is refused ``person-required`` and
the desktop keeps working. The same agent cannot revoke the laptop it is bound to either, which would end her device
token and her other sessions there. Her laptop's device CLI revokes the desktop only after she confirms that exact
request in the console, and the laptop itself at once, as a logout; and her admin token revokes a device at once,
hers or another member's.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.principal import ALL_SCOPES
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_agent_credentials_delegations_served import AGENT_HELD, Ana
from packages.server.tests.integration.test_closed_work_take_requests import Served, keyed
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import http
from packages.server.tests.web.support import answer

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization, issue, start_session = (
    served.port,
    served.application,
    served.organization,
    served.issue,
    served.start_session,
)


async def add_desktop(baton: Any, org: Organization) -> uuid.UUID:
    """Ana's second machine, a desktop at the office, which none of her agents' credentials is bound to."""
    desktop = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', 'ana-desktop', 'linux')",
            org.id,
            desktop,
            org.member_id,
        )
    return desktop


async def desktop_token(issue: Callable[..., Any], org: Organization, desktop: uuid.UUID) -> str:
    """The device token the desktop signed in with."""
    return await issue(org, member=served.Member(org.member_id, desktop, org.agent_id))


def revoke_url(application: Running, device: uuid.UUID) -> str:
    return f"{application.url}/v1/devices/{encode('dev', device)}:revoke"


async def status_of(ana: Ana, device: uuid.UUID) -> str:
    return await ana.scalar("SELECT status FROM devices WHERE org_id = $1 AND id = $2", device)


async def signs_in(application: Running, token: str) -> int:
    async with http(token) as client:
        return (await client.get(f"{application.url}/v1/me")).status_code


@pytest.mark.parametrize("kind", AGENT_HELD)
async def test_a_credential_an_agent_holds_revokes_none_of_its_members_other_devices(
    kind: str,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    """revokeDevice of Ana's desktop from a session, connector or delegated token answers 403 person-required, names
    the console page, and the desktop and its device token keep working."""
    ana = Ana(application, organization, baton, issue)
    await ana.set_up()
    desktop = await add_desktop(baton, organization)
    on_desktop = await desktop_token(issue, organization, desktop)
    agent = await ana.credential(kind, await issue(organization), start_session)

    async with http(agent) as client:
        refused = await client.post(
            revoke_url(application, desktop), json={"lost": True, "reason": "Left it on a train"}, headers=keyed()
        )

    problem = answer(Served(refused), "revokeDevice", 403)
    assert problem["slug"] == "person-required"
    assert problem["how"] == {"console_path": "/my-agents"}
    assert await status_of(ana, desktop) == "active"
    assert await ana.entries("device.revoked") == 0
    assert await signs_in(application, on_desktop) == 200


async def test_the_device_cli_revokes_another_of_its_members_devices_only_with_her_confirmation(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """revokeDevice of the desktop with Ana's laptop device token waits for her confirmation, then revokes the
    desktop and its token."""
    ana = Ana(application, organization, baton, issue)
    await ana.set_up()
    desktop = await add_desktop(baton, organization)
    on_desktop = await desktop_token(issue, organization, desktop)

    revoked = await ana.confirmed(
        await issue(organization),
        revoke_url(application, desktop),
        "revokeDevice",
        {"lost": True, "reason": "Left it on a train"},
        200,
    )

    assert revoked["status"] == "lost"
    assert await status_of(ana, desktop) == "lost"
    assert await ana.entries("device.revoked") == 1
    assert await ana.revoked_at("tokens", await ana.token_id(on_desktop)) is not None


@pytest.mark.parametrize("kind", ["session", "connector"])
async def test_a_credential_an_agent_holds_revokes_not_even_the_laptop_it_is_bound_to(
    kind: str,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    """revokeDevice of the laptop a session or connector token is bound to answers 403 person-required: revoking it
    would end Ana's device token and her other sessions there, so the laptop and its device token keep working."""
    ana = Ana(application, organization, baton, issue)
    await ana.set_up()
    device = await issue(organization)
    agent = await ana.credential(kind, device, start_session)

    async with http(agent) as client:
        refused = await client.post(
            revoke_url(application, organization.device_id), json={"reason": "Signing this laptop out"}, headers=keyed()
        )

    problem = answer(Served(refused), "revokeDevice", 403)
    assert problem["slug"] == "person-required"
    assert await status_of(ana, organization.device_id) == "active"
    assert await ana.revoked_at("tokens", await ana.token_id(device)) is None


async def test_the_device_token_revokes_the_laptop_it_is_bound_to_at_once(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """revokeDevice of the laptop with its own device token needs no person confirmation, a logout of that device."""
    ana = Ana(application, organization, baton, issue)
    await ana.set_up()
    device = await issue(organization)

    async with http(device) as client:
        signed_out = await client.post(
            revoke_url(application, organization.device_id), json={"reason": "Signing this laptop out"}, headers=keyed()
        )

    assert answer(Served(signed_out), "revokeDevice", 200)["status"] == "revoked"
    assert await status_of(ana, organization.device_id) == "revoked"
    assert await ana.revoked_at("tokens", await ana.token_id(device)) is not None


@pytest.mark.parametrize("whose", ["hers", "another member's"])
async def test_the_admin_token_revokes_a_device_at_once_hers_or_another_members(
    whose: str, application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """Ana's admin token revokes her desktop or Lea's laptop with no person confirmation (ADR 0024)."""
    ana = Ana(application, organization, baton, issue)
    await ana.set_up()
    if whose == "hers":
        device = await add_desktop(baton, organization)
    else:
        device = (await served.add_member(baton, organization, "Lea")).device_id
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=ALL_SCOPES)

    async with http(admin) as client:
        revoked = await client.post(
            revoke_url(application, device), json={"reason": "The machine was handed back"}, headers=keyed()
        )

    assert answer(Served(revoked), "revokeDevice", 200)["status"] == "revoked"
    assert await status_of(ana, device) == "revoked"
