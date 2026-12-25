"""A sign-in through the organization chooser counts in the suspension window as the callback's does (ADR 0049
decision 10, D303), through the served ``/auth/login``, ``/auth/callback`` and ``chooseSignInOrganization`` on
PostgreSQL 17.

Lea is a member of Acme and of Harbor Studio through the same deployment provider identity. Acme turned its own
provider on 30 days ago, does not require it, and stops a member's tokens 7 days after her last accepted sign-in: Lea
last signed in through Acme's provider 20 days ago, so her laptop's device token answers 401 ``provider-required``.
She signs in through the deployment provider, which Acme still accepts, and chooses Acme: the console session names
her deployment provider identity, the sign-in is recorded on it, and her device token works again.

The provider's two network calls are answered here, as the deployment provider would answer them for Lea.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from baton_server.identity.adapters.persistence.sign_in import SqlIdentityProviders, SqlMemberIdentities
from baton_server.identity.application.console_login import ConsoleLoginService
from baton_server.identity.domain.sign_in_policy import ProviderStatus
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.conftest import Organization, create_organization
from packages.server.tests.integration.test_sign_in_repositories import identity, provider
from packages.server.tests.integration.test_sign_in_unlinked_deployment_identity import DeploymentProvider
from packages.server.tests.integration.units import in_unit
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def session_identity(baton: Any, org: Organization, member_id: uuid.UUID) -> uuid.UUID | None:
    """The deployment provider identity her one console session in ``org`` names."""
    async with baton.transaction("baton_app", org.id) as connection:
        return await connection.fetchval(
            "SELECT identity_id FROM console_sessions WHERE org_id = $1 AND member_id = $2", org.id, member_id
        )


async def test_a_choice_in_the_chooser_is_a_deployment_sign_in_the_suspension_window_counts(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme, harbor = organization, await create_organization(baton)
    subject, email = f"sub-lea-{uuid.uuid4().hex[:8]}", f"lea-{uuid.uuid4().hex[:8]}@example.org"
    leas = {org.id: await add_member(baton, org, "Lea") for org in (acme, harbor)}
    deployment = {org.id: identity(org, leas[org.id].member_id, subject) for org in (acme, harbor)}
    now = await in_unit(TransactionSettings.resolver("req-lea-window"), application.bean(DatabaseClock).now)
    entra = provider(acme, status=ProviderStatus.ON, turned_on_at=now - dt.timedelta(days=30))
    at_entra = dataclasses.replace(
        identity(acme, leas[acme.id].member_id, "lea-entra", provider_id=entra.id),
        linked_at=now - dt.timedelta(days=30),
        last_sign_in_at=now - dt.timedelta(days=20),
    )

    async def link(org: Organization) -> None:
        if org is acme:
            await SqlIdentityProviders().add(entra, created_by_member_id=acme.member_id)
            await SqlMemberIdentities().add(at_entra)
        await SqlMemberIdentities().add(deployment[org.id])

    for org in (acme, harbor):
        await application.in_unit(org.id, org.member_id, lambda org=org: link(org))
    laptop = {"Authorization": f"Bearer {await issue(acme, member=leas[acme.id])}"}
    monkeypatch.setattr(application.bean(ConsoleLoginService), "_provider", DeploymentProvider(subject, email, now))

    async with httpx.AsyncClient(base_url=application.url) as api:
        suspended = await api.get("/v1/me", headers=laptop)
    async with httpx.AsyncClient(base_url=application.url) as browser:
        login = await browser.get("/auth/login", params={"provider": "deployment", "return_to": "/board"})
        state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
        pending = await browser.get("/auth/callback", params={"code": "lea-code", "state": state})
        assert pending.headers["location"].startswith("/choose-organization"), pending.headers["location"]
        chosen = await browser.post(
            f"/auth/organizations/{acme.slug}:choose", headers={"X-Baton-CSRF": browser.cookies["baton_csrf"]}
        )
    async with httpx.AsyncClient(base_url=application.url) as api:
        working = await api.get("/v1/me", headers=laptop)

    assert suspended.status_code == 401, suspended.text
    assert suspended.json()["type"].endswith("/provider-required")
    assert chosen.status_code == 200, chosen.text
    assert await session_identity(baton, acme, leas[acme.id].member_id) == deployment[acme.id].id
    assert working.status_code == 200, working.text
