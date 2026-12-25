"""Choosing an organization at sign-in (D160, D180, D181): a person with an active membership in several
organizations of the deployment gets a pending sign-in from the callback, reads their organizations and chooses one,
through pyfly's controllers and buses; every answer validates against contracts/openapi.yaml."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import pytest
from pyfly.testing import PyFlyTestClient
from pyfly.testing.client import TestResponse

from baton_server.identity.adapters.web.auth import AuthController
from baton_server.identity.application.console_login import ConsoleLoginService
from baton_server.identity.application.handlers import (
    ChooseSignInOrganizationHandler,
    CompleteConsoleLoginHandler,
    ListSignInOrganizationsHandler,
    StartConsoleLoginHandler,
)
from baton_server.identity.application.ports import (
    ConsoleSessionStore,
    OrganizationRepository,
    PendingSignInStore,
)
from baton_server.identity.domain.console import secret_hash
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, Organization
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.fakes import ConsoleSessions, Organizations, deployment_identity
from packages.server.tests.unit.identity.test_console_login import ISSUER, ORG
from packages.server.tests.unit.identity.test_console_login import World as SignInWorld
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.web.support import answer, web_client
from packages.server.tests.web.test_auth_login_cookie import assert_only_the_login_cookie_cleared

HARBOR = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e70")
NORTHWIND = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e71")
_COOKIE = re.compile(r"(?:^|, )([A-Za-z_][\w-]*)=([^;]*)((?:;[^,]*(?:, \d\d [A-Z][a-z]{2} [^;]*)?)*)")


@dataclass
class Chooser:
    client: PyFlyTestClient
    world: SignInWorld


@pytest.fixture
async def chooser() -> AsyncIterator[Chooser]:
    """Ana belongs to Acme and Harbor Studio, both active, and to Northwind, where her membership is deactivated; her
    deployment provider identity is linked in each, as the backfill of ``member_identities`` links it."""
    world = SignInWorld()
    for org_id, slug, name in ((HARBOR, "harbor-studio", "Harbor Studio"), (NORTHWIND, "northwind", "Northwind")):
        organization, _ = Organization.found(
            org_id=org_id, slug=slug, name=name, default_team_id=uuid.uuid4(), now=START
        )
        world.state.organizations[org_id] = organization
    world.invitations.rows.clear()
    for org_id, status in (
        (ORG, MemberStatus.ACTIVE),
        (HARBOR, MemberStatus.ACTIVE),
        (NORTHWIND, MemberStatus.DEACTIVATED),
    ):
        member = Member(
            org_id=org_id,
            id=uuid.uuid4(),
            kind=MemberKind.PERSON,
            status=status,
            org_role=OrgRole.MEMBER,
            display_name="Ana",
            created_at=START,
            email="ana@example.org",
        )
        world.state.members[member.id] = member
        linked = deployment_identity(member, ISSUER, "sub-ana")
        world.state.identities[linked.id] = linked
    overrides = {
        ConsoleLoginService: world.service,
        OrganizationRepository: Organizations(world.state),
        ConsoleSessionStore: ConsoleSessions(world.state),
        PendingSignInStore: world.pending,
    }
    beans = (
        AuthController,
        StartConsoleLoginHandler,
        CompleteConsoleLoginHandler,
        ListSignInOrganizationsHandler,
        ChooseSignInOrganizationHandler,
    )
    async with web_client(*beans, callers={}, overrides=overrides) as client:
        yield Chooser(client, world)


def _cookies(response: TestResponse) -> dict[str, tuple[str, str]]:
    """Each Set-Cookie of an answer: its value and its attributes."""
    header = response.headers.get("set-cookie", "")
    return {name: (value, flags) for name, value, flags in _COOKIE.findall(header)}


def _callback(chooser: Chooser, query: str = "return_to=/board", **claims: object) -> TestResponse:
    response = chooser.client.get(f"/auth/login?{query}", follow_redirects=False)
    assert response.status_code == 302, response.body
    state = parse_qs(urlsplit(response.headers["location"]).query)["state"][0]
    chooser.world.provider.claims = chooser.world.claims(chooser.world.attempts.rows[state].nonce, **claims)
    return chooser.client.get(f"/auth/callback?code=c1&state={state}", follow_redirects=False)


@dataclass(frozen=True)
class Pending:
    secret: str
    csrf: str


def _pending(chooser: Chooser) -> Pending:
    cookies = _cookies(_callback(chooser))
    return Pending(cookies["baton_signin"][0], cookies["baton_csrf"][0])


def _list(chooser: Chooser, secret: str) -> TestResponse:
    return chooser.client.get("/auth/organizations", headers={"Cookie": f"baton_signin={secret}"})


def _choose(chooser: Chooser, pending: Pending, slug: str, csrf: str | None = None) -> TestResponse:
    headers = {"Cookie": f"baton_signin={pending.secret}; baton_csrf={pending.csrf}"}
    token = pending.csrf if csrf is None else csrf
    if token:
        headers["X-Baton-CSRF"] = token
    return chooser.client.post(f"/auth/organizations/{slug}:choose", headers=headers)


def test_a_person_of_several_organizations_gets_a_pending_sign_in_and_no_session(chooser: Chooser) -> None:
    response = _callback(chooser)
    assert response.status_code == 302
    assert response.headers["location"] == "/choose-organization?return_to=%2Fboard"
    cookies = _cookies(response)
    secret, signin_flags = cookies["baton_signin"]
    csrf, csrf_flags = cookies["baton_csrf"]
    assert "HttpOnly" in signin_flags
    assert "Max-Age=300" in signin_flags
    assert "SameSite=strict" in signin_flags
    # The console reads the pending sign-in's CSRF token from the cookie to echo it (D180): not HttpOnly.
    assert "HttpOnly" not in csrf_flags
    assert "Max-Age=300" in csrf_flags
    assert "Max-Age=0" in cookies["baton_session"][1]
    assert chooser.world.state.console == {}
    (pending,) = chooser.world.pending.rows.values()
    assert pending.id_hash == secret_hash(secret)
    assert pending.expires_at == START + dt.timedelta(minutes=5)
    assert (pending.issuer, pending.subject, pending.return_to) == (ISSUER, "sub-ana", "/board")
    assert csrf != secret


def test_the_chooser_lists_the_active_memberships_by_name_with_the_email(chooser: Chooser) -> None:
    pending = _pending(chooser)
    body = answer(_list(chooser, pending.secret), "listSignInOrganizations", 200)
    assert body == {
        "items": [{"slug": "acme", "name": "Acme"}, {"slug": "harbor-studio", "name": "Harbor Studio"}],
        "email": "ana@example.org",
    }


def test_an_unverified_email_is_not_shown(chooser: Chooser) -> None:
    secret = _cookies(_callback(chooser, email_verified=False))["baton_signin"][0]
    body = answer(_list(chooser, secret), "listSignInOrganizations", 200)
    assert "email" not in body


def test_the_chooser_needs_a_live_pending_sign_in(chooser: Chooser) -> None:
    pending = _pending(chooser)
    answer(_list(chooser, "x" * 43), "listSignInOrganizations", 401)
    chooser.world.clock.advance(minutes=5)
    answer(_list(chooser, pending.secret), "listSignInOrganizations", 401)


def test_choosing_needs_the_pending_sign_ins_csrf_token(chooser: Chooser) -> None:
    pending = _pending(chooser)
    answer(_choose(chooser, pending, "harbor-studio", csrf=""), "chooseSignInOrganization", 403)
    answer(_choose(chooser, pending, "harbor-studio", csrf="y" * 43), "chooseSignInOrganization", 403)
    assert chooser.world.state.console == {}
    assert len(chooser.world.pending.rows) == 1


def test_choosing_opens_the_session_there_clears_the_pending_cookie_and_rotates_the_csrf_token(
    chooser: Chooser,
) -> None:
    pending = _pending(chooser)
    response = _choose(chooser, pending, "harbor-studio")
    body = answer(response, "chooseSignInOrganization", 200)
    assert body == {"organization": {"slug": "harbor-studio", "name": "Harbor Studio"}, "return_to": "/board"}
    (session,) = chooser.world.state.console.values()
    assert session.org_id == HARBOR
    member = chooser.world.state.members[session.member_id]
    links = [one.subject for one in chooser.world.state.identities.values() if one.member_id == member.id]
    assert (member.org_id, links) == (HARBOR, ["sub-ana"])
    cookies = _cookies(response)
    assert session.session_hash == secret_hash(cookies["baton_session"][0])
    assert session.csrf_matches(cookies["baton_csrf"][0])
    assert cookies["baton_csrf"][0] != pending.csrf
    assert "HttpOnly" in cookies["baton_session"][1]
    assert "HttpOnly" in cookies["baton_csrf"][1]
    assert "Max-Age=0" in cookies["baton_signin"][1]
    assert chooser.world.pending.rows == {}


def test_an_organization_without_an_active_membership_is_refused_and_the_choice_stays_open(
    chooser: Chooser,
) -> None:
    pending = _pending(chooser)
    refused = answer(_choose(chooser, pending, "northwind"), "chooseSignInOrganization", 403)
    assert refused["type"].endswith("/membership-inactive")
    assert chooser.world.state.console == {}
    unknown = answer(_choose(chooser, pending, "nowhere-inc"), "chooseSignInOrganization", 403)
    assert {**unknown, "instance": None} == {**refused, "instance": None}, "an unknown slug reads as a refused one"
    answer(_choose(chooser, pending, "acme"), "chooseSignInOrganization", 200)
    (session,) = chooser.world.state.console.values()
    assert session.org_id == ORG


def test_choosing_again_with_the_same_pending_sign_in_answers_the_same_session(chooser: Chooser) -> None:
    pending = _pending(chooser)
    first = _choose(chooser, pending, "harbor-studio")
    answer(first, "chooseSignInOrganization", 200)
    chooser.world.clock.advance(minutes=1)
    again = _choose(chooser, pending, "harbor-studio")
    body = answer(again, "chooseSignInOrganization", 200)
    assert body["organization"] == {"slug": "harbor-studio", "name": "Harbor Studio"}
    assert len(chooser.world.state.console) == 1
    assert _cookies(again)["baton_session"][0] == _cookies(first)["baton_session"][0]
    assert _cookies(again)["baton_csrf"][0] == _cookies(first)["baton_csrf"][0]


def test_a_used_pending_sign_in_opens_no_second_organization(chooser: Chooser) -> None:
    pending = _pending(chooser)
    answer(_choose(chooser, pending, "harbor-studio"), "chooseSignInOrganization", 200)
    answer(_choose(chooser, pending, "acme"), "chooseSignInOrganization", 401)
    assert [session.org_id for session in chooser.world.state.console.values()] == [HARBOR]


def test_a_choice_retried_after_the_pending_lifetime_is_refused(chooser: Chooser) -> None:
    pending = _pending(chooser)
    answer(_choose(chooser, pending, "harbor-studio"), "chooseSignInOrganization", 200)
    chooser.world.clock.advance(minutes=5, seconds=1)
    answer(_choose(chooser, pending, "harbor-studio"), "chooseSignInOrganization", 401)


def test_a_sign_in_that_names_its_organization_skips_the_chooser(chooser: Chooser) -> None:
    response = _callback(chooser, "organization=harbor-studio&return_to=/board")
    assert (response.status_code, response.headers["location"]) == (302, "/board")
    (session,) = chooser.world.state.console.values()
    assert session.org_id == HARBOR
    assert chooser.world.pending.rows == {}


def test_a_sign_in_that_names_an_organization_without_the_person_is_refused_naming_it(chooser: Chooser) -> None:
    response = _callback(chooser, "organization=northwind")
    assert response.headers["location"] == "/sign-in?problem=membership-inactive&org=northwind"
    assert_only_the_login_cookie_cleared(response)


def test_a_slug_no_organization_has_asks_for_an_invitation_naming_the_slug_as_sent(chooser: Chooser) -> None:
    response = _callback(chooser, "organization=nowhere-inc")
    assert response.headers["location"] == "/sign-in?problem=invitation-required&org=nowhere-inc"
    assert_only_the_login_cookie_cleared(response)


def test_a_sign_in_no_organization_admits_asks_for_an_invitation_naming_none(chooser: Chooser) -> None:
    chooser.world.state.members.clear()
    response = _callback(chooser)
    assert response.headers["location"] == "/sign-in?problem=invitation-required"


def test_an_organization_parameter_that_is_not_a_slug_is_refused(chooser: Chooser) -> None:
    response = chooser.client.get("/auth/login?organization=Not%20A%20Slug", follow_redirects=False)
    answer(response, "consoleLogin", 422)


def test_one_active_membership_among_several_organizations_signs_in_directly(chooser: Chooser) -> None:
    for member in list(chooser.world.state.members.values()):
        if member.org_id == HARBOR:
            del chooser.world.state.members[member.id]
    response = _callback(chooser)
    assert (response.status_code, response.headers["location"]) == (302, "/board")
    (session,) = chooser.world.state.console.values()
    assert session.org_id == ORG
