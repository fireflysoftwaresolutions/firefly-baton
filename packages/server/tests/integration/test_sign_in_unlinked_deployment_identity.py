"""A deployment provider identity an admin unlinked signs nobody in (ADR 0049 decision 3), through the served
``/auth/login`` and ``/auth/callback`` on PostgreSQL 17.

Lea is a member of the organization. Her member row still names her deployment provider identity in ``oidc_issuer``
and ``oidc_subject``, as every member did before ``member_identities``; that table links it too, and also links her
identity at the organization's own provider. Her admin unlinks the deployment provider identity through
``unlinkMemberIdentity``. The organization does not require its provider, so the deployment provider still signs its
members in, but Lea's identity no longer links anyone there: her next sign-in, with the organization named or found
because it would admit her, is refused ``invitation-required``, opens no console session and links nothing again.

The provider's two network calls (its authorization URL and the code exchange) are answered here, as the deployment
provider would answer them for Lea; everything else is the served application.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest

from baton_protocol.ids import encode
from baton_server.identity.adapters.persistence.sign_in import SqlIdentityProviders, SqlMemberIdentities
from baton_server.identity.application.console_login import ConsoleLoginService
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

ISSUER = "https://id.baton.test/realms/baton"
"""The deployment provider's issuer, as ``identity`` links a deployment provider identity."""


class DeploymentProvider:
    """The deployment provider's answers for one person: the authorization URL carries the attempt's state, and the
    code exchange answers her ID token for the attempt whose PKCE verifier it brings."""

    issuer = ISSUER
    client_id = "baton-console"

    def __init__(self, subject: str, email: str, now: dt.datetime) -> None:
        self._subject, self._email, self._now = subject, email, now
        self._nonces: dict[str, str] = {}

    async def authorization_url(self, attempt: LoginAttempt, *, redirect_uri: str) -> str:
        self._nonces[attempt.code_verifier] = attempt.nonce
        return f"{ISSUER}/protocol/openid-connect/auth?state={attempt.state}"

    async def exchange(self, code: str, *, code_verifier: str, redirect_uri: str) -> IdTokenClaims:
        return IdTokenClaims(
            issuer=ISSUER,
            subject=self._subject,
            audience=(self.client_id,),
            authorized_party=self.client_id,
            expires_at=self._now + dt.timedelta(minutes=5),
            issued_at=self._now,
            nonce=self._nonces[code_verifier],
            auth_time=self._now,
            email=self._email,
            email_verified=True,
            name="Lea Park",
        )


async def add_lea(baton: Any, org: Organization, subject: str, email: str) -> uuid.UUID:
    """Lea, an active person of ``org`` whose member row names her deployment provider identity."""
    member_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, email, oidc_issuer, oidc_subject) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Lea Park', $3, $4, $5)",
            org.id,
            member_id,
            email,
            ISSUER,
            subject,
        )
    return member_id


async def sign_in_outcome(baton: Any, org: Organization, member_id: uuid.UUID) -> tuple[int, int]:
    """Her console sessions in ``org``, and her linked deployment provider identities there."""
    async with baton.transaction("baton_app", org.id) as connection:
        sessions = await connection.fetchval(
            "SELECT count(*) FROM console_sessions WHERE org_id = $1 AND member_id = $2", org.id, member_id
        )
        linked = await connection.fetchval(
            "SELECT count(*) FROM member_identities WHERE org_id = $1 AND member_id = $2 "
            "AND provider_id IS NULL AND unlinked_at IS NULL",
            org.id,
            member_id,
        )
    return int(sessions), int(linked)


@pytest.mark.parametrize("named", [True, False], ids=["organization named", "organization that would admit her"])
async def test_a_deployment_identity_the_admin_unlinked_signs_nobody_in_and_is_not_linked_again(
    named: bool,
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    baton: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = organization
    await create_organization(baton)  # a second organization, so no organization is the only one
    subject, email = f"sub-lea-{uuid.uuid4().hex[:8]}", f"lea-{uuid.uuid4().hex[:8]}@example.org"
    lea = await add_lea(baton, acme, subject, email)
    deployment = identity(acme, lea, subject)
    entra = provider(acme)

    async def link() -> None:
        await SqlIdentityProviders().add(entra, created_by_member_id=acme.member_id)
        await SqlMemberIdentities().add(identity(acme, lea, "lea-entra", provider_id=entra.id))
        await SqlMemberIdentities().add(deployment)

    await application.in_unit(acme.id, acme.member_id, link)
    _, admin = await console_sign_in(application, acme)
    now = await in_unit(TransactionSettings.resolver("req-lea-provider"), application.bean(DatabaseClock).now)
    monkeypatch.setattr(application.bean(ConsoleLoginService), "_provider", DeploymentProvider(subject, email, now))

    async with httpx.AsyncClient(base_url=application.url) as client:
        unlinked = await client.post(
            f"/v1/members/{encode('mbr', lea)}/identities/{encode('idn', deployment.id)}:unlink",
            headers={**admin, "Idempotency-Key": uuid.uuid4().hex},
            json={"reason": "Lea signs in through the organization's Entra ID now"},
        )
        assert unlinked.status_code == 204, unlinked.text
        query = {"provider": "deployment", "return_to": "/board"} | ({"organization": acme.slug} if named else {})
        login = await client.get("/auth/login", params=query)
        assert login.status_code == 302, login.text
        state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
        callback = await client.get("/auth/callback", params={"code": "lea-code", "state": state})

    assert callback.status_code == 302, callback.text
    refused = {"problem": "invitation-required"} | ({"org": acme.slug} if named else {})
    assert callback.headers["location"] == f"/sign-in?{urlencode(refused)}"
    assert await sign_in_outcome(baton, acme, lea) == (0, 0)
