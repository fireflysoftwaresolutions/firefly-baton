"""Only the person grants and revokes a delegation and revokes the member's other tokens, through the running server
on PostgreSQL 17 (ADR 0024, ADR 0047, C-BE-07).

Ana's organization has API tokens on and a service account, "Reporting", that a quarterly reporting program uses. A
prompt-injected agent holding one of Ana's credentials (the session token of her Claude Code session, her Claude
connector token, or a delegated token Reporting already holds) tries to give Reporting a 30-day reach as Ana, to
end her delegation, or to end her device token: each is refused ``person-required`` and changes nothing. Ana's device
CLI does each only after she confirms that exact request in the console; a logout still ends the calling token at
once, and her admin token acts as before.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.identity.application.confirmations import PersonConfirmationService
from baton_server.identity.application.ports import TokenStore
from baton_server.identity.domain.tokens import TokenKind, generate_token, hash_token, new_token
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import ALL_SCOPES, Scope
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_closed_work_take_requests import Served, keyed
from packages.server.tests.integration.test_confirmation_page_and_limit import console_of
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

CONFIRMATION = "X-Baton-Confirmation"
AGENT_HELD = ("session", "connector", "delegated")


class Ana:
    """Ana's organization with API tokens and Claude connectors on, the service account Reporting, and a live
    delegation of Ana's to it with the delegated token it obtained."""

    def __init__(self, application: Running, org: Organization, baton: Any, issue: Callable[..., Any]) -> None:
        self.application, self.org, self.baton, self.issue = application, org, baton, issue
        self.account = uuid.uuid4()
        self.delegation = uuid.uuid4()

    async def set_up(self) -> None:
        async with self.baton.transaction("baton_app", self.org.id) as connection:
            await connection.execute(
                "UPDATE organizations SET surface_api_tokens = true, surface_claude_connectors = true WHERE id = $1",
                self.org.id,
            )
            await connection.execute(
                "INSERT INTO service_accounts (org_id, id, name, created_by) VALUES ($1, $2, 'Reporting', $3)",
                self.org.id,
                self.account,
                self.org.member_id,
            )
        await self.add_delegation(self.delegation)

    async def add_delegation(self, delegation: uuid.UUID) -> None:
        async with self.baton.transaction("baton_app", self.org.id) as connection:
            await connection.execute(
                "INSERT INTO delegations (org_id, id, member_id, service_account_id, scopes, project_ids, expires_at) "
                "VALUES ($1, $2, $3, $4, ARRAY['read'], ARRAY[$5::uuid], now() + interval '1 day')",
                self.org.id,
                delegation,
                self.org.member_id,
                self.account,
                self.org.project_id,
            )

    async def delegated_token(self) -> str:
        """The token Reporting obtained through Ana's delegation: it acts as Ana."""
        secret = generate_token(TokenKind.DELEGATED)
        store, clock = self.application.bean(TokenStore), self.application.bean(DatabaseClock)

        async def add() -> None:
            token = new_token(
                org_id=self.org.id,
                token_id=uuid7(),
                secret=secret,
                scopes=frozenset({Scope.READ}),
                now=await clock.now(),
                subject_member_id=self.org.member_id,
                actor_service_account_id=self.account,
                delegation_id=self.delegation,
                project_ids=frozenset({self.org.project_id}),
            )
            await store.add(token)

        await self.application.in_unit(self.org.id, None, add)
        return secret.plaintext

    async def credential(self, kind: str, device: str, start: Callable[..., Any]) -> str:
        """One of Ana's credentials an agent holds."""
        if kind == "session":
            return await self.issue(self.org, kind=TokenKind.SESSION, session_id=await start(device, self.org))
        if kind == "connector":
            return await self.issue(self.org, kind=TokenKind.CONNECTOR, scopes=frozenset({Scope.READ, Scope.WORK}))
        return await self.delegated_token()

    async def token_id(self, secret: str) -> uuid.UUID:
        """The id of the token whose secret is ``secret``: baton stores only its SHA-256."""
        found = await self.scalar("SELECT id FROM tokens WHERE org_id = $1 AND token_hash = $2", hash_token(secret))
        assert found is not None
        return found

    async def scalar(self, query: str, *values: Any) -> Any:
        async with self.baton.transaction("baton_app", self.org.id) as connection:
            return await connection.fetchval(query, self.org.id, *values)

    async def delegations_to_reporting(self) -> int:
        return await self.scalar(
            "SELECT count(*) FROM delegations WHERE org_id = $1 AND service_account_id = $2", self.account
        )

    async def revoked_at(self, table: str, row: uuid.UUID) -> Any:
        return await self.scalar(f"SELECT revoked_at FROM {table} WHERE org_id = $1 AND id = $2", row)  # noqa: S608 - a fixed table name

    async def entries(self, kind: str) -> int:
        return await self.scalar("SELECT count(*) FROM journal_entries WHERE org_id = $1 AND type = $2", kind)

    async def confirmed(self, token: str, url: str, operation: str, body: dict[str, Any] | None, status: int) -> Any:
        """The device CLI's write: refused for a person confirmation first, then approved by Ana in her console and
        sent again with the same body and that confirmation."""
        async with http(token) as client:
            first = Served(await client.post(url, json=body, headers=keyed()))
            asked = answer(first, operation, 403)
            assert asked["slug"] == "person-confirmation-required", asked
            pcf = asked["confirmation"]["id"]
            service, ana_console = (
                self.application.bean(PersonConfirmationService),
                console_of(self.org, self.org.member_id),
            )
            await self.application.in_unit(
                self.org.id, self.org.member_id, lambda: service.approve(ana_console, decode(pcf, "pcf"))
            )
            again = Served(await client.post(url, json=body, headers={**keyed(), CONFIRMATION: pcf}))
        return answer(again, operation, status)


def grant_body(org: Organization, account: uuid.UUID) -> dict[str, Any]:
    return {
        "service_account": encode("sva", account),
        "scopes": ["read"],
        "projects": [encode("prj", org.project_id)],
        "expires_in_days": 30,
    }


@pytest.mark.parametrize("kind", AGENT_HELD)
async def test_a_credential_an_agent_holds_grants_no_delegation_of_its_member(
    kind: str,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    """createDelegation from a session, connector or delegated token answers 403 and stores nothing."""
    ana = Ana(application, organization, baton, issue)
    await ana.set_up()
    agent = await ana.credential(kind, await issue(organization), start_session)

    async with http(agent) as client:
        refused = await client.post(
            f"{application.url}/v1/delegations", json=grant_body(organization, ana.account), headers=keyed()
        )

    problem = answer(Served(refused), "createDelegation", 403)
    assert problem["slug"] == ("forbidden" if kind == "delegated" else "person-required")
    assert await ana.delegations_to_reporting() == 1  # only the one set up
    assert await ana.entries("delegation.granted") == 0


async def test_the_device_cli_grants_a_delegation_only_with_its_persons_confirmation(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """createDelegation with Ana's device token waits for her confirmation, then grants Reporting 30 days."""
    ana = Ana(application, organization, baton, issue)
    await ana.set_up()

    granted = await ana.confirmed(
        await issue(organization),
        f"{application.url}/v1/delegations",
        "createDelegation",
        grant_body(organization, ana.account),
        201,
    )

    assert granted["service_account"] == encode("sva", ana.account)
    assert await ana.delegations_to_reporting() == 2
    assert await ana.entries("delegation.granted") == 1


@pytest.mark.parametrize("kind", AGENT_HELD)
async def test_a_credential_an_agent_holds_revokes_no_delegation_of_its_member(
    kind: str,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    """revokeDelegation from a session, connector or delegated token answers 403 person-required and the
    delegation stays live."""
    ana = Ana(application, organization, baton, issue)
    await ana.set_up()
    agent = await ana.credential(kind, await issue(organization), start_session)

    async with http(agent) as client:
        refused = await client.post(
            f"{application.url}/v1/delegations/{encode('dlg', ana.delegation)}:revoke", headers=keyed()
        )

    assert answer(Served(refused), "revokeDelegation", 403)["slug"] == "person-required"
    assert await ana.revoked_at("delegations", ana.delegation) is None
    assert await ana.entries("delegation.revoked") == 0


async def test_the_device_cli_revokes_a_delegation_with_its_persons_confirmation_and_the_admin_token_at_once(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """revokeDelegation with Ana's device token waits for her confirmation; with her admin token it needs none."""
    ana = Ana(application, organization, baton, issue)
    await ana.set_up()
    second = uuid.uuid4()
    await ana.add_delegation(second)
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=ALL_SCOPES)

    by_device = await ana.confirmed(
        await issue(organization),
        f"{application.url}/v1/delegations/{encode('dlg', ana.delegation)}:revoke",
        "revokeDelegation",
        None,
        200,
    )
    async with http(admin) as client:
        by_admin = await client.post(
            f"{application.url}/v1/delegations/{encode('dlg', second)}:revoke", headers=keyed()
        )

    assert by_device["revoked_at"] is not None
    assert answer(Served(by_admin), "revokeDelegation", 200)["revoked_at"] is not None
    assert await ana.revoked_at("delegations", ana.delegation) is not None
    assert await ana.revoked_at("delegations", second) is not None


@pytest.mark.parametrize("kind", AGENT_HELD)
async def test_a_credential_an_agent_holds_revokes_none_of_its_members_other_tokens(
    kind: str,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    """revokeToken of Ana's device token from a session, connector or delegated token answers 403 person-required
    and the device token keeps working."""
    ana = Ana(application, organization, baton, issue)
    await ana.set_up()
    device = await issue(organization)
    agent = await ana.credential(kind, device, start_session)
    device_id = await ana.token_id(device)

    async with http(agent) as client:
        refused = await client.post(
            f"{application.url}/v1/tokens/{encode('tok', device_id)}:revoke",
            json={"reason": "Ending the laptop's sign-in"},
            headers=keyed(),
        )

    assert answer(Served(refused), "revokeToken", 403)["slug"] == "person-required"
    assert await ana.revoked_at("tokens", device_id) is None
    async with http(device) as client:
        assert (await client.get(f"{application.url}/v1/me")).status_code == 200


@pytest.mark.parametrize("kind", ["device", *AGENT_HELD])
async def test_a_logout_revokes_the_calling_token_at_once_whoever_holds_it(
    kind: str,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    """revokeToken of the calling token itself needs no person confirmation from any credential."""
    ana = Ana(application, organization, baton, issue)
    await ana.set_up()
    device = await issue(organization)
    caller = device if kind == "device" else await ana.credential(kind, device, start_session)
    caller_id = await ana.token_id(caller)

    async with http(caller) as client:
        logged_out = await client.post(
            f"{application.url}/v1/tokens/{encode('tok', caller_id)}:revoke",
            json={"reason": "Signing out of this one"},
            headers=keyed(),
        )

    assert answer(Served(logged_out), "revokeToken", 200)["revoked_at"] is not None
    assert await ana.revoked_at("tokens", caller_id) is not None


async def test_the_device_cli_revokes_another_of_its_members_tokens_with_her_confirmation(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    """revokeToken of Ana's session token with her device token waits for her confirmation, then revokes it."""
    ana = Ana(application, organization, baton, issue)
    await ana.set_up()
    device = await issue(organization)
    session = await ana.credential("session", device, start_session)
    session_id = await ana.token_id(session)

    revoked = await ana.confirmed(
        device,
        f"{application.url}/v1/tokens/{encode('tok', session_id)}:revoke",
        "revokeToken",
        {"reason": "That session is not mine to keep"},
        200,
    )

    assert revoked["revoked_at"] is not None
    assert await ana.revoked_at("tokens", session_id) is not None
