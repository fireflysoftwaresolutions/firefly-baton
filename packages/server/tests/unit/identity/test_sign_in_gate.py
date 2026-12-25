"""The deployment provider's sign-in while an organization requires its own (ADR 0049 decisions 3 and 9, R61.8).

- a member who is no break-glass admin is refused ``provider-required``, and nobody joins;
- a break-glass admin without a second factor is refused ``second-factor-required``;
- with ``amr`` holding ``otp`` they get a 1-hour break-glass session, journaled, and every admin is told;
- a choice from the chooser keeps no second factor, so it is refused too;
- a member is found through her linked deployment provider identity only, never her member's ``oidc_*``, and each
  sign-in is recorded on that identity;
- a new identity with a member's verified email joins nobody (``link-required``);
- a member who signs in the old way to follow their own open identity link gets a link-only session while the
  provider is required; another member's link, or one expired, gets none (D296).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Sequence
from typing import Any, cast

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.oidc.provider import id_token_claims
from baton_server.identity.application.console_login import (
    Choice,
    ConsoleLoginService,
    SignedIn,
    deployment_refusal,
    link_page,
)
from baton_server.identity.application.org_sign_in import SignInRefused
from baton_server.identity.application.ports import (
    IdentityLink,
    IdentityMembership,
    InvitationRepository,
    LinkState,
    MemberIdentity,
    SignInPolicy,
    StoredProvider,
    TeamRepository,
    UnlinkReason,
)
from baton_server.identity.application.views import SignInOrganization
from baton_server.identity.domain.console import SessionPurpose
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.identity.domain.providers import ProviderSettings, RefusalReason
from baton_server.identity.domain.sign_in_policy import (
    Connection,
    IdentityProvider,
    ProviderStatus,
    SealedSecret,
    SecretField,
)
from baton_server.identity.domain.teams import Invitation
from baton_server.shared.kernel.errors import Forbidden, Unauthorized, ValidationFailed
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.fakes import (
    ConsoleSessions,
    Members,
    MemoryIdentity,
    Organizations,
    deployment_identity,
    identity_memberships,
)
from packages.server.tests.unit.identity.test_console_login import ISSUER, ORG, ConsoleStarter, World
from packages.server.tests.unit.shared.clock import START

ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
PROVIDER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000d1")


class Policies:
    def __init__(self, policy: SignInPolicy) -> None:
        self.policy = policy

    async def get(self, org_id: uuid.UUID, *, moment: Any = None) -> SignInPolicy | None:
        return self.policy

    async def save(self, org_id: uuid.UUID, policy: SignInPolicy, based_on: int) -> None:
        self.policy = policy

    async def forget_break_glass_admin(self, org_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        return False


class Providers:
    def __init__(self, status: ProviderStatus) -> None:
        sealed = SealedSecret(b"x", bytes(12), "k1", "abcd", None, START, SecretField.CLIENT_SECRET)
        self.provider = IdentityProvider(
            org_id=ORG,
            id=PROVIDER,
            name="Acme Entra ID",
            status=status,
            live=Connection(ProviderSettings.oidc(issuer="https://login.acme.test", client_id="baton"), sealed),
        )

    async def current(self, org_id: uuid.UUID) -> StoredProvider | None:
        return StoredProvider(self.provider, ANA, START, 1)


class Identities:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state
        self.rows: list[MemberIdentity] = []
        self.signed_in: list[uuid.UUID] = []

    async def find(
        self, org_id: uuid.UUID, provider_id: uuid.UUID | None, issuer: str, subject: str
    ) -> MemberIdentity | None:
        return next(
            (
                row
                for row in self.rows
                if (row.provider_id, row.issuer, row.subject) == (provider_id, issuer, subject) and row.linked
            ),
            None,
        )

    async def add(self, identity: MemberIdentity) -> bool:
        self.rows.append(identity)
        return True

    async def record_sign_in(self, org_id: uuid.UUID, identity_id: uuid.UUID) -> None:
        self.signed_in.append(identity_id)

    async def memberships_for_identity(self, issuer: str, subject: str) -> Sequence[IdentityMembership]:
        return identity_memberships(self.state, self.rows, issuer, subject)


class Notices:
    def __init__(self) -> None:
        self.told: list[tuple[tuple[uuid.UUID, ...], str]] = []

    async def tell(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, summary: str, ref_type: str, ref_id: str
    ) -> None:
        self.told.append((tuple(member_ids), summary))


class Links:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, IdentityLink] = {}

    async def get(self, org_id: uuid.UUID, link_id: uuid.UUID, *, moment: Any = None) -> IdentityLink | None:
        return self.rows.get(link_id)


class Gated(World):
    def __init__(
        self, *, required: bool, break_glass: Sequence[uuid.UUID] = (), status: ProviderStatus = ProviderStatus.ON
    ) -> None:
        super().__init__()
        self.identities = Identities(self.state)
        self.notices = Notices()
        self.links = Links()
        policy = SignInPolicy(
            required=required,
            suspend_after_days=7,
            version=1,
            required_since=None,
            break_glass_admins=tuple(break_glass),
        )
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
            Policies(policy),
            Providers(status),  # type: ignore[arg-type]
            self.notices,
            self.links,  # type: ignore[arg-type]
        )

    def admin(self, role: OrgRole = OrgRole.ADMIN, *, linked: bool = True) -> Member:
        """Ana, with her deployment provider identity linked as the backfill of ``member_identities`` links it,
        unless ``linked`` is False."""
        member = Member(
            ORG,
            ANA,
            MemberKind.PERSON,
            MemberStatus.ACTIVE,
            role,
            "Ana Ruiz",
            START,
            email="ana@example.org",
            oidc_issuer=ISSUER,
            oidc_subject="sub-ana",
        )
        self.state.members[ANA] = member
        if linked:
            self.identities.rows.append(deployment_identity(member))
        return member

    def journaled(self) -> list[str]:
        return [entry.type for entries in self.journal_store.entries_by_chain.values() for entry in entries]


async def refusal(world: Gated, **claims: object) -> SignInRefused:
    with pytest.raises(SignInRefused) as raised:
        await world.sign_in(**claims)
    return raised.value


async def test_a_member_who_is_no_break_glass_admin_is_refused_while_the_provider_is_required() -> None:
    world = Gated(required=True)
    world.admin()

    refused = await refusal(world, amr=("otp",))

    assert (refused.code, refused.reason, refused.member_id) == (
        ProblemType.PROVIDER_REQUIRED.value,
        RefusalReason.PROVIDER_REQUIRED,
        ANA,
    )
    assert world.state.console == {}


async def test_a_person_with_an_invitation_does_not_join_while_the_provider_is_required() -> None:
    world = Gated(required=True)
    await world.invitations.add(
        Invitation(
            org_id=ORG,
            id=uuid.uuid4(),
            org_role=OrgRole.MEMBER,
            invited_by=uuid.uuid4(),
            expires_at=START + dt.timedelta(days=7),
            created_at=START,
            email="ben@example.org",
        )
    )

    refused = await refusal(world, subject="sub-ben", email="ben@example.org")

    assert (refused.reason, refused.member_id) == (RefusalReason.PROVIDER_REQUIRED, None)
    assert world.state.members == {}


async def test_a_break_glass_admin_needs_a_second_factor() -> None:
    world = Gated(required=True, break_glass=[ANA])
    world.admin()

    refused = await refusal(world, amr=("pwd",))

    assert (refused.code, refused.reason) == (
        ProblemType.SECOND_FACTOR_REQUIRED.value,
        RefusalReason.SECOND_FACTOR_REQUIRED,
    )


async def test_a_break_glass_admin_with_a_second_factor_gets_an_hour_and_every_admin_is_told() -> None:
    world = Gated(required=True, break_glass=[ANA])
    world.admin()

    signed = await world.sign_in(amr=("pwd", "otp"))

    assert signed.session.purpose is SessionPurpose.BREAK_GLASS
    assert signed.session.expires_at - signed.session.created_at == dt.timedelta(hours=1)
    assert "member.break_glass_signed_in" in world.journaled()
    assert [ids for ids, _ in world.notices.told] == [(ANA,)]


async def test_while_the_provider_is_off_the_requirement_signs_in_everyone_as_before() -> None:
    world = Gated(required=True, status=ProviderStatus.OFF)
    world.admin()

    signed = await world.sign_in()

    assert signed.session.purpose is SessionPurpose.FULL


async def test_each_sign_in_is_recorded_on_the_linked_deployment_identity_and_links_nothing_more() -> None:
    world = Gated(required=False)
    world.admin()
    (identity,) = world.identities.rows

    first = await world.sign_in()
    second = await world.sign_in()

    assert world.identities.rows == [identity]
    assert first.session.identity_id == second.session.identity_id == identity.id
    assert world.identities.signed_in == [identity.id, identity.id]
    assert "member.identity_linked" not in world.journaled()


async def test_a_member_whose_deployment_identity_is_unlinked_is_not_found_through_her_member_row() -> None:
    """Ana's member row still names her deployment provider identity in ``oidc_issuer`` and ``oidc_subject``, but
    an admin unlinked it: the sign-in finds nobody, opens no session and links nothing."""
    world = Gated(required=False)
    world.identities.rows.append(
        dataclasses.replace(
            deployment_identity(world.admin(linked=False)), unlinked_at=START, unlinked_reason=UnlinkReason.ADMIN
        )
    )

    refused = await refusal(world)

    assert (refused.code, refused.reason) == (ProblemType.INVITATION_REQUIRED.value, RefusalReason.NOT_A_MEMBER)
    assert not await world.service.admits(ORG, world.claims("nonce"))
    assert world.state.console == {}
    assert [row.linked for row in world.identities.rows] == [False]


async def test_a_new_identity_with_a_members_verified_email_joins_nobody() -> None:
    world = Gated(required=False)
    world.admin()
    await world.invitations.add(
        Invitation(
            org_id=ORG,
            id=uuid.uuid4(),
            org_role=OrgRole.MEMBER,
            invited_by=uuid.uuid4(),
            expires_at=START + dt.timedelta(days=7),
            created_at=START,
            email="ana@example.org",
        )
    )

    refused = await refusal(world, subject="sub-other", email="ANA@example.org")

    assert (refused.code, refused.reason, refused.member_id) == (
        ProblemType.LINK_REQUIRED.value,
        RefusalReason.EMAIL_OF_MEMBER,
        ANA,
    )
    assert list(world.state.members) == [ANA]


async def test_a_choice_from_the_chooser_keeps_no_second_factor_and_is_refused_while_required() -> None:
    world = Gated(required=True, break_glass=[ANA])
    world.admin()
    started = await world.service.start("/board")
    attempt = await world.take(started.location.split("state=")[1].split("&")[0], started.browser)
    pending = await world.service.hold(attempt, world.claims(attempt.nonce, amr=("otp",)))
    choice = Choice(ORG, ANA, SignInOrganization("acme", "Acme"), ISSUER, "sub-ana")

    with pytest.raises(SignInRefused) as raised:
        await world.service.open_chosen(pending.cookie, choice)

    assert (raised.value.code, raised.value.reason) == (
        ProblemType.PROVIDER_REQUIRED.value,
        RefusalReason.PROVIDER_REQUIRED,
    ), "a break-glass admin's choice too: she signs in with the organization named"
    assert world.state.console == {}


async def test_a_choice_opens_no_session_once_its_deployment_identity_is_unlinked() -> None:
    """The choice reads Ana's deployment provider identity, not her member's ``oidc_issuer`` and ``oidc_subject``:
    an admin who unlinks that identity after the chooser listed Acme leaves the choice nothing to open."""
    world = Gated(required=False)
    linked = deployment_identity(world.admin(linked=False))
    world.identities.rows.append(dataclasses.replace(linked, unlinked_at=START, unlinked_reason=UnlinkReason.ADMIN))
    started = await world.service.start("/board")
    attempt = await world.take(started.location.split("state=")[1].split("&")[0], started.browser)
    pending = await world.service.hold(attempt, world.claims(attempt.nonce))
    choice = Choice(ORG, ANA, SignInOrganization("acme", "Acme"), ISSUER, "sub-ana")

    with pytest.raises(Forbidden) as raised:
        await world.service.open_chosen(pending.cookie, choice)

    assert raised.value.slug is ProblemType.MEMBERSHIP_INACTIVE
    assert world.state.console == {}


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"audience": ("another-app",), "authorized_party": None}, RefusalReason.AUDIENCE),
        ({"expires_at": START - dt.timedelta(minutes=1)}, RefusalReason.EXPIRED),
        ({"issuer": "https://elsewhere.example"}, RefusalReason.ISSUER),
    ],
)
async def test_a_deployment_provider_token_check_is_refused_with_its_reason_word(
    changes: dict[str, object], reason: RefusalReason
) -> None:
    world = Gated(required=False)
    started = await world.service.start("/board")
    attempt = await world.take(started.location.split("state=")[1].split("&")[0], started.browser)
    world.provider.claims = world.claims(attempt.nonce, **changes)

    with pytest.raises(ValidationFailed) as failed:
        await world.service.verify(attempt, await world.service.exchange(attempt, "code-1"))

    assert deployment_refusal(failed.value).reason is reason


def test_an_id_token_without_a_subject_is_refused_as_subject() -> None:
    with pytest.raises(Unauthorized) as failed:
        id_token_claims({"iss": ISSUER, "aud": "baton-console", "exp": 2_000_000_000})

    assert deployment_refusal(failed.value).reason is RefusalReason.SUBJECT


def link_of(member_id: uuid.UUID, *, expires_at: dt.datetime, state: LinkState = LinkState.OPEN) -> IdentityLink:
    return IdentityLink(
        org_id=ORG,
        id=uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0"),
        member_id=member_id,
        provider_id=PROVIDER,
        created_by_member_id=member_id,
        reason_text_id=uuid.uuid4(),
        expires_at=expires_at,
        state=state,
    )


async def follow(world: Gated, link: IdentityLink) -> SignedIn:
    """The old-way sign-in ``consoleLogin?link=`` starts: the deployment provider, back to the link's page."""
    world.links.rows[link.id] = link
    started = await world.service.start(link_page(encode("lnk", link.id)))
    attempt = await world.take(started.location.split("state=")[1].split("&")[0], started.browser)
    world.provider.claims = world.claims(attempt.nonce)
    claims = await world.service.verify(attempt, await world.service.exchange(attempt, "code-1"))
    return await world.service.sign_in(ORG, attempt, claims)


async def test_a_member_following_their_own_open_link_gets_a_link_only_session_while_required() -> None:
    world = Gated(required=True)
    world.admin()

    signed = await follow(world, link_of(ANA, expires_at=START + dt.timedelta(days=7)))

    assert signed.session.purpose is SessionPurpose.LINK_ONLY
    assert signed.session.expires_at <= START + dt.timedelta(hours=1)
    assert signed.return_to.startswith("/link/lnk_")


@pytest.mark.parametrize(
    "link",
    [
        link_of(uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0"), expires_at=START + dt.timedelta(days=7)),
        link_of(ANA, expires_at=START),
        link_of(ANA, expires_at=START + dt.timedelta(days=7), state=LinkState.USED),
    ],
    ids=["another members link", "expired", "used"],
)
async def test_any_other_link_gets_no_session_while_required(link: IdentityLink) -> None:
    world = Gated(required=True)
    world.admin()

    with pytest.raises(SignInRefused) as refused:
        await follow(world, link)

    assert refused.value.reason is RefusalReason.PROVIDER_REQUIRED
    assert world.state.console == {}


def test_consolelogin_link_takes_only_a_link_id() -> None:
    with pytest.raises(ValidationFailed):
        link_page("../admin")


async def test_a_choice_opens_no_session_once_its_deployment_identity_links_another_member() -> None:
    """After the chooser listed Acme, the deployment provider identity Ana signed in with came to link Ben, another
    active member of Acme: the choice names Ana's member, which that identity no longer links, so it opens nothing
    for either of them and records no sign-in."""
    world = Gated(required=False)
    ana = world.admin()
    ben = dataclasses.replace(
        ana, id=uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0"), display_name="Ben Okafor", email="ben@example.org"
    )
    world.state.members[ben.id] = ben
    started = await world.service.start("/board")
    attempt = await world.take(started.location.split("state=")[1].split("&")[0], started.browser)
    pending = await world.service.hold(attempt, world.claims(attempt.nonce))
    (identity,) = world.identities.rows
    world.identities.rows[0] = dataclasses.replace(identity, member_id=ben.id)
    choice = Choice(ORG, ANA, SignInOrganization("acme", "Acme"), ISSUER, "sub-ana")

    with pytest.raises(Forbidden) as raised:
        await world.service.open_chosen(pending.cookie, choice)

    assert raised.value.slug is ProblemType.MEMBERSHIP_INACTIVE
    assert world.state.console == {}
    assert world.identities.signed_in == []
