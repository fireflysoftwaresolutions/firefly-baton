"""The organization chooser reads a person's deployment provider identities (ADR 0049 decisions 3 and 4, D160),
through the whole served application on PostgreSQL 17.

Ana is a member of Acme and of Harbor Studio through the same deployment provider identity. In Acme her member still
names it in ``oidc_issuer`` and ``oidc_subject``, which stay until the contract migration; in Harbor Studio only
``member_identities`` links it, as every member once that migration has run. She moved to Acme's own provider, and
Omar, Acme's admin, unlinked her old deployment provider identity there through ``unlinkMemberIdentity``. Her next
deployment provider sign-in lists Harbor Studio only: choosing Acme anyway answers 403 ``membership-inactive`` and
opens no session there, and choosing Harbor Studio opens hers.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import httpx
import pytest

from baton_protocol.ids import encode
from baton_server.identity.adapters.persistence.sign_in import SqlIdentityProviders, SqlMemberIdentities
from baton_server.identity.application.console_login import ConsoleLoginService
from baton_server.identity.application.views import PendingSignInView
from baton_server.identity.domain.console import IdTokenClaims, LoginAttempt
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.conftest import Organization, create_organization
from packages.server.tests.integration.test_console_logout import console_sign_in
from packages.server.tests.integration.test_sign_in_repositories import identity, provider
from packages.server.tests.integration.units import in_unit
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def add_ana(baton: Any, org: Organization, issuer: str | None, subject: str | None) -> uuid.UUID:
    """Ana, an active person of ``org``; her member names her deployment provider identity unless both are None."""
    member_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, oidc_issuer, oidc_subject) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Ana', $3, $4)",
            org.id,
            member_id,
            issuer,
            subject,
        )
    return member_id


async def pending_sign_in(served: Running, issuer: str, subject: str) -> PendingSignInView:
    """What the callback holds for a deployment provider sign-in with no organization named: the pending sign-in
    and its cookie and CSRF secrets (the provider's code exchange is the one step not served here)."""
    logins, clock = served.bean(ConsoleLoginService), served.bean(DatabaseClock)

    async def hold() -> PendingSignInView:
        now = await clock.now()
        attempt = LoginAttempt.start(return_to="/board", now=now)
        claims = IdTokenClaims(
            issuer=issuer,
            subject=subject,
            audience=("baton-console",),
            authorized_party="baton-console",
            expires_at=now + dt.timedelta(minutes=5),
            issued_at=now,
            nonce=attempt.nonce,
            auth_time=now,
            email=None,
            email_verified=False,
            name="Ana",
        )
        return await logins.hold(attempt, claims)

    return await in_unit(TransactionSettings.resolver("req-chooser"), hold)


async def console_sessions_of(baton: Any, org: Organization, member_id: uuid.UUID) -> int:
    async with baton.transaction("baton_app", org.id) as connection:
        return await connection.fetchval(
            "SELECT count(*) FROM console_sessions WHERE org_id = $1 AND member_id = $2", org.id, member_id
        )


async def test_an_unlinked_deployment_identity_is_neither_listed_nor_chosen_in_its_organization(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    acme, harbor = organization, await create_organization(baton)
    issuer, subject = "https://id.baton.test/realms/baton", f"sub-ana-{uuid.uuid4().hex[:8]}"
    anas = {acme.id: await add_ana(baton, acme, issuer, subject), harbor.id: await add_ana(baton, harbor, None, None)}
    deployment = {org.id: identity(org, anas[org.id], subject) for org in (acme, harbor)}
    entra = provider(acme)

    async def link(org: Organization) -> None:
        if org is acme:
            await SqlIdentityProviders().add(entra, created_by_member_id=acme.member_id)
            await SqlMemberIdentities().add(identity(acme, anas[acme.id], "ana-entra", provider_id=entra.id))
        await SqlMemberIdentities().add(deployment[org.id])

    for org in (acme, harbor):
        await application.in_unit(org.id, org.member_id, lambda org=org: link(org))
    _, omar = await console_sign_in(application, acme)

    async with httpx.AsyncClient(base_url=application.url) as client:
        unlinked = await client.post(
            f"/v1/members/{encode('mbr', anas[acme.id])}/identities/{encode('idn', deployment[acme.id].id)}:unlink",
            headers={**omar, "Idempotency-Key": uuid.uuid4().hex},
            json={"reason": "Ana signs in to Acme through its Entra ID now"},
        )
        assert unlinked.status_code == 204, unlinked.text

        pending = await pending_sign_in(application, issuer, subject)
        cookies = f"baton_signin={pending.cookie}; baton_csrf={pending.csrf}"
        listed = await client.get("/auth/organizations", headers={"Cookie": cookies})
        refused = await client.post(
            f"/auth/organizations/{acme.slug}:choose", headers={"Cookie": cookies, "X-Baton-CSRF": pending.csrf}
        )
        chosen = await client.post(
            f"/auth/organizations/{harbor.slug}:choose", headers={"Cookie": cookies, "X-Baton-CSRF": pending.csrf}
        )

    assert listed.status_code == 200, listed.text
    assert [item["slug"] for item in listed.json()["items"]] == [harbor.slug]
    assert refused.status_code == 403, refused.text
    assert refused.json()["type"].endswith("/membership-inactive")
    assert await console_sessions_of(baton, acme, anas[acme.id]) == 0
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["organization"]["slug"] == harbor.slug
    assert await console_sessions_of(baton, harbor, anas[harbor.id]) == 1
