"""The organization chooser reads a person's deployment provider identities (ADR 0049 decisions 3 and 4, D160),
through the whole served application on PostgreSQL 17.

Ana is a member of Acme and of Harbor Studio through the same deployment provider identity. In Acme her member still
names it in ``oidc_issuer`` and ``oidc_subject``, which stay until the contract migration; in Harbor Studio only
``member_identities`` links it, as every member once that migration has run. She moved to Acme's own provider, and
Omar, Acme's admin, unlinked her old deployment provider identity there through ``unlinkMemberIdentity``. Her next
deployment provider sign-in lists Harbor Studio only: choosing Acme anyway answers 403 ``membership-inactive`` and
opens no session there, and choosing Harbor Studio opens hers.

The chooser and the callback's membership count also leave out an organization that requires its own provider, a
break-glass admin's included (ADR 0049 decision 4 as amended): the provider and the policy are written through their
repositories, and each policy is read under the tenant policy in its organization's unit.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from baton_protocol.ids import encode
from baton_server.identity.adapters.persistence.sign_in import (
    SqlIdentityProviders,
    SqlMemberIdentities,
    SqlSignInPolicies,
)
from baton_server.identity.application.console_login import ConsoleLoginService
from baton_server.identity.application.ports import SignInPolicy
from baton_server.identity.application.views import PendingSignInView
from baton_server.identity.domain.console import IdTokenClaims, LoginAttempt
from baton_server.identity.domain.sign_in_policy import ProviderStatus
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.conftest import Organization, create_organization
from packages.server.tests.integration.test_console_logout import console_sign_in
from packages.server.tests.integration.test_sign_in_repositories import identity, provider
from packages.server.tests.integration.test_sign_in_unlinked_deployment_identity import ISSUER, DeploymentProvider
from packages.server.tests.integration.units import in_unit
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def ana_in(served: Running, baton: Any, *orgs: Organization, subject: str) -> dict[uuid.UUID, uuid.UUID]:
    """Ana in each of ``orgs``, an admin of the first, her deployment provider identity linked in each."""
    anas = {org.id: (await add_member(baton, org, "Ana")).member_id for org in orgs}
    async with baton.transaction("baton_app", orgs[0].id) as connection:
        await connection.execute(
            "UPDATE members SET org_role = 'admin' WHERE org_id = $1 AND id = $2", orgs[0].id, anas[orgs[0].id]
        )
    for org in orgs:
        linked = identity(org, anas[org.id], subject)
        await served.in_unit(org.id, org.member_id, lambda linked=linked: SqlMemberIdentities().add(linked))
    return anas


async def require_provider(served: Running, org: Organization, break_glass: uuid.UUID) -> None:
    """``org`` turns its own provider on and requires it, naming ``break_glass`` its break-glass admin."""
    now = await in_unit(TransactionSettings.resolver("req-require"), served.bean(DatabaseClock).now)
    entra = provider(org, status=ProviderStatus.ON, turned_on_at=now - dt.timedelta(days=1))

    async def write() -> None:
        await SqlIdentityProviders().add(entra, created_by_member_id=org.member_id)
        policies = SqlSignInPolicies()
        current = await policies.get(org.id)
        assert current is not None
        required = SignInPolicy(True, current.suspend_after_days, current.version + 1, now, (break_glass,))
        await policies.save(org.id, required, based_on=current.version)

    await served.in_unit(org.id, org.member_id, write)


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


class SecondFactor(DeploymentProvider):
    """The deployment provider's answers for a person whose sign-in finished its second step (``amr`` ``otp``)."""

    async def exchange(self, code: str, *, code_verifier: str, redirect_uri: str) -> IdTokenClaims:
        claims = await super().exchange(code, code_verifier=code_verifier, redirect_uri=redirect_uri)
        return dataclasses.replace(claims, amr=("pwd", "otp"))


async def console_purposes_of(baton: Any, org: Organization, member_id: uuid.UUID) -> list[str]:
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT purpose FROM console_sessions WHERE org_id = $1 AND member_id = $2 ORDER BY created_at",
            org.id,
            member_id,
        )
    return [row["purpose"] for row in rows]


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


async def test_the_chooser_leaves_out_an_organization_that_requires_its_provider_a_break_glass_admins_too(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    acme, harbor, lumen = organization, await create_organization(baton), await create_organization(baton)
    subject = f"sub-ana-{uuid.uuid4().hex[:8]}"
    anas = await ana_in(application, baton, acme, harbor, lumen, subject=subject)
    await require_provider(application, acme, anas[acme.id])

    pending = await pending_sign_in(application, ISSUER, subject)
    async with httpx.AsyncClient(base_url=application.url) as client:
        listed = await client.get("/auth/organizations", headers={"Cookie": f"baton_signin={pending.cookie}"})

    assert listed.status_code == 200, listed.text
    assert [item["slug"] for item in listed.json()["items"]] == sorted([harbor.slug, lumen.slug])


async def test_one_ordinary_membership_beside_a_required_one_signs_in_straight_there(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    baton: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme, harbor = organization, await create_organization(baton)
    subject, email = f"sub-ana-{uuid.uuid4().hex[:8]}", f"ana-{uuid.uuid4().hex[:8]}@example.org"
    anas = await ana_in(application, baton, acme, harbor, subject=subject)
    await require_provider(application, acme, acme.member_id)
    now = await in_unit(TransactionSettings.resolver("req-ana-provider"), application.bean(DatabaseClock).now)
    monkeypatch.setattr(application.bean(ConsoleLoginService), "_provider", DeploymentProvider(subject, email, now))

    async with httpx.AsyncClient(base_url=application.url) as browser:
        login = await browser.get("/auth/login", params={"provider": "deployment", "return_to": "/board"})
        state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
        signed = await browser.get("/auth/callback", params={"code": "ana-code", "state": state})

    assert signed.status_code == 302, signed.text
    assert signed.headers["location"] == "/board"
    assert "baton_signin" not in signed.cookies
    assert await console_sessions_of(baton, harbor, anas[harbor.id]) == 1
    assert await console_sessions_of(baton, acme, anas[acme.id]) == 0


async def test_a_crafted_choice_of_an_organization_that_requires_its_provider_is_refused(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    baton: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ada, an admin of Acme and its break-glass admin, and Ben, a member of Acme, are both in Lumen and Harbor Studio
    too. Each signs in through the deployment provider without naming an organization, Ada with a second factor,
    and posts a choice of Acme, which the chooser never listed; then each chooses Lumen. Ada gets a break-glass
    session in Acme only by naming it."""
    acme, harbor, lumen = organization, await create_organization(baton), await create_organization(baton)
    subjects = {name: f"sub-{name}-{uuid.uuid4().hex[:8]}" for name in ("ada", "ben")}
    ada = await ana_in(application, baton, acme, harbor, lumen, subject=subjects["ada"])
    ben = await ana_in(application, baton, lumen, acme, harbor, subject=subjects["ben"])
    await require_provider(application, acme, ada[acme.id])
    now = await in_unit(TransactionSettings.resolver("req-ada-provider"), application.bean(DatabaseClock).now)
    logins = application.bean(ConsoleLoginService)

    async def sign_in(browser: httpx.AsyncClient, name: str, **login: str) -> httpx.Response:
        email = f"{name}-{uuid.uuid4().hex[:8]}@example.org"
        monkeypatch.setattr(logins, "_provider", SecondFactor(subjects[name], email, now))
        started = await browser.get("/auth/login", params={"provider": "deployment", "return_to": "/board"} | login)
        state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
        return await browser.get("/auth/callback", params={"code": f"{name}-code", "state": state})

    for name, anas in (("ada", ada), ("ben", ben)):
        async with httpx.AsyncClient(base_url=application.url) as browser:
            pending = await sign_in(browser, name)
            assert pending.headers["location"].startswith("/choose-organization"), pending.headers["location"]
            csrf = {"X-Baton-CSRF": browser.cookies["baton_csrf"]}
            listed = await browser.get("/auth/organizations")
            crafted = await browser.post(f"/auth/organizations/{acme.slug}:choose", headers=csrf)
            chosen = await browser.post(f"/auth/organizations/{lumen.slug}:choose", headers=csrf)

        assert [item["slug"] for item in listed.json()["items"]] == sorted([harbor.slug, lumen.slug]), name
        assert crafted.status_code == 403, crafted.text
        assert crafted.json()["type"].endswith("/provider-required"), f"{name}: {crafted.text}"
        assert await console_purposes_of(baton, acme, anas[acme.id]) == [], name
        assert chosen.status_code == 200, f"{name}: {chosen.text}"
        assert await console_purposes_of(baton, lumen, anas[lumen.id]) == ["full"], name

    async with httpx.AsyncClient(base_url=application.url) as browser:
        named = await sign_in(browser, "ada", organization=acme.slug)

    assert named.headers["location"] == "/board", named.headers["location"]
    assert await console_purposes_of(baton, acme, ada[acme.id]) == ["break_glass"]


async def test_the_chooser_leaves_out_a_required_organization_and_break_glass_names_it(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    baton: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lea is in Acme, Beta Labs and Lumen Research: Acme requires its provider and names her its break-glass admin,
    Beta Labs has its own provider on without requiring it, Lumen has none. Raj is in Delta Freight and Acme only,
    both requiring their provider, and is no break-glass admin. Each signs in through the deployment provider with no
    organization named, then Lea again at Acme's sign-in address with her second factor (AC-524)."""
    acme, beta, lumen, delta = (organization, *[await create_organization(baton) for _ in range(3)])
    subjects = {name: f"sub-{name}-{uuid.uuid4().hex[:8]}" for name in ("lea", "raj")}
    lea = await ana_in(application, baton, acme, beta, lumen, subject=subjects["lea"])
    raj = await ana_in(application, baton, delta, acme, subject=subjects["raj"])
    await require_provider(application, acme, lea[acme.id])
    await require_provider(application, delta, delta.member_id)
    now = await in_unit(TransactionSettings.resolver("req-lea-provider"), application.bean(DatabaseClock).now)
    beta_on = provider(beta, status=ProviderStatus.ON, turned_on_at=now - dt.timedelta(days=1))
    await application.in_unit(
        beta.id, beta.member_id, lambda: SqlIdentityProviders().add(beta_on, created_by_member_id=beta.member_id)
    )
    logins = application.bean(ConsoleLoginService)

    async def sign_in(browser: httpx.AsyncClient, name: str, **login: str) -> httpx.Response:
        email = f"{name}-{uuid.uuid4().hex[:8]}@example.org"
        monkeypatch.setattr(logins, "_provider", SecondFactor(subjects[name], email, now))
        started = await browser.get("/auth/login", params={"provider": "deployment", "return_to": "/board"} | login)
        state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
        return await browser.get("/auth/callback", params={"code": f"{name}-code", "state": state})

    async with httpx.AsyncClient(base_url=application.url) as browser:
        pending = await sign_in(browser, "lea")
        listed = await browser.get("/auth/organizations")
    async with httpx.AsyncClient(base_url=application.url) as browser:
        named = await sign_in(browser, "lea", organization=acme.slug)
    async with httpx.AsyncClient(base_url=application.url) as browser:
        refused = await sign_in(browser, "raj")

    assert pending.headers["location"].startswith("/choose-organization"), pending.headers["location"]
    assert [item["slug"] for item in listed.json()["items"]] == sorted([beta.slug, lumen.slug])
    assert named.headers["location"] == "/board", named.headers["location"]
    assert await console_purposes_of(baton, acme, lea[acme.id]) == ["break_glass"]
    async with baton.transaction("baton_app", acme.id) as connection:
        journaled = await connection.fetch(
            "SELECT member_id, payload->>'second_factor' AS factor FROM journal_entries "
            "WHERE org_id = $1 AND type = 'member.break_glass_signed_in' AND subject_id = $2",
            acme.id,
            str(lea[acme.id]),
        )
        told = await connection.fetch(
            "SELECT member_id FROM inbox_items WHERE org_id = $1 AND kind = 'notice' AND ref_type = 'member' "
            "AND ref_id = $2",
            acme.id,
            encode("mbr", lea[acme.id]),
        )
    assert [(row["member_id"], row["factor"]) for row in journaled] == [(lea[acme.id], "amr")]
    assert sorted(row["member_id"] for row in told) == sorted([acme.member_id, lea[acme.id]])
    assert refused.headers["location"] == "/sign-in?problem=provider-required", refused.headers["location"]
    for org in (acme, delta):
        assert await console_sessions_of(baton, org, raj[org.id]) == 0, org.slug


async def test_a_links_old_way_sign_in_naming_its_organization_reaches_only_the_link_there(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    baton: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ben is a member of Acme and of Lumen Research through the deployment provider; Acme requires its own provider
    and Ben is no break-glass admin. Signed out, he follows the link Omar made for him, whose address names Acme, and
    signs in the old way through the deployment provider: the sign-in goes to Acme, not to Lumen or a chooser, and
    gets only the link (AC-525)."""
    acme, lumen = organization, await create_organization(baton)
    subject = f"sub-ben-{uuid.uuid4().hex[:8]}"
    ben = await ana_in(application, baton, lumen, acme, subject=subject)
    await require_provider(application, acme, acme.member_id)
    _, omar = await console_sign_in(application, acme)
    now = await in_unit(TransactionSettings.resolver("req-ben-provider"), application.bean(DatabaseClock).now)
    monkeypatch.setattr(
        application.bean(ConsoleLoginService), "_provider", DeploymentProvider(subject, "ben@example.org", now)
    )

    async with httpx.AsyncClient(base_url=application.url) as admin:
        made = await admin.post(
            "/v1/organization/identity-links",
            headers={**omar, "Idempotency-Key": uuid.uuid4().hex},
            json={"members": [encode("mbr", ben[acme.id])], "reason": "Ben moves to Acme's Entra ID"},
        )
    assert made.status_code == 201, made.text
    link = made.json()["items"][0]["id"]
    async with httpx.AsyncClient(base_url=application.url) as browser:
        login = await browser.get("/auth/login", params={"link": link, "organization": acme.slug})
        state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
        signed = await browser.get("/auth/callback", params={"code": "ben-code", "state": state})

    assert signed.status_code == 302, signed.text
    assert signed.headers["location"] == f"/link/{link}"
    assert await console_purposes_of(baton, acme, ben[acme.id]) == ["link_only"]
    assert await console_sessions_of(baton, lumen, ben[lumen.id]) == 0
