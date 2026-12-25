"""Which memberships the chooser lists and the callback counts while organizations require their own provider (ADR
0049 decision 4 as amended, openapi ``listSignInOrganizations`` and ``consoleCallback``).

Ana signs in through the deployment provider with no organization named. Acme requires its Entra ID provider, which
is on, and names her a break-glass admin; Delta requires its own too; Beta has its provider on without requiring it;
Lumen has none.

- the chooser lists Beta and Lumen and leaves out Acme, her break-glass organization included, reading the policy
  only of an organization whose provider is on, in that organization's own unit;
- a required policy whose provider is off requires nothing;
- the callback counts the listable memberships: one ordinary membership beside a required one signs her straight
  in there; a required organization that is her only membership signs her in there with the ID token, where her
  second factor decides; every membership required, among several, is refused ``provider-required`` naming none.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Sequence
from typing import Any, cast

import pytest

from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.identity.application.console_login import ConsoleLoginService
from baton_server.identity.application.handlers import CompleteConsoleLoginHandler, ListSignInOrganizationsHandler
from baton_server.identity.application.messages import CompleteConsoleLogin, ListSignInOrganizations
from baton_server.identity.application.org_sign_in import SignInRefused
from baton_server.identity.application.ports import (
    IdentityMembership,
    InvitationRepository,
    LinkedVia,
    MemberIdentity,
    SignInPolicy,
    StoredProvider,
    TeamRepository,
)
from baton_server.identity.application.views import PendingSignInView, SignedInView, TestedView
from baton_server.identity.domain.console import SessionPurpose
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, Organization
from baton_server.identity.domain.providers import ProviderSettings, RefusalReason, identity_key
from baton_server.identity.domain.sign_in_policy import (
    Connection,
    IdentityProvider,
    ProviderStatus,
    SealedSecret,
    SecretField,
)
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.transactions import (
    TransactionSettings,
    bind_transaction_settings,
    current_transaction_settings,
)
from packages.server.tests.unit.identity.fakes import ConsoleSessions, Members, Organizations, identity_memberships
from packages.server.tests.unit.identity.test_console_login import ISSUER, ORG, ConsoleStarter, World
from packages.server.tests.unit.identity.test_sign_in_gate import Identities, Notices
from packages.server.tests.unit.shared.clock import START

ACME = ORG
BETA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000be7a")
DELTA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000de17")
LUMEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000107e")
NAMES = {BETA: ("beta", "Beta Labs"), DELTA: ("delta", "Delta Freight"), LUMEN: ("lumen", "Lumen")}


def _in_own_unit(org_id: uuid.UUID) -> bool:
    """Row-level security: an organization's sign-in settings are read only in that organization's unit."""
    bound = current_transaction_settings()
    return bound is not None and bound.org_id == org_id


class Policies:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, SignInPolicy] = {}
        self.read: list[uuid.UUID] = []

    async def get(self, org_id: uuid.UUID, *, moment: Any = None) -> SignInPolicy | None:
        if not _in_own_unit(org_id):
            return None
        self.read.append(org_id)
        return self.rows.get(org_id)


class Providers:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, IdentityProvider] = {}

    async def current(self, org_id: uuid.UUID) -> StoredProvider | None:
        found = self.rows.get(org_id) if _in_own_unit(org_id) else None
        return StoredProvider(found, uuid.uuid4(), START, 1) if found is not None else None


class ProviderIdentities(Identities):
    """``baton_memberships_for_identity``: each membership with its organization's provider while it is on."""

    def __init__(self, world: Deployment) -> None:
        super().__init__(world.state)
        self.world = world

    async def find(
        self, org_id: uuid.UUID, provider_id: uuid.UUID | None, issuer: str, subject: str
    ) -> MemberIdentity | None:
        return next(
            (
                row
                for row in self.rows
                if (row.org_id, row.provider_id, row.issuer, row.subject) == (org_id, provider_id, issuer, subject)
                and row.linked
            ),
            None,
        )

    async def memberships_for_identity(self, issuer: str, subject: str) -> Sequence[IdentityMembership]:
        providers = self.world.providers.rows
        return [
            dataclasses.replace(
                one,
                provider_id=provider.id
                if (provider := providers.get(one.org_id)) is not None and provider.status is ProviderStatus.ON
                else None,
            )
            for one in identity_memberships(self.state, self.rows, issuer, subject)
        ]


class Deployment(World):
    """Acme, Beta, Delta and Lumen; Ana is a member only where ``member_of`` makes her one."""

    def __init__(self) -> None:
        super().__init__()
        for org_id, (slug, name) in NAMES.items():
            self.state.organizations[org_id], _ = Organization.found(
                org_id=org_id, slug=slug, name=name, default_team_id=uuid.uuid4(), now=START
            )
        self.policies = Policies()
        self.providers = Providers()
        self.identities = ProviderIdentities(self)
        self.service = ConsoleLoginService(
            self.provider,
            self.attempts,
            self.pending,
            Organizations(self.state),
            Members(self.state),
            cast("InvitationRepository", self.invitations),
            cast("TeamRepository", self.teams),
            ConsoleSessions(self.state),
            self.service._journal,
            self.clock,
            ConsoleStarter(),
            BatonProperties(profile="test", public_url="https://baton.example.org"),
            self.projects,
            self.facts,
            self.identities,  # type: ignore[arg-type]
            self.policies,  # type: ignore[arg-type]
            self.providers,  # type: ignore[arg-type]
            Notices(),
        )

    def member_of(self, org_id: uuid.UUID, role: OrgRole = OrgRole.MEMBER) -> Member:
        member = Member(
            org_id=org_id,
            id=uuid.uuid4(),
            kind=MemberKind.PERSON,
            status=MemberStatus.ACTIVE,
            org_role=role,
            display_name="Ana",
            created_at=START,
            email="ana@example.org",
        )
        self.state.members[member.id] = member
        self.identities.rows.append(
            MemberIdentity(
                org_id=org_id,
                id=uuid.uuid4(),
                member_id=member.id,
                provider_id=None,
                issuer=ISSUER,
                subject="sub-ana",
                subject_hash=identity_key(ISSUER, "sub-ana"),
                linked_via=LinkedVia.SIGN_IN,
            )
        )
        return member

    def provider_of(
        self, org_id: uuid.UUID, *, required: bool, status: ProviderStatus = ProviderStatus.ON, break_glass: Any = ()
    ) -> None:
        sealed = SealedSecret(b"x", bytes(12), "k1", "abcd", None, START, SecretField.CLIENT_SECRET)
        settings = ProviderSettings.oidc(issuer=f"https://login.{org_id.hex[:8]}.test", client_id="baton")
        self.providers.rows[org_id] = IdentityProvider(
            org_id=org_id, id=uuid.uuid4(), name="Company sign-in", status=status, live=Connection(settings, sealed)
        )
        self.policies.rows[org_id] = SignInPolicy(
            required=required,
            suspend_after_days=7,
            version=1,
            required_since=START if required else None,
            break_glass_admins=tuple(break_glass),
        )

    async def callback(self, **claims: object) -> SignedInView | PendingSignInView | TestedView:
        """Ana's deployment provider sign-in with no organization named, through the callback."""
        started = await self.service.start("/board")
        state = started.location.split("state=")[1].split("&")[0]
        self.provider.claims = self.claims(self.attempts.rows[state].nonce, **claims)
        handler = CompleteConsoleLoginHandler(self.service, Organizations(self.state), ConsoleSessions(self.state))
        return await handler.do_handle(CompleteConsoleLogin("req-1", "code-1", state, browser=started.browser))


async def test_the_chooser_leaves_out_every_organization_that_requires_its_provider_a_break_glass_admins_too() -> None:
    world = Deployment()
    ana = world.member_of(ACME, OrgRole.ADMIN)
    world.member_of(BETA)
    world.member_of(LUMEN)
    world.provider_of(ACME, required=True, break_glass=[ana.id])
    world.provider_of(BETA, required=False)
    attempt = world.attempts.rows[(await world.service.start("/board")).location.split("state=")[1].split("&")[0]]
    pending = await world.service.hold(attempt, world.claims(attempt.nonce, amr=("otp",)))

    listed = await ListSignInOrganizationsHandler(world.service).do_handle(
        ListSignInOrganizations("req-1", pending.cookie)
    )

    assert [(one.slug, one.name) for one in listed.organizations] == [("beta", "Beta Labs"), ("lumen", "Lumen")]
    assert listed.email == "ana@example.org"
    assert world.policies.read == [ACME, BETA], "a policy is read only where the provider is on"


async def test_a_required_policy_whose_provider_is_off_requires_nothing() -> None:
    world = Deployment()
    world.provider_of(ACME, required=True, status=ProviderStatus.OFF)
    world.provider_of(BETA, required=False)
    world.provider_of(DELTA, required=True)

    requires: list[bool] = []
    for org_id in (ACME, BETA, DELTA):
        with bind_transaction_settings(TransactionSettings.system(org_id, "req-1")):
            requires.append(await world.service.requires_provider(org_id))

    assert requires == [False, False, True]


async def test_one_ordinary_membership_beside_a_required_one_signs_in_straight_there() -> None:
    world = Deployment()
    world.member_of(ACME)
    lumen = world.member_of(LUMEN)
    world.provider_of(ACME, required=True)

    signed = await world.callback()

    assert isinstance(signed, SignedInView)
    assert [(session.org_id, session.member_id) for session in world.state.console.values()] == [(LUMEN, lumen.id)]
    assert world.pending.rows == {}


@pytest.mark.parametrize(
    ("amr", "refusal"),
    [(("pwd", "otp"), None), (("pwd",), ProblemType.SECOND_FACTOR_REQUIRED)],
    ids=["with a second factor", "without one"],
)
async def test_a_required_organization_that_is_her_only_membership_decides_with_the_id_token(
    amr: tuple[str, ...], refusal: ProblemType | None
) -> None:
    world = Deployment()
    ana = world.member_of(ACME, OrgRole.ADMIN)
    world.member_of(DELTA).status = MemberStatus.DEACTIVATED  # a membership that is not active counts for nothing
    world.provider_of(ACME, required=True, break_glass=[ana.id])

    if refusal is None:
        assert isinstance(await world.callback(amr=amr), SignedInView)
        (session,) = world.state.console.values()
        assert (session.org_id, session.purpose) == (ACME, SessionPurpose.BREAK_GLASS)
    else:
        with pytest.raises(SignInRefused) as raised:
            await world.callback(amr=amr)
        assert (raised.value.code, raised.value.organization) == (refusal.value, None)
        assert world.state.console == {}
    assert world.pending.rows == {}


async def test_every_membership_requiring_its_provider_is_refused_provider_required_naming_none() -> None:
    world = Deployment()
    world.member_of(ACME)
    world.member_of(DELTA)
    world.provider_of(ACME, required=True)
    world.provider_of(DELTA, required=True)

    with pytest.raises(SignInRefused) as raised:
        await world.callback(amr=("otp",))

    assert (raised.value.code, raised.value.reason, raised.value.organization) == (
        ProblemType.PROVIDER_REQUIRED.value,
        RefusalReason.PROVIDER_REQUIRED,
        None,
    )
    assert world.pending.rows == {}
    assert world.state.console == {}
