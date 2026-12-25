"""The pending sign-in of a person of several organizations (D160, D180, D181): its lifetime, what it keeps of the
identity, and the secrets its choice derives."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from baton_server.identity.application.handlers import CompleteConsoleLoginHandler
from baton_server.identity.application.messages import CompleteConsoleLogin
from baton_server.identity.application.views import PendingSignInView, SignedInView, TestedView
from baton_server.identity.domain.console import (
    ConsoleSession,
    IdTokenClaims,
    LoginAttempt,
    PendingSignIn,
    chosen_session_secrets,
    pending_csrf,
    pending_csrf_matches,
    secret_hash,
    secret_shaped,
)
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, Organization
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.fakes import ConsoleSessions, Organizations, deployment_identity
from packages.server.tests.unit.identity.test_console_login import ISSUER, ORG, World
from packages.server.tests.unit.shared.clock import START

ACME = ORG
HARBOR = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e70")


def _claims(**changes: object) -> IdTokenClaims:
    values: dict[str, object] = {
        "issuer": "https://id.example.org/realms/firefly",
        "subject": "sub-ana",
        "audience": ("baton-console",),
        "authorized_party": "baton-console",
        "expires_at": START + dt.timedelta(minutes=5),
        "issued_at": START,
        "nonce": "n",
        "auth_time": START - dt.timedelta(seconds=30),
        "email": "ana@example.org",
        "email_verified": True,
        "name": "Ana",
    }
    values.update(changes)
    return IdTokenClaims(**values)  # type: ignore[arg-type]


def test_a_pending_sign_in_lasts_five_minutes_and_keeps_the_identity_not_the_secret() -> None:
    pending, secret, csrf = PendingSignIn.open(_claims(), return_to="/board", now=START)
    assert pending.expires_at - pending.created_at == dt.timedelta(minutes=5)
    assert pending.id_hash == secret_hash(secret)
    assert (pending.issuer, pending.subject, pending.auth_time) == (
        "https://id.example.org/realms/firefly",
        "sub-ana",
        START - dt.timedelta(seconds=30),
    )
    assert csrf == pending_csrf(secret)
    assert secret not in repr(pending)


def test_a_pending_sign_in_keeps_only_a_verified_email() -> None:
    assert PendingSignIn.open(_claims(), return_to="/", now=START)[0].email == "ana@example.org"
    assert PendingSignIn.open(_claims(email_verified=False), return_to="/", now=START)[0].email is None


def test_a_pending_sign_in_returns_only_to_a_console_path() -> None:
    pending, _, _ = PendingSignIn.open(_claims(), return_to="https://evil.test/", now=START)
    assert pending.return_to == "/"


def test_the_pending_csrf_token_matches_only_its_own_secret() -> None:
    _, secret, csrf = PendingSignIn.open(_claims(), return_to="/", now=START)
    _, other, _ = PendingSignIn.open(_claims(), return_to="/", now=START)
    assert pending_csrf_matches(secret, csrf)
    assert not pending_csrf_matches(other, csrf)
    assert not pending_csrf_matches(secret, None)
    assert not pending_csrf_matches(secret, "é" * 43)


def test_a_choice_derives_other_secrets_for_each_organization_and_rotates_the_csrf_token() -> None:
    _, secret, csrf = PendingSignIn.open(_claims(), return_to="/", now=START)
    acme = chosen_session_secrets(secret, ACME)
    harbor = chosen_session_secrets(secret, HARBOR)
    assert acme == chosen_session_secrets(secret, ACME)
    assert len({acme[0], acme[1], harbor[0], harbor[1], csrf, secret}) == 6


def test_a_session_opened_with_derived_secrets_checks_them() -> None:
    cookie, csrf = chosen_session_secrets("s" * 43, ACME)
    session, given_cookie, given_csrf = ConsoleSession.open(
        org_id=ACME,
        session_id=uuid.uuid4(),
        member_id=uuid.uuid4(),
        baton_session_id=uuid.uuid4(),
        now=START,
        auth_time=START,
        secrets_of=(cookie, csrf),
    )
    assert (given_cookie, given_csrf) == (cookie, csrf)
    assert session.session_hash == secret_hash(cookie)
    assert session.csrf_matches(csrf)


def test_a_retried_choice_answers_a_live_session_only_within_the_pending_lifetime() -> None:
    session, _, _ = ConsoleSession.open(
        org_id=ACME,
        session_id=uuid.uuid4(),
        member_id=uuid.uuid4(),
        baton_session_id=uuid.uuid4(),
        now=START,
        auth_time=START,
    )
    assert session.answers_a_retried_choice(START + dt.timedelta(minutes=5))
    assert not session.answers_a_retried_choice(START + dt.timedelta(minutes=5, seconds=1))
    session.end(START + dt.timedelta(minutes=1))
    assert not session.answers_a_retried_choice(START + dt.timedelta(minutes=2))


@pytest.mark.parametrize("value", [None, "", "short", "é" * 43, "a b" * 15, "x" * 201])
def test_a_presented_cookie_that_cannot_be_a_secret_is_not_hashed(value: str | None) -> None:
    assert not secret_shaped(value)


def test_a_login_names_its_organization_by_slug_only() -> None:
    assert LoginAttempt.start(return_to="/", now=START, organization="harbor-studio").organization == "harbor-studio"
    assert LoginAttempt.start(return_to="/", now=START).organization is None
    for wrong in ("H", "Harbor", "-harbor", "a" * 64, "harbor studio"):
        with pytest.raises(ValidationFailed):
            LoginAttempt.start(return_to="/", now=START, organization=wrong)


def _member_of_two(world: World) -> None:
    """Ana in Acme and Harbor Studio, her deployment provider identity linked in both; ``world`` has the chooser."""
    harbor, _ = Organization.found(
        org_id=HARBOR, slug="harbor-studio", name="Harbor Studio", default_team_id=uuid.uuid4(), now=START
    )
    world.state.organizations[HARBOR] = harbor
    for org_id in (ACME, HARBOR):
        member = Member(
            org_id=org_id,
            id=uuid.uuid4(),
            kind=MemberKind.PERSON,
            status=MemberStatus.ACTIVE,
            org_role=OrgRole.MEMBER,
            display_name="Ana",
            created_at=START,
            oidc_issuer=ISSUER,
            oidc_subject="sub-ana",
        )
        world.state.members[member.id] = member
        linked = deployment_identity(member)
        world.state.identities[linked.id] = linked


async def _callback(
    world: World, *, step_up: bool, replaces: str | None = None
) -> SignedInView | PendingSignInView | TestedView:
    started = await world.service.start("/board", step_up=step_up)
    state = started.location.split("state=")[1].split("&")[0]
    world.provider.claims = world.claims(world.attempts.rows[state].nonce)
    handler = CompleteConsoleLoginHandler(world.service, Organizations(world.state), ConsoleSessions(world.state))
    command = CompleteConsoleLogin("req-1", "code-1", state, replaces_cookie=replaces, browser=started.browser)
    return await handler.do_handle(command)


async def test_a_step_up_of_a_person_of_several_organizations_renews_its_own_organizations_session() -> None:
    world = World(chooser=True)
    _member_of_two(world)
    assert isinstance(await _callback(world, step_up=False), PendingSignInView)
    world.pending.rows.clear()
    signed = await world.service.sign_in(HARBOR, LoginAttempt.start(return_to="/", now=START), world.claims("n"))
    renewed = await _callback(world, step_up=True, replaces=signed.cookie)
    assert isinstance(renewed, SignedInView)
    sessions = list(world.state.console.values())
    assert [session.org_id for session in sessions] == [HARBOR, HARBOR]
    assert sessions[0].ended_at is not None
    assert sessions[1].ended_at is None
    assert world.pending.rows == {}


async def test_a_plain_sign_in_with_a_live_session_still_asks_for_the_organization() -> None:
    world = World(chooser=True)
    _member_of_two(world)
    signed = await world.service.sign_in(HARBOR, LoginAttempt.start(return_to="/", now=START), world.claims("n"))
    assert isinstance(await _callback(world, step_up=False, replaces=signed.cookie), PendingSignInView)
