"""Console sign-in through the backend for frontend (C-BE-03, C-BE-04, AB-19)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import cast

import pytest

from baton_server.configuration import BatonProperties
from baton_server.identity.application.console_login import ConsoleLoginService, SignedIn
from baton_server.identity.application.ports import (
    InvitationRepository,
    LoginAttemptStore,
    MemberIdentityRepository,
    TeamProject,
    TeamRepository,
)
from baton_server.identity.domain.console import IdTokenClaims, LoginAttempt
from baton_server.identity.domain.joining import email_key
from baton_server.identity.domain.organization import Organization, TeamRole
from baton_server.identity.domain.teams import Invitation, TeamMembership
from baton_server.journal.application.api import Journal
from baton_server.portfolio.domain.events import ProjectAccessChanged
from baton_server.shared.kernel.errors import Forbidden, Unauthorized, ValidationFailed
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.fakes import (
    ConsoleSessions,
    Members,
    MemoryIdentity,
    Organizations,
    PendingSignIns,
    Projects,
    SignInIdentities,
)
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import START, FixedClock

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ISSUER = "https://id.example.org/realms/firefly"


class Provider:
    issuer = ISSUER
    client_id = "baton-console"

    def __init__(self) -> None:
        self.claims: IdTokenClaims | None = None

    async def authorization_url(self, attempt: LoginAttempt, *, redirect_uri: str) -> str:
        max_age = f"&max_age={attempt.max_age_seconds}" if attempt.max_age_seconds is not None else ""
        return (
            f"{ISSUER}/auth?state={attempt.state}&code_challenge={attempt.code_challenge}"
            f"&redirect_uri={redirect_uri}{max_age}"
        )

    async def exchange(self, code: str, *, code_verifier: str, redirect_uri: str) -> IdTokenClaims:
        assert self.claims is not None
        return self.claims


class Attempts:
    def __init__(self) -> None:
        self.rows: dict[str, LoginAttempt] = {}

    async def put(self, attempt: LoginAttempt) -> None:
        self.rows[attempt.state] = attempt

    async def take(self, state: str) -> LoginAttempt | None:
        return self.rows.pop(state, None)


class Invitations:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Invitation] = {}
        self.accepted: set[uuid.UUID] = set()

    async def find_open_for(
        self, org_id: uuid.UUID, *, email: str | None, issuer: str, subject: str
    ) -> Invitation | None:
        for invitation in self.rows.values():
            if invitation.id in self.accepted or invitation.org_id != org_id:
                continue
            if invitation.oidc_subject is not None and (invitation.oidc_issuer, invitation.oidc_subject) == (
                issuer,
                subject,
            ):
                return invitation
            if invitation.email is not None and email_key(invitation.email) == email_key(email):
                return invitation
        return None

    async def add(self, invitation: Invitation) -> None:
        self.rows[invitation.id] = invitation

    async def accept(self, org_id: uuid.UUID, invitation_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime) -> bool:
        if invitation_id in self.accepted:
            return False
        self.accepted.add(invitation_id)
        return True

    async def list_open(self, org_id: uuid.UUID, page: PageRequest) -> Page[Invitation]:
        return Page([i for i in self.rows.values() if i.id not in self.accepted], None)

    async def delete(self, org_id: uuid.UUID, invitation_id: uuid.UUID) -> bool:
        return self.rows.pop(invitation_id, None) is not None


class Teams:
    def __init__(self) -> None:
        self.memberships: list[TeamMembership] = []

    async def put_member(self, org_id: uuid.UUID, membership: TeamMembership) -> None:
        self.memberships.append(membership)


class ConsoleStarter:
    async def start_console_session(self, org_id: uuid.UUID, member_id: uuid.UUID) -> uuid.UUID:
        return uuid.uuid4()

    async def end_console_session(self, org_id: uuid.UUID, session_id: uuid.UUID, *, replaced: bool = False) -> None:
        return None


class World:
    def __init__(
        self, clock: FixedClock | None = None, attempts: LoginAttemptStore | None = None, *, chooser: bool = False
    ) -> None:
        """``attempts`` replaces the in-memory store (``self.attempts``) with another, such as PostgreSQL's.
        ``chooser`` gives the service the in-memory ``member_identities`` (``self.identities``) that the organization
        chooser reads, so each member who may choose needs their deployment provider identity there."""
        self.clock = clock or FixedClock()
        self.state = MemoryIdentity()
        self.identities = SignInIdentities(self.state)
        organization, _ = Organization.found(
            org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=START
        )
        self.organization = organization
        self.state.organizations[ORG] = organization
        self.provider = Provider()
        self.attempts = Attempts()
        self.pending = PendingSignIns(self.state, self.clock)
        self.invitations = Invitations()
        self.teams = Teams()
        self.projects = Projects()
        self.facts = FactBus()
        store = MemoryJournal()
        self.journal_store = store
        journal = Journal(store, self.clock, reader=store, texts=store, text_writer=store)

        self.service = ConsoleLoginService(
            self.provider,
            attempts if attempts is not None else self.attempts,
            self.pending,
            Organizations(self.state),
            Members(self.state),
            cast("InvitationRepository", self.invitations),  # the sign-in's reads and the acceptance only
            cast("TeamRepository", self.teams),  # adding a member only
            ConsoleSessions(self.state),
            journal,
            self.clock,
            ConsoleStarter(),
            BatonProperties(profile="test", public_url="https://baton.example.org"),
            projects=self.projects,
            facts=self.facts,
            # the console sign-in's reads and links only
            identities=cast("MemberIdentityRepository", self.identities) if chooser else None,
        )

    def claims(self, nonce: str, **changes: object) -> IdTokenClaims:
        values: dict[str, object] = {
            "issuer": ISSUER,
            "subject": "sub-ana",
            "audience": ("baton-console",),
            "authorized_party": "baton-console",
            "expires_at": START + dt.timedelta(minutes=5),
            "issued_at": START,
            "nonce": nonce,
            "auth_time": START,
            "email": "ana@example.org",
            "email_verified": True,
            "name": "Ana",
        }
        values.update(changes)
        return IdTokenClaims(**values)  # type: ignore[arg-type]

    async def take(self, state: str, browser: str | None) -> LoginAttempt:
        """The callback's two steps on the attempt: taken, then accepted for ``browser``."""
        return await self.service.accept_attempt(await self.service.take_attempt(state), browser)

    async def sign_in(self, **changes: object) -> SignedIn:
        started = await self.service.start("/board")
        state = started.location.split("state=")[1].split("&")[0]
        attempt = await self.take(state, started.browser)
        self.provider.claims = self.claims(attempt.nonce, **changes)
        claims = await self.service.verify(attempt, await self.service.exchange(attempt, "code-1"))
        return await self.service.sign_in(ORG, attempt, claims)


async def test_the_callback_state_is_single_use() -> None:
    world = World()
    started = await world.service.start("/board")
    state = started.location.split("state=")[1].split("&")[0]
    await world.take(state, started.browser)
    with pytest.raises(Unauthorized):
        await world.take(state, started.browser)
    with pytest.raises(Unauthorized):
        await world.take("forged-state", started.browser)


async def test_an_absolute_return_path_returns_to_the_start_page() -> None:
    world = World()
    started = await world.service.start("https://evil.test/")
    attempt = world.attempts.rows[started.location.split("state=")[1].split("&")[0]]
    assert attempt.return_to == "/"


async def test_a_wrong_nonce_is_refused() -> None:
    world = World()
    started = await world.service.start(None)
    attempt = await world.take(started.location.split("state=")[1].split("&")[0], started.browser)
    world.provider.claims = world.claims("another-nonce")
    with pytest.raises(ValidationFailed):
        await world.service.verify(attempt, await world.service.exchange(attempt, "code-1"))


async def test_nobody_joins_without_an_invitation() -> None:
    world = World()
    with pytest.raises(Forbidden):
        await world.sign_in()


async def test_an_invitation_needs_a_verified_email() -> None:
    world = World()
    await world.invitations.add(
        Invitation(
            org_id=ORG,
            id=uuid.uuid4(),
            org_role=OrgRole.ADMIN,
            invited_by=uuid.uuid4(),
            expires_at=START + dt.timedelta(days=7),
            created_at=START,
            email="ana@example.org",
        )
    )
    with pytest.raises(Forbidden):
        await world.sign_in(email_verified=False)
    assert world.state.members == {}
    signed = await world.sign_in()
    assert signed.joined
    assert signed.return_to == "/board"
    member = world.state.members[signed.session.member_id]
    assert member.org_role is OrgRole.ADMIN
    assert "member.joined" in [e.type for entries in world.journal_store.entries_by_chain.values() for e in entries]


async def test_the_bootstrap_admin_joins_as_lead_of_the_default_team() -> None:
    world = World()
    await world.invitations.add(
        Invitation(
            org_id=ORG,
            id=uuid.uuid4(),
            org_role=OrgRole.ADMIN,
            invited_by=None,
            expires_at=START + dt.timedelta(days=30),
            created_at=START,
            oidc_issuer=ISSUER,
            oidc_subject="sub-ana",
        )
    )
    signed = await world.sign_in(email_verified=False)
    assert world.teams.memberships == [
        TeamMembership(world.organization.default_team_id, signed.session.member_id, TeamRole.LEAD)
    ]
    joined = [
        e for entries in world.journal_store.entries_by_chain.values() for e in entries if e.type == "member.joined"
    ]
    assert joined[0].payload == {"via": "bootstrap"}


async def test_a_second_sign_in_finds_the_member_and_opens_a_new_session() -> None:
    world = World()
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
    first = await world.sign_in()
    second = await world.sign_in()
    assert not second.joined
    assert second.session.member_id == first.session.member_id
    assert second.session.id != first.session.id
    assert second.cookie != first.cookie


def _access_changes(world: World) -> list[ProjectAccessChanged]:
    seen: list[ProjectAccessChanged] = []

    async def capture(fact: ProjectAccessChanged) -> None:
        seen.append(fact)

    world.facts.subscribe(ProjectAccessChanged, capture)
    return seen


async def test_a_person_invited_to_a_team_as_its_lead_has_each_of_its_projects_check_its_roles() -> None:
    """Joining a team at the first sign-in changes who holds a role in each of its projects, as any change of the
    team's members does: the step approval requests there ask the new lead (R37.13)."""
    world = World()
    team, study, survey = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    world.projects.owned[team] = [
        TeamProject(study, "acme/market-study", False),
        TeamProject(survey, "acme/survey", False),
    ]
    await world.invitations.add(
        Invitation(
            org_id=ORG,
            id=uuid.uuid4(),
            org_role=OrgRole.MEMBER,
            invited_by=uuid.uuid4(),
            expires_at=START + dt.timedelta(days=7),
            created_at=START,
            email="ana@example.org",
            team_id=team,
            team_role=TeamRole.LEAD,
        )
    )
    seen = _access_changes(world)

    signed = await world.sign_in()

    assert world.teams.memberships == [TeamMembership(team, signed.session.member_id, TeamRole.LEAD)]
    assert seen == [ProjectAccessChanged(ORG, study), ProjectAccessChanged(ORG, survey)]


async def test_a_person_the_provider_group_lets_join_has_the_default_teams_projects_check_their_roles() -> None:
    world = World()
    world.organization.member_auto_join_group = "baton-users"
    study = uuid.uuid4()
    world.projects.owned[world.organization.default_team_id] = [TeamProject(study, "acme/market-study", False)]
    seen = _access_changes(world)

    await world.sign_in(groups=("baton-users",))

    assert seen == [ProjectAccessChanged(ORG, study)]


async def test_members_of_the_provider_group_join_the_default_team() -> None:
    world = World()
    world.organization.member_auto_join_group = "baton-users"
    signed = await world.sign_in(groups=("baton-users",))
    assert signed.joined
    assert world.teams.memberships[0].role is TeamRole.MEMBER
