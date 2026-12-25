"""The identity context's repositories against its ports, in units of a started pyfly context, on the real schema:
the resolvers that run before an organization is known, the guarded and single-use writes, the derived columns, and
the keyset pages in the contract's order.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest
from pyfly.context import ApplicationContext
from pyfly.kernel.exceptions import DataIntegrityException

from baton_server.identity.adapters.persistence.identity import (
    SqlAgents,
    SqlAwayPeriods,
    SqlConnectorRevocations,
    SqlConsoleSessions,
    SqlDelegations,
    SqlDeviceAuthorizations,
    SqlDevices,
    SqlInvitations,
    SqlLoginAttempts,
    SqlMembers,
    SqlOrganizations,
    SqlPendingSignIns,
    SqlPlaceholderReferences,
    SqlServiceAccounts,
    SqlTeams,
    SqlTokens,
)
from baton_server.identity.application.ports import (
    AgentRepository,
    AwayPeriodRepository,
    ConnectorRevocationStore,
    ConsoleSessionStore,
    DelegationRepository,
    DeviceAuthorizationStore,
    DeviceRepository,
    Invitation,
    InvitationRepository,
    LoginAttemptStore,
    MemberRepository,
    OrganizationRepository,
    PendingSignInStore,
    PlaceholderReferences,
    ServiceAccount,
    ServiceAccountRepository,
    SignInMembership,
    Team,
    TeamMembership,
    TeamRepository,
    TokenRevocationNotifier,
    TokenStore,
)
from baton_server.identity.domain.availability import AwayPeriod
from baton_server.identity.domain.console import ConsoleSession, LoginAttempt, PendingSignIn
from baton_server.identity.domain.device_login import DeviceAuthorization, DeviceLoginStatus
from baton_server.identity.domain.devices import Agent, ConnectorAuth, Device, DeviceKind
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, TeamRole
from baton_server.identity.domain.tokens import RevocationReason, Token, TokenKind
from baton_server.shared.kernel.errors import StaleVersion, Unavailable
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.test_inbox_order_pages import captured
from packages.server.tests.integration.units import in_unit, slice_of

REPOSITORIES = (
    SqlOrganizations,
    SqlTeams,
    SqlMembers,
    SqlInvitations,
    SqlAgents,
    SqlDevices,
    SqlTokens,
    SqlDelegations,
    SqlServiceAccounts,
    SqlDeviceAuthorizations,
    SqlConsoleSessions,
    SqlLoginAttempts,
    SqlPendingSignIns,
    SqlConnectorRevocations,
    SqlPlaceholderReferences,
    SqlAwayPeriods,
)
T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)


@pytest.fixture
async def identity(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=4) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "identity")


def sha(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def test_the_context_binds_every_identity_port_to_its_repository(identity: ApplicationContext) -> None:
    ports = {
        OrganizationRepository: SqlOrganizations,
        TeamRepository: SqlTeams,
        MemberRepository: SqlMembers,
        InvitationRepository: SqlInvitations,
        AgentRepository: SqlAgents,
        DeviceRepository: SqlDevices,
        TokenStore: SqlTokens,
        TokenRevocationNotifier: SqlTokens,
        DelegationRepository: SqlDelegations,
        ServiceAccountRepository: SqlServiceAccounts,
        DeviceAuthorizationStore: SqlDeviceAuthorizations,
        ConsoleSessionStore: SqlConsoleSessions,
        LoginAttemptStore: SqlLoginAttempts,
        PendingSignInStore: SqlPendingSignIns,
        ConnectorRevocationStore: SqlConnectorRevocations,
        PlaceholderReferences: SqlPlaceholderReferences,
        AwayPeriodRepository: SqlAwayPeriods,
    }
    assert {port: type(identity.get_bean(port)) for port in ports} == ports


async def test_an_organization_maps_its_surfaces_and_checks_its_version(identity: Any, organization: Any) -> None:
    organizations = SqlOrganizations()
    found = await in_unit(settings(organization), lambda: organizations.get(organization.id))
    assert found is not None
    org = found
    assert org.surfaces == {Surface.CLAUDE_CONNECTORS: False, Surface.CHATGPT_APP: False, Surface.API_TOKENS: False}
    org.surfaces[Surface.CHATGPT_APP] = True
    org.version = 2
    await in_unit(settings(organization), lambda: organizations.save(org, 1))
    reread = await in_unit(settings(organization), lambda: organizations.get(organization.id))
    assert reread is not None
    assert (reread.surfaces[Surface.CHATGPT_APP], reread.version) == (True, 2)
    with pytest.raises(StaleVersion):
        await in_unit(settings(organization), lambda: organizations.save(org, 1))


async def test_the_organization_count_and_ids_see_every_organization_not_only_the_visible_one(
    identity: Any, organization: Any, other_organization: Any
) -> None:
    counted = await in_unit(settings(organization), SqlOrganizations().count)
    ids = await in_unit(settings(organization), SqlOrganizations().list_ids)
    assert counted >= 2
    assert {organization.id, other_organization.id} <= set(ids)
    assert (len(ids), ids) == (counted, sorted(ids))


async def test_active_people_leave_out_placeholders_and_members_not_active(identity: Any, organization: Any) -> None:
    members = SqlMembers()
    made = [
        Member(organization.id, uuid.uuid4(), MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole.MEMBER, "Bea", T0),
        Member(organization.id, uuid.uuid4(), MemberKind.PERSON, MemberStatus.INVITED, OrgRole.MEMBER, "Ivo", T0),
        Member(
            organization.id,
            uuid.uuid4(),
            MemberKind.PERSON,
            MemberStatus.DEACTIVATED,
            OrgRole.MEMBER,
            "Dan",
            T0,
            deactivated_at=T0,
        ),
        Member(
            organization.id,
            uuid.uuid4(),
            MemberKind.PLACEHOLDER,
            MemberStatus.ACTIVE,
            OrgRole.MEMBER,
            "imported: pat",
            T0,
            placeholder_identity="git:pat@x.test",
        ),
    ]

    async def add() -> None:
        for member in made:
            await members.add(member)

    await in_unit(settings(organization), add)
    people = await in_unit(settings(organization), lambda: members.count_active_people(organization.id))
    assert people == 2  # the organization's own admin and Bea


async def test_members_are_found_by_email_case_insensitively_and_listed_by_name(
    identity: Any, organization: Any
) -> None:
    members = SqlMembers()
    made = [
        Member(
            organization.id,
            uuid.uuid4(),
            MemberKind.PERSON,
            MemberStatus.ACTIVE,
            OrgRole.MEMBER,
            name,
            T0,
            email=f"{name}@x.test",
        )
        for name in ("Zoe", "Bea", "Mia")
    ]

    async def add() -> None:
        for member in made:
            await members.add(member)

    await in_unit(settings(organization), add)
    found = await in_unit(settings(organization), lambda: members.find_by_email(organization.id, "BEA@X.TEST"))
    first = await in_unit(settings(organization), lambda: members.list(organization.id, PageRequest(limit=2)))
    rest = await in_unit(
        settings(organization), lambda: members.list(organization.id, PageRequest.of(10, first.next_cursor))
    )
    names = await in_unit(settings(organization), lambda: members.display_names(organization.id, [m.id for m in made]))
    admins = await in_unit(settings(organization), lambda: members.count_active_admins(organization.id))
    assert found == made[1]
    assert [m.display_name for m in [*first.items, *rest.items]] == ["Ana", "Bea", "Mia", "Zoe"]
    assert names == {m.id: m.display_name for m in made}
    assert admins == 1  # the organization's own admin


async def test_a_member_is_found_by_the_digest_of_its_trimmed_lowercased_email_only_while_active(
    identity: Any, organization: Any
) -> None:
    members = SqlMembers()
    active = Member(
        organization.id,
        uuid.uuid4(),
        MemberKind.PERSON,
        MemberStatus.ACTIVE,
        OrgRole.MEMBER,
        "Bea",
        T0,
        email=" Bea@X.test ",
    )
    gone = Member(
        organization.id,
        uuid.uuid4(),
        MemberKind.PERSON,
        MemberStatus.DEACTIVATED,
        OrgRole.MEMBER,
        "Dan",
        T0,
        email="dan@x.test",
        deactivated_at=T0,
    )

    async def add() -> None:
        await members.add(active)
        await members.add(gone)

    await in_unit(settings(organization), add)

    async def find(email: str) -> Any:
        return await in_unit(settings(organization), lambda: members.find_by_email_sha256(organization.id, sha(email)))

    assert (await find("bea@x.test")).id == active.id
    assert await find(" Bea@X.test ") is None  # the digest is of the normalized email, never of the raw one
    assert await find("dan@x.test") is None  # deactivated


async def test_a_team_membership_is_put_once_and_its_role_changed_in_place(identity: Any, organization: Any) -> None:
    teams = SqlTeams()

    async def work() -> tuple[Any, Any, bool, Any]:
        await teams.put_member(
            organization.id, TeamMembership(organization.team_id, organization.member_id, TeamRole.MEMBER)
        )
        await teams.put_member(
            organization.id, TeamMembership(organization.team_id, organization.member_id, TeamRole.LEAD)
        )
        members = await teams.members(organization.id, organization.team_id)
        mine = await teams.memberships_of(organization.id, organization.member_id)
        removed = await teams.remove_member(organization.id, organization.team_id, organization.member_id)
        return members, mine, removed, await teams.members(organization.id, organization.team_id)

    members, mine, removed, after = await in_unit(settings(organization), work)
    assert [(m.team_id, m.member_id, m.role) for m in members] == [
        (organization.team_id, organization.member_id, TeamRole.LEAD)
    ]
    assert mine == members
    assert removed is True
    assert after == []


async def test_an_invitation_is_found_open_and_accepted_once(identity: Any, organization: Any) -> None:
    invitations = SqlInvitations()
    invitation = Invitation(
        organization.id,
        uuid.uuid4(),
        OrgRole.MEMBER,
        organization.member_id,
        T0 + dt.timedelta(days=365),
        T0,
        email="New@x.test",
    )
    await in_unit(settings(organization), lambda: invitations.add(invitation))
    found = await in_unit(
        settings(organization),
        lambda: invitations.find_open_for(organization.id, email="new@x.test", issuer="https://idp", subject="s"),
    )
    joiner = uuid.uuid4()

    async def accept() -> list[bool]:
        await SqlMembers().add(
            Member(organization.id, joiner, MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole.MEMBER, "New", T0)
        )
        return [
            await invitations.accept(organization.id, invitation.id, joiner, T0),
            await invitations.accept(organization.id, invitation.id, joiner, T0),
        ]

    accepted = await in_unit(settings(organization), accept)
    gone = await in_unit(
        settings(organization),
        lambda: invitations.find_open_for(organization.id, email="new@x.test", issuer="https://idp", subject="s"),
    )
    assert found == invitation
    assert accepted == [True, False]
    assert gone is None


@pytest.mark.parametrize(
    ("stored", "signed_in_as", "found"),
    [
        ("  Lea@Acme.test ", "lea@ACME.TEST", True),
        ("stra\u00dfe@acme.test", "STRASSE@acme.test", True),
        ("lea@acme.test", "lea@acme.test.evil", False),
    ],
)
async def test_an_invitation_email_compares_trimmed_nfc_and_case_folded(
    identity: Any, organization: Any, stored: str, signed_in_as: str, found: bool
) -> None:
    """One comparison for invitations, joins and the member check (D342): ``joining.email_key``."""
    invitations = SqlInvitations()
    invitation = Invitation(
        organization.id,
        uuid.uuid4(),
        OrgRole.MEMBER,
        organization.member_id,
        T0 + dt.timedelta(days=365),
        T0,
        email=stored,
    )
    await in_unit(settings(organization), lambda: invitations.add(invitation))

    answer = await in_unit(
        settings(organization),
        lambda: invitations.find_open_for(organization.id, email=signed_in_as, issuer="https://idp", subject="s"),
    )

    assert (answer is not None) is found


async def test_concurrent_first_sessions_of_one_host_on_one_device_create_one_agent(
    identity: Any, organization: Any
) -> None:
    agents = SqlAgents()

    def first(label: str) -> Agent:
        later = dt.datetime(2030, 1, 1, tzinfo=dt.UTC)  # after the organization's own agent, whatever today is
        return Agent(
            organization.id,
            uuid.uuid4(),
            "codex",
            label,
            later,
            member_id=organization.member_id,
            device_id=organization.device_id,
        )

    added = await asyncio.gather(
        *(in_unit(settings(organization), lambda label=label: agents.add(first(label))) for label in ("a", "b", "c"))
    )
    found = await in_unit(
        settings(organization),
        lambda: agents.find(
            organization.id,
            member_id=organization.member_id,
            service_account_id=None,
            host_kind="codex",
            device_id=organization.device_id,
        ),
    )
    page = await in_unit(
        settings(organization),
        lambda: agents.list(organization.id, PageRequest(limit=10), member_id=organization.member_id),
    )
    assert found is not None
    assert {stored.id for stored in added} == {found.id}  # three labels on one device: one agent (R46.9)
    assert found.device_id == organization.device_id
    assert [agent.host_kind for agent in page.items] == ["claude-code", "codex"]  # oldest first (listAgents)


async def test_an_agent_is_found_by_its_device_whatever_its_label(identity: Any, organization: Any) -> None:
    agents = SqlAgents()

    async def on_the_laptop() -> Agent | None:
        return await agents.find(
            organization.id,
            member_id=organization.member_id,
            service_account_id=None,
            host_kind="claude-code",
            device_id=organization.device_id,
        )

    agent = await in_unit(settings(organization), on_the_laptop)
    assert agent is not None
    assert (agent.id, agent.device_id) == (organization.agent_id, organization.device_id)
    agent.relabel("Ledger Claude")
    await in_unit(settings(organization), lambda: agents.save(agent, 1))
    renamed = await in_unit(settings(organization), on_the_laptop)
    elsewhere = await in_unit(
        settings(organization),
        lambda: agents.find(
            organization.id,
            member_id=organization.member_id,
            service_account_id=None,
            host_kind="claude-code",
            device_id=None,
        ),
    )
    assert renamed is not None
    assert (renamed.id, renamed.label) == (organization.agent_id, "Ledger Claude")
    assert elsewhere is None, "the console's agent runs on no device; Claude Code on ana-mbp is not it"


async def test_agents_read_by_id_come_with_their_capabilities_in_one_statement(
    identity: Any, organization: Any
) -> None:
    """Every answer that names an agent (a conflict's holder, a journal entry's actor) reads it by id: one round trip
    for the agents and their capabilities, in order."""
    agents = SqlAgents()
    agent = await in_unit(settings(organization), lambda: agents.get(organization.id, organization.agent_id))
    assert agent is not None
    agent.capabilities, agent.version = ("literature_review", "code", "analysis"), 2
    await in_unit(settings(organization), lambda: agents.save(agent, 1))

    with captured() as sent:
        many = await in_unit(settings(organization), lambda: agents.get_many(organization.id, [agent.id]))

    assert many[agent.id].capabilities == ("analysis", "code", "literature_review")
    assert len([statement for statement, _ in sent if "agent" in statement]) == 1


async def test_agents_read_with_their_members_and_devices_come_in_one_statement(
    identity: Any, organization: Any
) -> None:
    """A conflict's holder names an agent, the person it works for and the device it runs on: one round trip reads
    all three, the agent with its capabilities."""
    agents = SqlAgents()

    with captured() as sent:
        found = await in_unit(
            settings(organization),
            lambda: agents.get_many_with_members_and_devices(organization.id, [organization.agent_id]),
        )

    agent = found.agents[organization.agent_id]
    assert (agent.member_id, agent.device_id) == (organization.member_id, organization.device_id)
    assert list(found.members) == [organization.member_id]
    assert found.members[organization.member_id].display_name == "Ana"
    assert list(found.devices) == [organization.device_id]
    assert found.devices[organization.device_id].name == "ana-mbp"
    tables = ("baton.agents", "baton.agent_capabilities", "baton.members", "baton.devices")
    assert len([statement for statement, _ in sent if any(table in statement for table in tables)]) == 1


async def test_an_agents_capabilities_and_surfaces_are_stored_and_read_back_by_every_read(
    identity: Any, organization: Any
) -> None:
    agents = SqlAgents()
    agent = await in_unit(settings(organization), lambda: agents.get(organization.id, organization.agent_id))
    assert agent is not None
    assert (agent.capabilities, agent.surfaces) == ((), ())
    agent.capabilities, agent.surfaces, agent.version = ("literature_review", "code"), ("terminal", "desktop"), 2
    await in_unit(settings(organization), lambda: agents.save(agent, 1))
    one = await in_unit(settings(organization), lambda: agents.get(organization.id, agent.id))
    many = await in_unit(settings(organization), lambda: agents.get_many(organization.id, [agent.id]))
    page = await in_unit(
        settings(organization),
        lambda: agents.list(organization.id, PageRequest(limit=10), member_id=organization.member_id),
    )
    assert one is not None
    assert (one.capabilities, one.surfaces, one.version) == (("code", "literature_review"), ("terminal", "desktop"), 2)
    assert many[agent.id].capabilities == one.capabilities
    assert [(listed.capabilities, listed.surfaces) for listed in page.items] == [(one.capabilities, one.surfaces)]
    one.capabilities, one.version = ("code", "data_analysis"), 3  # one dropped, one added, one kept
    await in_unit(settings(organization), lambda: agents.save(one, 2))
    again = await in_unit(settings(organization), lambda: agents.get(organization.id, agent.id))
    assert again is not None
    assert again.capabilities == ("code", "data_analysis")


async def test_a_connector_device_derives_its_connector_auth_and_only_moves_last_seen_forward(
    baton: Any, identity: Any, organization: Any
) -> None:
    devices = SqlDevices()
    device = Device(
        organization.id,
        uuid.uuid4(),
        DeviceKind.CONNECTOR,
        "Claude",
        T0,
        member_id=organization.member_id,
        mcp_client_id="client-1",
        connector_auth=ConnectorAuth.OAUTH,
        connector_host="claude-ai",
        platform="connector",
    )
    await in_unit(settings(organization), lambda: devices.add(device))
    await in_unit(settings(organization), lambda: devices.touch(organization.id, device.id, T0 + dt.timedelta(hours=2)))
    await in_unit(settings(organization), lambda: devices.touch(organization.id, device.id, T0 + dt.timedelta(hours=1)))
    found = await in_unit(
        settings(organization), lambda: devices.find_connector(organization.id, organization.member_id, "client-1")
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        auth = await connection.fetchval("SELECT connector_auth FROM baton.devices WHERE id = $1", device.id)
    assert auth == "oauth"
    assert found is not None
    assert found.last_seen_at == T0 + dt.timedelta(hours=2)


def token_of(org: Any, *, family: uuid.UUID | None = None) -> Token:
    return Token(
        org.id,
        uuid.uuid4(),
        TokenKind.DEVICE,
        sha(secrets.token_hex(8)),
        frozenset({Scope.READ, Scope.CLAIMS}),
        T0,
        T0 + dt.timedelta(days=30),
        subject_member_id=org.member_id,
        device_id=org.device_id,
        family_id=family,
    )


async def test_a_token_resolves_before_the_organization_is_known_and_a_family_is_revoked_together(
    identity: Any, organization: Any
) -> None:
    tokens = SqlTokens()
    first = token_of(organization)
    second = token_of(organization, family=first.id)

    async def add() -> None:
        await tokens.add(first)
        await tokens.add(second)

    await in_unit(settings(organization), add)
    resolved = await in_unit(TransactionSettings.resolver("auth"), lambda: tokens.resolve(second.token_hash))
    revoked = await in_unit(
        settings(organization),
        lambda: tokens.revoke_family(organization.id, first.id, T0, RevocationReason.COMPROMISED),
    )
    again = await in_unit(
        settings(organization),
        lambda: tokens.revoke_family(organization.id, first.id, T0, RevocationReason.COMPROMISED),
    )
    assert resolved is not None
    assert (resolved.org_id, resolved.token_id, resolved.kind) == (organization.id, second.id, TokenKind.DEVICE)
    assert sorted(token.id for token in revoked) == sorted([first.id, second.id])
    assert all(token.revoked_reason is RevocationReason.COMPROMISED for token in revoked)
    assert again == []


async def test_a_token_use_is_recorded_at_most_once_a_minute(identity: Any, organization: Any) -> None:
    tokens = SqlTokens()
    token = token_of(organization)
    await in_unit(settings(organization), lambda: tokens.add(token))
    for seconds in (0, 30, 90):
        at = T0 + dt.timedelta(seconds=seconds)
        await in_unit(
            settings(organization),
            lambda at=at: tokens.record_use(organization.id, token.id, at, at + dt.timedelta(days=30)),
        )
    found = await in_unit(settings(organization), lambda: tokens.get(organization.id, token.id))
    assert found is not None
    assert found.last_used_at == T0 + dt.timedelta(seconds=90)
    assert found.expires_at == T0 + dt.timedelta(seconds=90, days=30)


async def test_a_recorded_use_never_moves_a_device_token_past_ninety_days_from_its_creation(
    identity: Any, organization: Any
) -> None:
    tokens = SqlTokens()
    token = token_of(organization)
    await in_unit(settings(organization), lambda: tokens.add(token))
    used = T0 + dt.timedelta(days=2)
    capped = T0 + dt.timedelta(hours=2160)  # what Token.touch writes: the slide stops at the kind's lifetime
    await in_unit(settings(organization), lambda: tokens.record_use(organization.id, token.id, used, capped))
    found = await in_unit(settings(organization), lambda: tokens.get(organization.id, token.id))
    assert found is not None
    assert (found.last_used_at, found.expires_at) == (used, capped)
    later = used + dt.timedelta(minutes=5)
    with pytest.raises(DataIntegrityException, match="tokens_check6"):  # sliding goes on only by rotation
        await in_unit(
            settings(organization),
            lambda: tokens.record_use(organization.id, token.id, later, later + dt.timedelta(hours=2160)),
        )


async def test_a_revoked_token_is_announced_when_its_unit_commits(baton: Any, identity: Any, organization: Any) -> None:
    tokens = SqlTokens()
    notifications: asyncio.Queue[str] = asyncio.Queue()
    listener = await asyncpg.connect(baton.url("baton_app"))
    try:
        await listener.add_listener("baton_token_revoked", lambda *args: notifications.put_nowait(args[3]))
        token_id = uuid.uuid4()
        await in_unit(settings(organization), lambda: tokens.token_revoked(organization.id, [token_id, token_id]))
        payload = await asyncio.wait_for(notifications.get(), timeout=5)
        assert notifications.empty()
    finally:
        await listener.close()
    assert payload == f"{organization.id}:{token_id}"


async def test_a_device_authorization_is_found_by_its_codes_before_any_organization(identity: Any) -> None:
    store = SqlDeviceAuthorizations()
    code = "".join(secrets.choice("BCDFGHJKLMNPQRSTVWXZ") for _ in range(4))
    authorization = DeviceAuthorization(
        uuid.uuid4(),
        sha(secrets.token_hex(8)),
        f"{code}-BCDF",
        "ana-mbp",
        "macos",
        sha("install"),
        T0,
        T0 + dt.timedelta(minutes=10),
    )
    resolver = TransactionSettings.resolver("device")
    await in_unit(resolver, lambda: store.add(authorization))
    by_code = await in_unit(resolver, lambda: store.by_device_code(authorization.device_code_hash))
    pending = await in_unit(resolver, lambda: store.pending_by_user_code(authorization.user_code))
    authorization.status = DeviceLoginStatus.DENIED
    await in_unit(resolver, lambda: store.save(authorization))
    gone = await in_unit(resolver, lambda: store.pending_by_user_code(authorization.user_code))
    assert by_code == pending
    assert pending is not None
    assert pending.id == authorization.id
    assert gone is None


async def test_a_console_session_resolves_from_its_cookie_and_ends_with_its_member(
    baton: Any, identity: Any, organization: Any
) -> None:
    store = SqlConsoleSessions()
    baton_session = uuid.uuid4()  # the console's own baton session (console_sessions_baton_session_id_fk)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, host_kind, liveness, trust, lease_end) "
            "VALUES ($1, $2, $3, $4, 'direct', 'calls', 'console', now() + interval '1 hour')",
            organization.id,
            baton_session,
            organization.member_id,
            organization.agent_id,
        )
    console = ConsoleSession(
        organization.id,
        uuid.uuid4(),
        sha(secrets.token_hex(8)),
        sha("csrf"),
        organization.member_id,
        baton_session,
        T0,
        T0,
        T0 + dt.timedelta(hours=12),
        T0 + dt.timedelta(hours=1),
        T0,
    )
    await in_unit(settings(organization), lambda: store.add(console))
    resolved = await in_unit(TransactionSettings.resolver("cookie"), lambda: store.resolve(console.session_hash))
    ended = await in_unit(
        settings(organization), lambda: store.end_for_member(organization.id, organization.member_id, T0)
    )
    found = await in_unit(settings(organization), lambda: store.get(organization.id, console.id))
    assert resolved == (organization.id, console.id)
    assert ended == [console.id]
    assert found is not None
    assert found.ended_at == T0


async def test_a_sign_in_attempt_is_taken_once_with_its_organization_and_its_state_is_never_stored(
    baton: Any, identity: Any
) -> None:
    attempts = SqlLoginAttempts()
    state = secrets.token_urlsafe(16)
    nonce = secrets.token_urlsafe(24)
    attempt = LoginAttempt(state, nonce, secrets.token_urlsafe(48), "/board", T0, 300, "acme-research")
    resolver = TransactionSettings.resolver("login")
    await in_unit(resolver, lambda: attempts.put(attempt))
    async with baton.connect() as connection:
        plain = await connection.fetchval(
            "SELECT count(*) FROM baton.console_login_attempts WHERE nonce = $1 AND state_hash = $2", nonce, sha(state)
        )
    taken = await in_unit(resolver, lambda: attempts.take(state))
    twice = await in_unit(resolver, lambda: attempts.take(state))
    assert plain == 1
    assert taken == attempt
    assert twice is None


async def test_a_sign_in_attempt_keeps_only_the_hash_of_its_browser_secret(baton: Any, identity: Any) -> None:
    attempts = SqlLoginAttempts()
    attempt = LoginAttempt.start(return_to="/board", now=T0)
    browser = attempt.browser_secret
    assert browser is not None
    resolver = TransactionSettings.resolver("login")
    await in_unit(resolver, lambda: attempts.put(attempt))
    async with baton.connect() as connection:
        stored = await connection.fetchval(
            "SELECT browser_hash FROM baton.console_login_attempts WHERE state_hash = $1", sha(attempt.state)
        )
        holding = await connection.fetchval(
            "SELECT count(*) FROM baton.console_login_attempts a WHERE strpos(a::text, $1) > 0", browser
        )
    taken = await in_unit(resolver, lambda: attempts.take(attempt.state))
    assert stored == sha(browser)
    assert holding == 0
    assert taken is not None
    assert taken.started_in(browser)
    assert not taken.started_in(LoginAttempt.start(return_to="/", now=T0).browser_secret)


async def _database_now(baton: Any) -> dt.datetime:
    async with baton.connect() as connection:
        return await connection.fetchval("SELECT now()")


def _pending(now: dt.datetime, *, created: dt.timedelta = dt.timedelta(0), email: str | None = None) -> PendingSignIn:
    created_at = now + created
    return PendingSignIn(
        id_hash=sha(secrets.token_urlsafe(16)),
        issuer="https://id.example.test/realms/baton",
        subject=f"subject-{uuid.uuid4().hex}",
        auth_time=created_at - dt.timedelta(seconds=3),
        return_to="/plans",
        email=email,
        created_at=created_at,
        expires_at=created_at + dt.timedelta(minutes=5),
    )


async def test_a_pending_sign_in_is_found_with_its_email_until_it_is_taken_once(
    baton: Any, identity: Any, organization: Any
) -> None:
    store = SqlPendingSignIns()
    pending = _pending(await _database_now(baton), email="ana@example.org")
    resolver = TransactionSettings.resolver("sign-in")
    await in_unit(resolver, lambda: store.put(pending))
    found = await in_unit(resolver, lambda: store.find(pending.id_hash))
    taken = await in_unit(settings(organization), lambda: store.take(pending.id_hash))
    twice = await in_unit(settings(organization), lambda: store.take(pending.id_hash))
    after = await in_unit(resolver, lambda: store.find(pending.id_hash))
    assert found == pending
    assert taken == pending
    assert twice is None
    assert after is None


async def _waits_for_a_row_lock(baton: Any) -> None:
    """Return once some transaction of this database waits for a row lock, each poll one round trip."""
    async with baton.connect() as observer:
        for _ in range(5000):
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
            ):
                return
    raise AssertionError("no transaction ever waited for the pending sign-in's row")


async def test_a_concurrent_choice_waits_for_the_first_take_and_then_finds_nothing(
    baton: Any, identity: Any, organization: Any
) -> None:
    store = SqlPendingSignIns()
    pending = _pending(await _database_now(baton))
    await in_unit(TransactionSettings.resolver("sign-in"), lambda: store.put(pending))
    taken = asyncio.Event()
    release = asyncio.Event()

    async def first() -> PendingSignIn | None:
        found = await store.take(pending.id_hash)
        taken.set()
        await release.wait()  # the first choice's unit stays open while the second one tries
        return found

    async def second() -> PendingSignIn | None:
        await taken.wait()
        waiter = asyncio.ensure_future(in_unit(settings(organization), lambda: store.take(pending.id_hash)))
        await _waits_for_a_row_lock(baton)
        release.set()
        return await waiter

    results = await asyncio.gather(in_unit(settings(organization), first), second())
    assert results == [pending, None]


async def test_a_pending_sign_in_expires_by_the_database_clock(baton: Any, identity: Any) -> None:
    store = SqlPendingSignIns()
    now = await _database_now(baton)
    expired = _pending(now, created=dt.timedelta(minutes=-6))  # its five minutes ended a minute ago
    live = _pending(now, created=dt.timedelta(minutes=-4))  # a minute left
    resolver = TransactionSettings.resolver("sign-in")

    async def put() -> None:
        await store.put(expired)
        await store.put(live)

    await in_unit(resolver, put)
    found_expired = await in_unit(resolver, lambda: store.find(expired.id_hash))
    taken_expired = await in_unit(resolver, lambda: store.take(expired.id_hash))
    found_live = await in_unit(resolver, lambda: store.find(live.id_hash))
    assert found_expired is None
    assert taken_expired is None
    assert found_live == live


async def test_pending_sign_ins_past_the_cap_are_unavailable(baton: Any, identity: Any) -> None:
    store = SqlPendingSignIns()
    one_more = _pending(await _database_now(baton))
    async with baton.connect("baton_app") as connection:
        await connection.execute(
            "INSERT INTO baton.console_pending_sign_ins (id_hash, oidc_issuer, oidc_subject, auth_time, expires_at) "
            "SELECT sha256(convert_to('cap' || g, 'UTF8')), 'https://id.example.test', 'cap' || g, now(), "
            "now() + interval '5 minutes' FROM generate_series(1, 1000 - (SELECT count(*) FROM "
            "baton.console_pending_sign_ins p WHERE p.expires_at > now())) g"
        )
    try:
        with pytest.raises(Unavailable):
            await in_unit(TransactionSettings.resolver("sign-in"), lambda: store.put(one_more))
    finally:
        async with baton.connect("baton_app") as connection:
            await connection.execute("DELETE FROM baton.console_pending_sign_ins WHERE oidc_subject LIKE 'cap%'")


async def test_sign_in_memberships_are_the_organizations_where_the_identity_is_an_active_person(
    baton: Any, identity: Any, organization: Any, other_organization: Any, make_organization: Any
) -> None:
    third = await make_organization(baton)
    issuer, subject = "https://id.example.test/realms/baton", f"subject-{uuid.uuid4().hex}"
    for org, status in ((organization, "active"), (other_organization, "active"), (third, "deactivated")):
        async with baton.transaction("baton_app", org.id) as connection:
            await connection.execute(
                "UPDATE baton.members SET oidc_issuer = $3, oidc_subject = $4, status = $5, "
                "deactivated_at = CASE WHEN $5 = 'deactivated' THEN now() END WHERE org_id = $1 AND id = $2",
                org.id,
                org.member_id,
                issuer,
                subject,
                status,
            )
    store = SqlPendingSignIns()
    resolver = TransactionSettings.resolver("sign-in")
    found = await in_unit(resolver, lambda: store.memberships(issuer, subject))
    unknown = await in_unit(resolver, lambda: store.memberships(issuer, "nobody"))
    names = {org.id: await _organization_name(baton, org.id) for org in (organization, other_organization)}
    expected = sorted(
        (
            SignInMembership(org.id, org.slug, names[org.id], org.member_id)
            for org in (organization, other_organization)
        ),
        key=lambda one: (one.slug, str(one.org_id)),
    )
    assert list(found) == expected
    assert list(unknown) == []


async def _organization_name(baton: Any, org_id: uuid.UUID) -> str:
    async with baton.connect() as connection:
        return await connection.fetchval("SELECT name FROM baton.organizations WHERE id = $1", org_id)


async def test_the_agents_of_several_members_are_read_in_one_query_by_id(identity: Any, organization: Any) -> None:
    agents, members = SqlAgents(), SqlMembers()
    bea = Member(organization.id, uuid.uuid4(), MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole.MEMBER, "Bea", T0)
    nobody = Member(organization.id, uuid.uuid4(), MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole.MEMBER, "Cai", T0)
    made = [  # one agent per person, host kind and device (R46.9): Bea's two run two hosts on no device
        Agent(organization.id, uuid.UUID(int=number, version=4), host_kind, label, T0, member_id=owner)
        for number, owner, host_kind, label in (
            (2, organization.member_id, "codex", "laptop"),
            (1, bea.id, "codex", "desk"),
            (3, bea.id, "claude-code", "lab"),
        )
    ]

    async def add() -> None:
        await members.add(bea)
        await members.add(nobody)
        for agent in made:
            await agents.add(agent)

    await in_unit(settings(organization), add)
    found = await in_unit(
        settings(organization),
        lambda: agents.ids_of_members(organization.id, [organization.member_id, bea.id, nobody.id]),
    )
    existing = await in_unit(settings(organization), lambda: agents.list(organization.id, PageRequest(limit=50)))
    own = sorted(a.id for a in existing.items if a.member_id == organization.member_id)
    assert found == {organization.member_id: own, bea.id: [made[1].id, made[2].id]}  # Cai has none
    assert await in_unit(settings(organization), lambda: agents.ids_of_members(organization.id, [])) == {}


async def test_a_persons_direct_record_is_none_of_her_agents_but_is_still_found_by_id(
    identity: Any, organization: Any
) -> None:
    """Bea's console sign-in record (host kind direct, on no device) is Bea herself (D726): neither her agents by
    member nor any page of the organization's agents names it, while her sessions' attribution still reads it."""
    agents, members = SqlAgents(), SqlMembers()
    bea = Member(organization.id, uuid.uuid4(), MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole.MEMBER, "Bea", T0)
    codex = Agent(organization.id, uuid.UUID(int=7, version=4), "codex", "desk", T0, member_id=bea.id)
    direct = Agent(organization.id, uuid.UUID(int=8, version=4), "direct", "", T0, member_id=bea.id)

    async def add() -> None:
        await members.add(bea)
        await agents.add(codex)
        await agents.add(direct)

    await in_unit(settings(organization), add)
    found = await in_unit(settings(organization), lambda: agents.ids_of_members(organization.id, [bea.id]))
    hers = await in_unit(
        settings(organization), lambda: agents.list(organization.id, PageRequest(limit=1), member_id=bea.id)
    )
    by_id = await in_unit(settings(organization), lambda: agents.get_many(organization.id, [direct.id]))
    assert found == {bea.id: [codex.id]}
    assert ([agent.id for agent in hers.items], hers.next_cursor) == ([codex.id], None)
    assert list(by_id) == [direct.id]


async def test_the_memberships_of_several_teams_are_read_in_one_query_by_member(
    identity: Any, organization: Any
) -> None:
    teams, members = SqlTeams(), SqlMembers()
    people = [
        Member(
            organization.id,
            uuid.UUID(int=number, version=4),
            MemberKind.PERSON,
            MemberStatus.ACTIVE,
            OrgRole.MEMBER,
            name,
            T0,
        )
        for number, name in ((2, "Bea"), (1, "Cai"))
    ]
    empty = Team(organization.id, uuid.uuid4(), "Desk research", T0)

    async def add() -> None:
        await teams.add(empty)
        for person in people:
            await members.add(person)
            await teams.put_member(organization.id, TeamMembership(organization.team_id, person.id, TeamRole.MEMBER))
        await teams.put_member(organization.id, TeamMembership(organization.team_id, people[0].id, TeamRole.LEAD))

    await in_unit(settings(organization), add)
    found = await in_unit(
        settings(organization),
        lambda: teams.members_of_teams(organization.id, [organization.team_id, empty.id, uuid.uuid4()]),
    )
    single = await in_unit(settings(organization), lambda: teams.members(organization.id, organization.team_id))
    assert list(found) == [organization.team_id]  # the empty and the unknown teams are absent
    assert found[organization.team_id] == sorted(single, key=lambda membership: membership.member_id)
    assert {m.member_id: m.role for m in found[organization.team_id]}[people[0].id] is TeamRole.LEAD
    assert await in_unit(settings(organization), lambda: teams.members_of_teams(organization.id, [])) == {}


async def test_members_are_read_in_one_batch_and_listed_by_team_and_name_prefix(
    identity: Any, organization: Any
) -> None:
    members = SqlMembers()
    teams = SqlTeams()
    made = [
        Member(organization.id, uuid.uuid4(), MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole.MEMBER, name, T0)
        for name in ("Pablo", "Paula", "Rita")
    ]

    async def add() -> None:
        for member in made:
            await members.add(member)
        await teams.put_member(organization.id, TeamMembership(organization.team_id, made[1].id, TeamRole.MEMBER))

    await in_unit(settings(organization), add)
    batch = await in_unit(settings(organization), lambda: members.get_many(organization.id, [made[0].id, uuid.uuid4()]))
    prefix = await in_unit(
        settings(organization), lambda: members.list(organization.id, PageRequest(limit=10), name_prefix="pA")
    )
    of_team = await in_unit(
        settings(organization),
        lambda: members.list(organization.id, PageRequest(limit=10), team_id=organization.team_id),
    )
    membership = await in_unit(
        settings(organization), lambda: teams.membership(organization.id, organization.team_id, made[1].id)
    )
    assert batch == {made[0].id: made[0]}
    assert [m.display_name for m in prefix.items] == ["Pablo", "Paula"]
    assert [m.display_name for m in of_team.items] == ["Paula"]
    assert membership is not None
    assert membership.added_at is not None


async def test_a_connector_revocation_watermark_only_moves_forward(identity: Any, organization: Any) -> None:
    store = SqlConnectorRevocations()
    for hours in (2, 1):
        at = T0 + dt.timedelta(hours=hours)
        await in_unit(
            settings(organization), lambda at=at: store.put(organization.id, organization.member_id, "client-9", at)
        )
    found = await in_unit(
        settings(organization), lambda: store.not_before(organization.id, organization.member_id, "client-9")
    )
    unknown = await in_unit(
        settings(organization), lambda: store.not_before(organization.id, organization.member_id, "other")
    )
    assert found == T0 + dt.timedelta(hours=2)
    assert unknown is None


async def test_tokens_of_a_service_account_are_revoked_as_subject_and_as_actor(
    identity: Any, organization: Any
) -> None:
    tokens = SqlTokens()
    account = uuid.uuid4()

    async def add() -> list[Token]:
        await SqlServiceAccounts().add(ServiceAccount(organization.id, account, "ci", True, organization.member_id, T0))
        subject = Token(
            organization.id,
            uuid.uuid4(),
            TokenKind.SERVICE,
            sha(secrets.token_hex(8)),
            frozenset({Scope.READ}),
            T0,
            T0 + dt.timedelta(days=30),
            subject_service_account_id=account,
        )
        mine = token_of(organization)
        for token in (subject, mine):
            await tokens.add(token)
        return [subject, mine]

    subject, _mine = await in_unit(settings(organization), add)
    revoked = await in_unit(
        settings(organization),
        lambda: tokens.revoke_where(organization.id, T0, RevocationReason.ADMIN, service_account_id=account),
    )
    assert [token.id for token in revoked] == [subject.id]
    with pytest.raises(ValueError, match="only"):
        await in_unit(settings(organization), lambda: tokens.revoke_where(organization.id, T0, RevocationReason.ADMIN))


async def test_a_device_authorization_poll_locks_the_row_it_reads(baton: Any, identity: Any) -> None:
    store = SqlDeviceAuthorizations()
    code = "".join(secrets.choice("BCDFGHJKLMNPQRSTVWXZ") for _ in range(4))
    authorization = DeviceAuthorization(
        uuid.uuid4(),
        sha(secrets.token_hex(8)),
        f"{code}-DFGH",
        "ana-mbp",
        "macos",
        sha("install"),
        T0,
        T0 + dt.timedelta(minutes=10),
    )
    resolver = TransactionSettings.resolver("device")
    await in_unit(resolver, lambda: store.add(authorization))

    async def poll() -> bool:
        await store.by_device_code(authorization.device_code_hash)
        async with baton.connect("baton_app") as other:
            try:
                await other.execute(
                    "SELECT 1 FROM baton.device_authorizations WHERE id = $1 FOR UPDATE NOWAIT", authorization.id
                )
            except asyncpg.exceptions.LockNotAvailableError:
                return True
        return False

    assert await in_unit(resolver, poll, retried=False) is True


async def test_a_placeholders_references_are_counted_and_moved_but_its_journal_entries_stay(
    baton: Any, identity: Any, organization: Any
) -> None:
    references = SqlPlaceholderReferences()
    placeholder = uuid.uuid4()

    async def add() -> None:
        await SqlMembers().add(
            Member(
                organization.id,
                placeholder,
                MemberKind.PLACEHOLDER,
                MemberStatus.ACTIVE,
                OrgRole.MEMBER,
                "ana@old",
                T0,
                placeholder_identity="ana@old",
            )
        )

    await in_unit(settings(organization), add)
    async with baton.transaction("baton_app", organization.id) as connection:
        for _ in range(2):
            await connection.execute(
                "INSERT INTO baton.work_items (org_id, id, human_id, project_id, type, title, state, "
                "created_by_member_id) VALUES ($1, $2, $3, $4, 'task', 'Imported', 'backlog', $5)",
                organization.id,
                uuid.uuid4(),
                f"T-{secrets.token_hex(6)}",
                organization.project_id,
                placeholder,
            )
        await connection.execute(
            "INSERT INTO baton.session_log_lines (org_id, id, project_id, member_id, outcome_text_id, at) "
            "SELECT $1, $2, $3, $4, t.id, now() FROM baton.texts t WHERE false",
            organization.id,
            uuid.uuid4(),
            organization.project_id,
            placeholder,
        )
    counted = await in_unit(settings(organization), lambda: references.count(organization.id, placeholder))
    moved = await in_unit(
        settings(organization), lambda: references.move(organization.id, placeholder, organization.member_id)
    )
    after = await in_unit(settings(organization), lambda: references.count(organization.id, placeholder))
    assert (counted.items, counted.lessons, counted.imported_records) == (2, 0, 0)
    assert moved == counted
    assert after.items == 0


async def test_capacities_and_a_device_approvals_use_are_kept_and_the_latest_approval_is_found_in_any_state(
    identity: Any, organization: Any
) -> None:
    members, agents, store = SqlMembers(), SqlAgents(), SqlDeviceAuthorizations()

    async def set_capacities() -> None:
        member = await members.get(organization.id, organization.member_id)
        agent = await agents.get(organization.id, organization.agent_id)
        assert member is not None
        assert agent is not None
        assert (member.capacity, agent.capacity) == (5, 3)  # the defaults
        member.set_capacity(8)
        agent.set_capacity(2)
        await members.save(member, member.version - 1)
        await agents.save(agent, agent.version - 1)

    await in_unit(settings(organization), set_capacities)
    member = await in_unit(settings(organization), lambda: members.get(organization.id, organization.member_id))
    agent = await in_unit(settings(organization), lambda: agents.get(organization.id, organization.agent_id))
    assert (member.capacity if member else None, agent.capacity if agent else None) == (8, 2)

    code = "".join(secrets.choice("BCDFGHJKLMNPQRSTVWXZ") for _ in range(4)) + "-GHJK"
    authorization = DeviceAuthorization(
        uuid.uuid4(),
        sha(secrets.token_hex(8)),
        code,
        "ana-mbp",
        "macos",
        sha("install"),
        T0,
        T0 + dt.timedelta(minutes=10),
    )
    resolver = TransactionSettings.resolver("device")
    await in_unit(resolver, lambda: store.add(authorization))
    authorization.status = DeviceLoginStatus.CONSUMED
    authorization.used_at = T0 + dt.timedelta(minutes=2)
    await in_unit(resolver, lambda: store.save(authorization))
    latest = await in_unit(resolver, lambda: store.latest_by_user_code(code))
    assert latest is not None
    assert (latest.id, latest.status, latest.used_at) == (
        authorization.id,
        DeviceLoginStatus.CONSUMED,
        T0 + dt.timedelta(minutes=2),
    )
    assert await in_unit(resolver, lambda: store.pending_by_user_code(code)) is None
    assert await in_unit(resolver, lambda: store.latest_by_user_code("ZZZZ-ZZZZ")) is None


async def test_a_persons_capabilities_are_replaced_as_a_set_and_read_for_many_people_at_once(
    baton: Any, identity: Any, organization: Any
) -> None:
    members = SqlMembers()
    bea = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Bea')",
            organization.id,
            bea,
        )
    ana = organization.member_id
    await in_unit(
        settings(organization), lambda: members.set_capabilities(organization.id, ana, ["writing", "research"])
    )
    await in_unit(settings(organization), lambda: members.set_capabilities(organization.id, bea, ["data_analysis"]))
    async with baton.connect() as connection:
        before = await connection.fetchval(
            "SELECT sys_from_txn FROM baton.member_capabilities "
            "WHERE org_id = $1 AND member_id = $2 AND capability = 'research'",
            organization.id,
            ana,
        )
    await in_unit(
        settings(organization), lambda: members.set_capabilities(organization.id, ana, ["research", "statistics"])
    )
    found = await in_unit(
        settings(organization), lambda: members.capabilities(organization.id, [ana, bea, uuid.uuid4()])
    )
    assert found == {ana: ("research", "statistics"), bea: ("data_analysis",)}
    async with baton.connect() as connection:
        after = await connection.fetchval(
            "SELECT sys_from_txn FROM baton.member_capabilities "
            "WHERE org_id = $1 AND member_id = $2 AND capability = 'research'",
            organization.id,
            ana,
        )
        gone = await connection.fetchval(
            "SELECT count(*) FROM baton.member_capabilities_history WHERE org_id = $1 AND member_id = $2 "
            "AND capability = 'writing'",
            organization.id,
            ana,
        )
    assert after == before  # a capability kept is not rewritten
    assert gone == 1
    assert await in_unit(settings(organization), lambda: members.capabilities(organization.id, [])) == {}


def away(org: Any, number: int, starts: int, ends: int) -> AwayPeriod:
    day = dt.date(2027, 1, 1)
    return AwayPeriod(
        org_id=org.id,
        id=uuid.UUID(int=number, version=4),
        member_id=org.member_id,
        starts_on=day + dt.timedelta(days=starts),
        ends_on=day + dt.timedelta(days=ends),
        created_at=T0,
    )


async def test_away_periods_are_listed_from_a_day_counted_found_for_many_and_removed(
    identity: Any, organization: Any
) -> None:
    periods = SqlAwayPeriods()
    # ids in the opposite order of the dates: the lists are by start, not by id
    made = [
        away(organization, 4, 1, 3),
        away(organization, 3, 10, 12),
        away(organization, 2, 20, 20),
        away(organization, 1, -9, -5),
    ]

    async def add() -> None:
        for period in made:
            await periods.add(period)

    await in_unit(settings(organization), add)
    today = dt.date(2027, 1, 2)
    pages, cursor = [], None
    while True:
        page = await in_unit(
            settings(organization),
            lambda cursor=cursor: periods.list(
                organization.id, organization.member_id, PageRequest.of(2, cursor), ends_on_or_after=today
            ),
        )
        pages.append([period.id.int & 0xFF for period in page.items])
        if page.next_cursor is None:
            break
        cursor = page.next_cursor
    assert pages == [[4, 3], [2]]  # the period that ended before the day is left out
    upcoming = await in_unit(
        settings(organization),
        lambda: periods.upcoming(organization.id, [organization.member_id, uuid.uuid4()], ends_on_or_after=today),
    )
    assert {member: [p.id.int & 0xFF for p in found] for member, found in upcoming.items()} == {
        organization.member_id: [4, 3, 2]
    }
    count = await in_unit(
        settings(organization),
        lambda: periods.count_upcoming(organization.id, organization.member_id, ends_on_or_after=today),
    )
    assert count == 3
    assert await in_unit(settings(organization), lambda: periods.get(organization.id, made[0].id)) == made[0]
    assert await in_unit(settings(organization), lambda: periods.delete(organization.id, made[0].id)) is True
    assert await in_unit(settings(organization), lambda: periods.delete(organization.id, made[0].id)) is False
    removed = await in_unit(
        settings(organization), lambda: periods.delete_for_member(organization.id, organization.member_id)
    )
    assert removed == 3


async def test_erasure_takes_a_pseudonym_renames_devices_drops_invitations_and_reaches_away_periods_and_history(
    baton: Any, identity: Any, organization: Any
) -> None:
    from baton_server.journal.adapters.persistence import TextRepository
    from baton_server.journal.domain.entries import StoredText
    from baton_server.shared.kernel.events import TextField

    organizations, members, devices = SqlOrganizations(), SqlMembers(), SqlDevices()
    invitations, periods, texts = SqlInvitations(), SqlAwayPeriods(), TextRepository()
    bea = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Bea', 'Bea@Example.test')",
            organization.id,
            bea,
        )
        for name in ("bea-laptop", "bea-desktop"):
            await connection.execute(
                "INSERT INTO devices (org_id, id, member_id, kind, name, platform) "
                "VALUES ($1, $2, $3, 'local', $4, 'linux')",
                organization.id,
                uuid.uuid4(),
                bea,
                name,
            )
        for email, member in (("bea@example.test", None), ("other@example.test", None), ("accepted@example.test", bea)):
            await connection.execute(
                "INSERT INTO invitations (org_id, id, email, invited_by, expires_at, member_id) "
                "VALUES ($1, $2, $3, $4, now() + interval '7 days', $5)",
                organization.id,
                uuid.uuid4(),
                email,
                organization.member_id,
                member,
            )

    async def mark_away() -> uuid.UUID:
        note = StoredText.commit(uuid.uuid4(), TextField("note", "at the clinic", bea))
        await texts.add(organization.id, note)
        period = away(organization, 9, 1, 2)
        period.member_id, period.note_text_id = bea, note.id
        await periods.add(period)
        return note.id

    note_id = await in_unit(settings(organization), mark_away)
    await in_unit(settings(organization), lambda: members.set_capabilities(organization.id, bea, ["statistics"]))

    async def erase() -> tuple[int, ...]:
        first = await organizations.next_pseudonym(organization.id)
        second = await organizations.next_pseudonym(organization.id)
        member = await members.get(organization.id, bea)
        assert member is not None
        member.erase(pseudonym_no=second, now=T0)
        await members.save(member, member.version - 1)
        renamed = await devices.pseudonymize_for_member(organization.id, bea)
        dropped = await invitations.delete_for_member(organization.id, bea, "bea@example.test")
        away_removed = await periods.delete_for_member(organization.id, bea)
        await members.set_capabilities(organization.id, bea, [])
        rewritten = await members.erase_history(organization.id, bea)
        return first, second, renamed, dropped, away_removed, rewritten

    first, second, renamed, dropped, away_removed, rewritten = await in_unit(settings(organization), erase)
    assert (second - first, renamed, dropped, away_removed) == (1, 2, 2, 1)
    assert rewritten >= 2  # the away note erased and the period's past version removed, at least
    erased = await in_unit(settings(organization), lambda: members.get(organization.id, bea))
    assert erased is not None
    assert (erased.display_name, erased.email, erased.pseudonym_no, erased.erased_at is not None) == (
        f"former member {second}",
        None,
        second,
        True,
    )
    async with baton.connect() as connection:
        names = await connection.fetch(
            "SELECT name FROM baton.devices WHERE org_id = $1 AND member_id = $2 ORDER BY created_at, id",
            organization.id,
            bea,
        )
        note = await connection.fetchrow(
            "SELECT body, erased_at FROM baton.texts WHERE org_id = $1 AND id = $2", organization.id, note_id
        )
        history = await connection.fetchval(
            "SELECT (SELECT count(*) FROM baton.member_away_periods_history WHERE org_id = $1 AND member_id = $2) "
            "+ (SELECT count(*) FROM baton.member_capabilities_history WHERE org_id = $1 AND member_id = $2)",
            organization.id,
            bea,
        )
        left = await connection.fetch(
            "SELECT email FROM baton.invitations WHERE org_id = $1 AND (member_id = $2 OR email IS NOT NULL)",
            organization.id,
            bea,
        )
    assert [row["name"] for row in names] == ["former device 1", "former device 2"]
    assert (note["body"], note["erased_at"] is not None, history) == (None, True, 0)
    assert [row["email"] for row in left] == ["other@example.test"]


async def test_a_member_and_a_team_stay_locked_until_the_unit_ends(
    baton: Any, identity: Any, organization: Any
) -> None:
    members, teams = SqlMembers(), SqlTeams()

    async def hold() -> tuple[bool, bool]:
        member = await members.lock(organization.id, organization.member_id)
        team = await teams.lock(organization.id, organization.team_id)
        assert member is not None
        assert team is not None
        blocked = []
        async with baton.connect("baton_app") as other, other.transaction():
            await other.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
            for table, key in (("members", organization.member_id), ("teams", organization.team_id)):
                try:
                    async with other.transaction():  # a savepoint per probe: a refused lock aborts only it
                        await other.execute(
                            f"SELECT 1 FROM baton.{table} WHERE org_id = $1 AND id = $2 FOR UPDATE NOWAIT",  # noqa: S608
                            organization.id,
                            key,
                        )
                    blocked.append(False)
                except asyncpg.LockNotAvailableError:
                    blocked.append(True)
        return blocked[0], blocked[1]

    assert await in_unit(settings(organization), hold) == (True, True)
    assert await in_unit(settings(organization), lambda: members.lock(organization.id, uuid.uuid4())) is None


async def test_identity_reads_as_of_a_position_answer_the_state_then(
    baton: Any, identity: Any, organization: Any
) -> None:
    from baton_server.shared.persistence.positions import Resolved

    teams, members, organizations = SqlTeams(), SqlMembers(), SqlOrganizations()
    await in_unit(
        settings(organization), lambda: members.set_capabilities(organization.id, organization.member_id, ["research"])
    )
    async with baton.connect() as connection:
        then = await connection.fetchrow(
            "SELECT position, committed_at FROM baton.journal_transactions WHERE org_id = $1 "
            "ORDER BY position DESC LIMIT 1",
            organization.id,
        )
    moment = Resolved(int(then["position"]), then["committed_at"], int(then["position"]))
    async with baton.transaction("baton_app", organization.id) as connection:  # later changes
        await connection.execute(
            "UPDATE baton.teams SET name = 'Platform', version = version + 1 WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.team_id,
        )
        await connection.execute(
            "UPDATE baton.members SET capacity = 9, version = version + 1 WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.member_id,
        )
        await connection.execute(
            "UPDATE baton.organizations SET take_requests_per_person = 4, version = version + 1 WHERE id = $1",
            organization.id,
        )
    await in_unit(
        settings(organization), lambda: members.set_capabilities(organization.id, organization.member_id, ["writing"])
    )

    async def read(at: Any) -> tuple[Any, ...]:
        team = await teams.get(organization.id, organization.team_id, moment=at)
        listed = await teams.list(organization.id, PageRequest(limit=10), moment=at)
        member = await members.get(organization.id, organization.member_id, moment=at)
        found = await members.list(organization.id, PageRequest(limit=10), team_id=None, moment=at)
        org = await organizations.get(organization.id, moment=at)
        capabilities = await members.capabilities(organization.id, [organization.member_id], moment=at)
        return (
            team.name if team else None,
            [t.name for t in listed.items],
            member.capacity if member else None,
            [m.id for m in found.items],
            org.take_requests_per_person if org else None,
            capabilities,
        )

    past = await in_unit(settings(organization), lambda: read(moment), read_only=True, snapshot=True)
    now = await in_unit(settings(organization), lambda: read(None), read_only=True, snapshot=True)
    assert past == ("Core", ["Core"], 5, [organization.member_id], 10, {organization.member_id: ("research",)})
    assert now == ("Platform", ["Platform"], 9, [organization.member_id], 4, {organization.member_id: ("writing",)})
    before_any = Resolved(0, then["committed_at"], int(then["position"]))
    nothing = await in_unit(
        settings(organization),
        lambda: teams.get(organization.id, organization.team_id, moment=before_any),
        read_only=True,
    )
    assert nothing is None
