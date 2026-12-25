"""OAuth connectors at /mcp against in-memory ports: a verified sign-in becomes the member's connector principal,
its device and agent are made at the first call, the revocation watermark holds, and the surface switches apply
(contracts/mcp-auth.md "Token validation"; R38.6, C-SE-04, C-BE-06, AB-23)."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.identity.application.authentication import PrincipalCache
from baton_server.identity.application.connectors import ConnectorSignIn, ConnectorTokenAuthenticator, vendor_of
from baton_server.identity.application.devices import DeviceService
from baton_server.identity.application.jobs import ConnectorTokenExpiryNotices, notice_window
from baton_server.identity.domain.devices import ConnectorAuth, DeviceKind
from baton_server.identity.domain.events import ConnectorTokenExpiring, DeviceRegistered
from baton_server.identity.domain.organization import MemberStatus, Organization
from baton_server.identity.domain.tokens import MAX_LIFETIME, RevocationReason, TokenKind, generate_token, new_token
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import DeviceLabel, TrustLevel
from baton_server.shared.kernel.errors import Forbidden, Unauthorized
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import (
    Principal,
    PrincipalKind,
    RefusedCaller,
    Scope,
    Surface,
    refused_caller_of,
)
from packages.server.tests.unit.identity.fakes import (
    Agents,
    Devices,
    Members,
    MemoryIdentity,
    Notifier,
    Organizations,
    Teams,
    Tokens,
    Watermarks,
    active_member,
    deployment_identity,
)
from packages.server.tests.unit.identity.test_identity_services import World as Accounts
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import START, FixedClock
from packages.server.tests.unit.shared.transactions import active_transactions

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
ISSUER = "https://id.example/realms/baton"
CHATGPT_CLIENT = "7c0e9f1a-2b3c-4d5e-8f60-718293a4b5c6"


class Directory:
    """The authorization server's clients: redirect URIs by client id, and how often baton asked."""

    def __init__(self, clients: dict[str, tuple[str, ...]] | None = None) -> None:
        self.clients = clients or {}
        self.asked: list[str] = []

    async def redirect_uris(self, client_id: str) -> tuple[str, ...] | None:
        self.asked.append(client_id)
        return self.clients.get(client_id)


class World:
    def __init__(self, directory: Directory | None = None) -> None:
        self.state = MemoryIdentity()
        self.clock = FixedClock()
        self.transactions = active_transactions()
        self.journal_store = MemoryJournal()
        self.journal = Journal(
            self.journal_store,
            self.clock,
            reader=self.journal_store,
            texts=self.journal_store,
            text_writer=self.journal_store,
        )
        self.facts = FactBus()
        self.announced: list[DeviceRegistered] = []
        self.facts.subscribe(DeviceRegistered, self._announce)
        organization, _ = Organization.found(
            org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=START
        )
        organization.surfaces[Surface.CLAUDE_CONNECTORS] = True
        organization.surfaces[Surface.CHATGPT_APP] = True
        self.state.organizations[ORG] = organization
        ana = active_member(ORG, ANA, START)
        self.state.members[ANA] = ana
        self.directory = directory or Directory()
        self.ticks = 0.0
        self.cache = PrincipalCache(monotonic=lambda: self.ticks)
        self.members = Members(self.state)
        self.devices = Devices(self.state)
        self.watermarks = Watermarks(self.state)
        self.connectors = ConnectorTokenAuthenticator(
            Organizations(self.state),
            self.members,
            self.devices,
            Agents(self.state),
            self.watermarks,
            self.directory,
            self.journal,
            self.facts,
            self.clock,
            self.cache,
        )

    async def _announce(self, fact: DeviceRegistered) -> None:
        self.announced.append(fact)

    def journaled(self) -> list[str]:
        return [entry.type for entries in self.journal_store.entries_by_chain.values() for entry in entries]

    async def connect(self, sign_in: ConnectorSignIn, network: str | None = "198.51.100.0/24") -> Principal:
        return await self.connectors.authenticate(sign_in, "req-1", network)


def signed_in(
    client_id: str = "baton-claude-code",
    *,
    at: dt.datetime = START,
    scopes: frozenset[Scope] = frozenset({Scope.READ, Scope.CLAIMS}),
    member: uuid.UUID = ANA,
) -> ConnectorSignIn:
    return ConnectorSignIn(issuer=ISSUER, member_id=member, client_id=client_id, auth_time=at, scopes=scopes)


async def test_the_first_call_creates_the_members_connector_device_and_agent_and_announces_it() -> None:
    world = World()

    principal = await world.connect(signed_in())

    (device,) = world.state.devices.values()
    (agent,) = world.state.agents.values()
    assert (device.kind, device.connector_auth, device.mcp_client_id, device.connector_host) == (
        DeviceKind.CONNECTOR,
        ConnectorAuth.OAUTH,
        "baton-claude-code",
        "claude-code",
    )
    assert (agent.host_kind, agent.member_id) == ("mcp:claude-code", ANA)
    assert principal == Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
        trust=TrustLevel.MCP_CONNECTOR,
        surface=Surface.LOCAL,
        member_id=ANA,
        agent_id=agent.id,
        device_id=device.id,
        device_label=DeviceLabel.CONNECTOR,
        token_kind="oauth",  # noqa: S106 - the connector token kind, not a secret
        org_role=world.state.members[ANA].org_role,
    )
    assert world.announced == [
        DeviceRegistered(
            org_id=ORG,
            member_id=ANA,
            device_id=device.id,
            kind="connector",
            host="claude-code",
            network="198.51.100.0/24",
        )
    ]
    assert world.journaled().count("device.registered") == 1
    assert world.journaled().count("agent.registered") == 1


async def test_later_calls_reuse_the_device_and_the_agent_without_a_second_notice() -> None:
    world = World()
    first = await world.connect(signed_in())
    world.ticks += 5

    later = await world.connect(signed_in(at=START + dt.timedelta(hours=3)))

    assert (later.device_id, later.agent_id) == (first.device_id, first.agent_id)
    assert len(world.state.devices) == 1
    assert len(world.announced) == 1


async def test_a_token_never_carries_admin_import_or_journal_export_at_mcp() -> None:
    world = World()

    principal = await world.connect(
        signed_in(scopes=frozenset({Scope.READ, Scope.ADMIN, Scope.IMPORT, Scope.JOURNAL_EXPORT, Scope.JOURNAL_READ}))
    )

    assert principal.scopes == {Scope.READ, Scope.JOURNAL_READ}


async def test_an_account_that_is_no_member_is_refused() -> None:
    world = World()

    with pytest.raises(Unauthorized):
        await world.connect(signed_in(member=uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000dead")))
    assert world.state.devices == {}


async def test_the_member_is_resolved_from_baton_member_never_from_keycloak_s_subject() -> None:
    """The realm's own ``sub`` names a Keycloak user: a member whose deployment provider identity has that subject
    is no match."""
    world = World()
    other = active_member(ORG, uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0"), START)
    world.state.members[other.id] = other
    linked = deployment_identity(other, ISSUER, "keycloak-user-of-bea")
    world.state.identities[linked.id] = linked

    principal = await world.connect(signed_in())

    assert principal.member_id == ANA


async def test_the_member_s_own_organization_is_the_one_the_call_acts_in() -> None:
    world = World()
    harbor = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e70")
    organization, _ = Organization.found(
        org_id=harbor, slug="harbor", name="Harbor", default_team_id=uuid.uuid4(), now=START
    )
    world.state.organizations[harbor] = organization
    bea = active_member(harbor, uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b1"), START)
    world.state.members[bea.id] = bea

    principal = await world.connect(signed_in(member=bea.id))

    assert (principal.org_id, principal.member_id) == (harbor, bea.id)


async def test_an_inactive_member_is_refused_and_eviction_makes_it_hold_at_once() -> None:
    world = World()
    await world.connect(signed_in())
    world.state.members[ANA].status = MemberStatus.DEACTIVATED

    cached = await world.connect(signed_in())
    world.connectors.evict_member(ORG, ANA)
    with pytest.raises(Unauthorized) as refused:
        await world.connect(signed_in())

    assert cached.member_id == ANA
    assert refused.value.slug is ProblemType.MEMBERSHIP_INACTIVE


async def test_the_cache_lasts_two_seconds() -> None:
    world = World()
    await world.connect(signed_in())
    world.state.members[ANA].status = MemberStatus.DEACTIVATED

    world.ticks = 1.9
    await world.connect(signed_in())
    world.ticks = 2.0
    with pytest.raises(Unauthorized):
        await world.connect(signed_in())


async def test_a_revoked_connector_stays_revoked_until_a_new_sign_in() -> None:
    world = World()
    first = await world.connect(signed_in("baton-claude-code", at=START))
    assert first.device_id is not None
    revoked_at = START + dt.timedelta(hours=1)
    world.clock.current = revoked_at
    device = world.state.devices[first.device_id]
    devices = DeviceService(
        world.devices,
        Agents(world.state),
        Tokens(world.state),
        Notifier(world.state),
        world.watermarks,
        world.journal,
        world.facts,
        world.clock,
        Teams(world.state),
    )
    owner = Principal(  # Ana in her console session
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=ANA,
        console_session_id=uuid.uuid4(),
    )
    await devices.revoke(owner, device.id, lost=False, reason="Not mine any more")
    world.ticks += 5

    with pytest.raises(Unauthorized) as refused:
        await world.connect(signed_in("baton-claude-code", at=START))
    assert refused.value.slug is ProblemType.TOKEN_REVOKED
    assert [d for d in world.state.devices.values() if d.active] == []

    again = await world.connect(signed_in("baton-claude-code", at=revoked_at + dt.timedelta(minutes=5)))
    assert again.device_id not in (None, first.device_id)
    assert world.state.devices[again.device_id].active


async def test_a_dynamically_registered_client_is_the_vendor_of_its_redirect_hosts() -> None:
    directory = Directory({CHATGPT_CLIENT: ("https://chatgpt.com/connector_platform_oauth_redirect",)})
    world = World(directory)

    principal = await world.connect(signed_in(CHATGPT_CLIENT))
    world.ticks += 5
    await world.connect(signed_in(CHATGPT_CLIENT))

    assert principal.surface is Surface.CHATGPT_APP
    (device,) = world.state.devices.values()
    assert device.connector_host == "chatgpt"
    assert world.state.agents[principal.agent_id].host_kind == "mcp:chatgpt"  # type: ignore[index]
    assert directory.asked == [CHATGPT_CLIENT]


async def test_a_client_the_authorization_server_does_not_know_is_refused() -> None:
    world = World(Directory())

    with pytest.raises(Unauthorized):
        await world.connect(signed_in(CHATGPT_CLIENT))
    assert world.state.devices == {}
    assert world.announced == []


async def test_a_switched_off_surface_refuses_the_connector_at_its_first_and_later_calls() -> None:
    directory = Directory({CHATGPT_CLIENT: ("https://chatgpt.com/connector_platform_oauth_redirect",)})
    world = World(directory)
    await world.connect(signed_in(CHATGPT_CLIENT))
    world.state.organizations[ORG].surfaces[Surface.CHATGPT_APP] = False
    world.ticks += 5

    with pytest.raises(Forbidden) as later:
        await world.connect(signed_in(CHATGPT_CLIENT))
    with pytest.raises(Forbidden) as first:
        await world.connect(signed_in(CHATGPT_CLIENT, at=START + dt.timedelta(seconds=1)))

    assert later.value.slug is first.value.slug is ProblemType.SURFACE_DISABLED
    device_id = next(iter(world.state.devices))
    assert refused_caller_of(later.value) == refused_caller_of(first.value) == RefusedCaller(ORG, ANA, device_id)


async def test_a_switched_off_surface_names_the_member_before_their_connector_has_a_device() -> None:
    """The refusal carries the active member it refuses, so /mcp can name whom to ask; there is no device yet."""
    world = World(Directory({CHATGPT_CLIENT: ("https://chatgpt.com/connector_platform_oauth_redirect",)}))
    world.state.organizations[ORG].surfaces[Surface.CHATGPT_APP] = False

    with pytest.raises(Forbidden) as refused:
        await world.connect(signed_in(CHATGPT_CLIENT))

    assert refused.value.slug is ProblemType.SURFACE_DISABLED
    assert refused_caller_of(refused.value) == RefusedCaller(ORG, ANA, None)
    assert world.state.devices == {}


@pytest.mark.parametrize(
    ("uris", "vendor"),
    [
        (("https://claude.ai/api/mcp/auth_callback", "https://claude.com/api/mcp/auth_callback"), "claude-ai"),
        (("https://chatgpt.com/connector_platform_oauth_redirect",), "chatgpt"),
        (("https://chat.openai.com/aip/callback",), "chatgpt"),
        (("https://claude.ai/cb", "https://chatgpt.com/cb"), None),
        (("http://claude.ai/cb",), None),
        (("https://claude.ai.attacker.test/cb",), None),
        (("https://attacker.test/cb",), None),
        ((), None),
    ],
)
def test_the_vendor_of_redirect_uris(uris: tuple[str, ...], vendor: str | None) -> None:
    assert vendor_of(uris) == vendor


# -- the notice 7 days before a connector token ends (D62) ------------------------------------------------------------


class Notices:
    def __init__(self) -> None:
        self.state = MemoryIdentity()
        self.clock = FixedClock(START + dt.timedelta(seconds=4))
        self.transactions = active_transactions()
        organization, _ = Organization.found(
            org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=START
        )
        self.state.organizations[ORG] = organization
        self.facts = FactBus()
        self.expiring: list[ConnectorTokenExpiring] = []
        self.facts.subscribe(ConnectorTokenExpiring, self._capture)
        self.job = ConnectorTokenExpiryNotices(Organizations(self.state), Tokens(self.state), self.facts, self.clock)

    async def _capture(self, fact: ConnectorTokenExpiring) -> None:
        self.expiring.append(fact)

    def token(self, ends: dt.datetime, kind: TokenKind = TokenKind.CONNECTOR, *, revoked: bool = False) -> uuid.UUID:
        secret = generate_token(kind)
        lifetime = MAX_LIFETIME[kind]
        token = new_token(
            org_id=ORG,
            token_id=uuid.uuid4(),
            secret=secret,
            scopes=frozenset({Scope.READ}),
            now=ends - lifetime,
            subject_member_id=ANA,
            device_id=uuid.uuid4(),
        )
        if revoked:
            token.revoke(START, RevocationReason.LOGOUT)
        self.state.tokens[token.id] = token
        return token.id


def test_the_window_of_a_run_is_the_previous_hour_seven_days_ahead() -> None:
    assert notice_window(dt.datetime(2026, 12, 21, 10, 0, 4, tzinfo=dt.UTC)) == (
        dt.datetime(2026, 12, 28, 9, 0, tzinfo=dt.UTC),
        dt.datetime(2026, 12, 28, 10, 0, tzinfo=dt.UTC),
    )


async def test_each_live_connector_token_is_announced_by_exactly_one_hourly_run() -> None:
    notices = Notices()
    week = START + dt.timedelta(days=7)
    first = notices.token(week - dt.timedelta(hours=1))
    last = notices.token(week - dt.timedelta(seconds=1))
    next_hour = notices.token(week)
    notices.token(week - dt.timedelta(hours=1, seconds=1))
    notices.token(week - dt.timedelta(minutes=30), revoked=True)
    notices.token(week - dt.timedelta(minutes=30), TokenKind.DEVICE)

    announced = await notices.job.run()
    notices.clock.current += dt.timedelta(hours=1)
    await notices.job.run()

    assert announced == 2
    assert [fact.token_id for fact in notices.expiring] == [first, last, next_hour]
    assert {fact.member_id for fact in notices.expiring} == {ANA}
    assert notices.expiring[2].expires_at == week


async def test_a_connector_token_is_announced_on_the_day_a_week_before_its_end_and_refused_after_it() -> None:
    """AC-182: Ana's connector token is issued on 2026-12-20 and ends on 2027-01-19. The hourly runs announce it to
    her once, on Jan 12, with its end; a call with it on Jan 20 answers 401. The inbox notice and the Devices row are
    the inbox's and the console's tests."""
    world = Accounts()
    world.state.organizations[ORG].surfaces[Surface.CLAUDE_CONNECTORS] = True
    world.clock.current = dt.datetime(2026, 12, 20, 9, 30, tzinfo=dt.UTC)
    issued = await world.token_service.create_connector_token(
        world.console(signed_in_at=world.clock.current),
        name="Claude on ana-mbp",
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
        project_ids=None,
    )
    announced: list[tuple[dt.date, ConnectorTokenExpiring]] = []

    async def capture(fact: ConnectorTokenExpiring) -> None:
        announced.append(((await world.clock.now()).date(), fact))

    world.facts.subscribe(ConnectorTokenExpiring, capture)
    job = ConnectorTokenExpiryNotices(world.organizations, world.tokens, world.facts, world.clock)
    world.clock.current = dt.datetime(2027, 1, 10, 0, 0, 4, tzinfo=dt.UTC)
    for _ in range(4 * 24):  # every hourly run from Jan 10 to Jan 13
        await job.run()
        world.clock.advance(hours=1)
    world.clock.current = dt.datetime(2027, 1, 18, 12, 0, tzinfo=dt.UTC)
    working = await world.authenticator.authenticate_bearer(issued.secret, "r1")
    world.clock.current = dt.datetime(2027, 1, 20, 9, 0, tzinfo=dt.UTC)
    world.ticks += 10

    assert issued.token.expires_at.date() == dt.date(2027, 1, 19)
    assert [(day, fact.member_id, fact.expires_at) for day, fact in announced] == [
        (dt.date(2027, 1, 12), ANA, issued.token.expires_at)
    ]
    assert working.member_id == ANA
    with pytest.raises(Unauthorized):
        await world.authenticator.authenticate_bearer(issued.secret, "r2")
