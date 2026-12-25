"""Which organization a refused sign-in names (openapi ``consoleCallback``): the one the person chose (consoleLogin's
organization, as sent even when no organization has it, or its own provider), the deployment's only one, or the one
that invited them; never one baton found by searching the deployment. A sign-in that named none, where no
organization admits the person, asks for an invitation and names none."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, cast

import pytest

from baton_protocol.problems import ProblemType
from baton_server.identity.application.handlers import CompleteConsoleLoginHandler, StartConsoleLoginHandler
from baton_server.identity.application.messages import CompleteConsoleLogin, StartConsoleLogin
from baton_server.identity.application.org_sign_in import ProviderSignIn, SignInRefused
from baton_server.identity.domain.console import LoginAttempt
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, Organization
from baton_server.identity.domain.providers import RefusalReason
from baton_server.identity.domain.teams import Invitation
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.fakes import ConsoleSessions, Organizations, deployment_identity
from packages.server.tests.unit.identity.test_console_login import ISSUER, ORG, World
from packages.server.tests.unit.identity.test_login_browser_binding import PROVIDER, Signs
from packages.server.tests.unit.identity.test_sign_in_gate import Gated
from packages.server.tests.unit.shared.clock import START

HARBOR = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e70")


def with_harbor(world: World) -> World:
    """A second organization, so the deployment has more than one."""
    harbor, _ = Organization.found(
        org_id=HARBOR, slug="harbor-studio", name="Harbor Studio", default_team_id=uuid.uuid4(), now=START
    )
    world.state.organizations[HARBOR] = harbor
    return world


def member_of(world: World, org_id: uuid.UUID, *, subject: str = "sub-ana") -> Member:
    member = Member(
        org_id=org_id,
        id=uuid.uuid4(),
        kind=MemberKind.PERSON,
        status=MemberStatus.ACTIVE,
        org_role=OrgRole.MEMBER,
        display_name="Ana",
        created_at=START,
        email="ana@example.org",
        oidc_issuer=ISSUER,
        oidc_subject=subject,
    )
    world.state.members[member.id] = member
    return member


def handler(world: World, signs: Signs | None = None) -> CompleteConsoleLoginHandler:
    return CompleteConsoleLoginHandler(
        world.service,
        Organizations(world.state),
        ConsoleSessions(world.state),
        provider_sign_in=cast("ProviderSignIn", signs),
    )


async def refused(world: World, organization: str | None = None) -> SignInRefused:
    """Ana's deployment provider sign-in, naming ``organization`` or none, refused at the callback."""
    started = await world.service.start("/board", organization=organization)
    state = started.location.split("state=")[1].split("&")[0]
    world.provider.claims = world.claims(world.attempts.rows[state].nonce)
    with pytest.raises(SignInRefused) as raised:
        await handler(world).do_handle(CompleteConsoleLogin("req-1", "code-1", state, browser=started.browser))
    return raised.value


async def test_an_organization_the_person_named_is_named_when_it_has_not_invited_them() -> None:
    refusal = await refused(with_harbor(World()), "harbor-studio")

    assert (refusal.code, refusal.reason, refusal.organization) == (
        ProblemType.INVITATION_REQUIRED.value,
        RefusalReason.NOT_A_MEMBER,
        "harbor-studio",
    )


async def test_a_slug_no_organization_has_answers_as_one_that_has_not_invited_them_and_names_it_as_sent() -> None:
    refusal = await refused(with_harbor(World()), "nowhere-inc")

    assert (refusal.code, refusal.reason, refusal.organization) == (
        ProblemType.INVITATION_REQUIRED.value,
        RefusalReason.NOT_A_MEMBER,
        "nowhere-inc",
    )


async def test_a_sign_in_that_named_none_where_no_organization_admits_them_asks_for_an_invitation_naming_none() -> None:
    refusal = await refused(with_harbor(World()))

    assert (refusal.code, refusal.reason, refusal.organization) == (
        ProblemType.INVITATION_REQUIRED.value,
        RefusalReason.NOT_A_MEMBER,
        None,
    )


async def test_the_deployments_only_organization_is_named() -> None:
    refusal = await refused(World())

    assert (refusal.code, refusal.organization) == (ProblemType.INVITATION_REQUIRED.value, "acme")


async def test_the_organization_that_invited_them_is_named() -> None:
    world = with_harbor(World())
    await world.invitations.add(
        Invitation(
            org_id=HARBOR,
            id=uuid.uuid4(),
            org_role=OrgRole.MEMBER,
            invited_by=uuid.uuid4(),
            expires_at=START + dt.timedelta(days=7),
            created_at=START,
            email="ana@example.org",
        )
    )
    member_of(world, HARBOR, subject="sub-ana-before")  # her email is a member's: the invitation needs a link

    refusal = await refused(world)

    assert (refusal.code, refusal.organization) == (ProblemType.LINK_REQUIRED.value, "harbor-studio")


async def test_an_organization_found_by_searching_the_deployment_is_never_named() -> None:
    world = Gated(required=True)
    with_harbor(world)
    # her one membership, found by searching her identities, in an organization that requires its provider
    world.identities.rows.append(deployment_identity(member_of(world, ORG)))

    refusal = await refused(world)

    assert (refusal.code, refusal.organization) == (ProblemType.PROVIDER_REQUIRED.value, None)
    assert (await refused(world, "acme")).organization == "acme", "the same organization, named, is named"


class Refusing(Signs):
    async def complete(self, under_way: LoginAttempt, claims: Any, *, replaces: uuid.UUID | None) -> Any:
        raise SignInRefused(
            "Ask an admin of this organization for an invitation.",
            slug=ProblemType.INVITATION_REQUIRED,
            reason=RefusalReason.NOT_A_MEMBER,
        )


async def test_a_sign_in_through_an_organizations_own_provider_names_that_organization() -> None:
    world = with_harbor(World())
    attempt = LoginAttempt.start(return_to=None, now=START, org_id=ORG, provider_id=PROVIDER)
    await world.attempts.put(attempt)

    with pytest.raises(SignInRefused) as raised:
        await handler(world, Refusing()).do_handle(
            CompleteConsoleLogin("req-1", "code-1", attempt.state, browser=attempt.browser_secret)
        )

    assert (raised.value.code, raised.value.organization) == (ProblemType.INVITATION_REQUIRED.value, "acme")


async def test_a_start_keeps_a_slug_no_organization_has_so_the_callback_can_answer_it() -> None:
    world = with_harbor(World())
    starts = StartConsoleLoginHandler(world.service, cast("ProviderSignIn", Signs()))

    await starts.do_handle(StartConsoleLogin("req-1", "/board", organization="nowhere-inc"))

    (attempt,) = world.attempts.rows.values()
    assert (attempt.organization, attempt.org_id) == ("nowhere-inc", None)
