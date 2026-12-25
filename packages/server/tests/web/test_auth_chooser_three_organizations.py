"""A person in several organizations of the deployment chooses one at sign-in (R17.7, D160, D180, D181, D235): the
server's side of the chooser, through pyfly's controllers and buses; every answer validates against
contracts/openapi.yaml. The console's sentence over this list is choose-organization.spec.ts."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest

from baton_server.identity.adapters.web.auth import AuthController
from baton_server.identity.application.console_login import ConsoleLoginService
from baton_server.identity.application.handlers import (
    ChooseSignInOrganizationHandler,
    CompleteConsoleLoginHandler,
    ListSignInOrganizationsHandler,
    StartConsoleLoginHandler,
)
from baton_server.identity.application.ports import ConsoleSessionStore, OrganizationRepository, PendingSignInStore
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, Organization
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.fakes import ConsoleSessions, Organizations, deployment_identity
from packages.server.tests.unit.identity.test_console_login import ISSUER, ORG
from packages.server.tests.unit.identity.test_console_login import World as SignInWorld
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.web.support import answer, web_client
from packages.server.tests.web.test_auth_organization_choice import Chooser, Pending, _choose, _cookies, _list
from packages.server.tests.web.test_auth_organization_choice import _callback as callback

LEA = "lea@acme.example"
FIREFLY = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e80")
HARBOR = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e81")
NORTHWIND = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e82")  # Lea is no member of it


@pytest.fixture
async def chooser() -> AsyncIterator[Chooser]:
    """Lea is an active member of Acme, Firefly Studio and Harbor Studio, her deployment provider identity linked in
    each; Northwind is another organization here."""
    world = SignInWorld(chooser=True)
    for org_id, slug, name in (
        (FIREFLY, "firefly-studio", "Firefly Studio"),
        (HARBOR, "harbor-studio", "Harbor Studio"),
        (NORTHWIND, "northwind", "Northwind"),
    ):
        organization, _ = Organization.found(
            org_id=org_id, slug=slug, name=name, default_team_id=uuid.uuid4(), now=START
        )
        world.state.organizations[org_id] = organization
    world.invitations.rows.clear()
    for org_id in (ORG, FIREFLY, HARBOR):
        member = Member(
            org_id=org_id,
            id=uuid.uuid4(),
            kind=MemberKind.PERSON,
            status=MemberStatus.ACTIVE,
            org_role=OrgRole.MEMBER,
            display_name="Lea Park",
            created_at=START,
            email=LEA,
            oidc_issuer=ISSUER,
            oidc_subject="sub-lea",
        )
        world.state.members[member.id] = member
        linked = deployment_identity(member)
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


async def test_a_person_of_three_organizations_reads_them_chooses_one_and_two_wrong_slugs_get_the_same_403(
    chooser: Chooser,
) -> None:
    """AC-364: lea@acme.example is a member of 3 organizations on the deployment. When Lea signs in to the console,
    and then asks the chooser for a slug that does not exist and for one where she is not a member, the chooser says
    "You signed in as lea@acme.example, who belongs to 3 organizations here." (its sentence over this list, in
    choose-organization.spec.ts) and signs her in to the one she picks; the two other requests answer the same 403."""
    cookies = _cookies(callback(chooser, email=LEA, subject="sub-lea", name="Lea Park"))
    pending = Pending(cookies["baton_signin"][0], cookies["baton_csrf"][0])
    assert chooser.world.state.console == {}  # several organizations: no session before the choice

    listed = answer(_list(chooser, pending.secret), "listSignInOrganizations", 200)
    unknown = answer(_choose(chooser, pending, "nowhere-inc"), "chooseSignInOrganization", 403)
    stranger = answer(_choose(chooser, pending, "northwind"), "chooseSignInOrganization", 403)
    chosen = answer(_choose(chooser, pending, "firefly-studio"), "chooseSignInOrganization", 200)

    assert listed == {
        "items": [
            {"slug": "acme", "name": "Acme"},
            {"slug": "firefly-studio", "name": "Firefly Studio"},
            {"slug": "harbor-studio", "name": "Harbor Studio"},
        ],
        "email": LEA,
    }
    assert {**unknown, "instance": None} == {**stranger, "instance": None}
    assert chosen["organization"] == {"slug": "firefly-studio", "name": "Firefly Studio"}
    (session,) = chooser.world.state.console.values()
    assert session.org_id == FIREFLY
