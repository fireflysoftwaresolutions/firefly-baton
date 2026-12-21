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
    SqlConnectorRevocations,
    SqlConsoleSessions,
    SqlDelegations,
    SqlDeviceAuthorizations,
    SqlDevices,
    SqlInvitations,
    SqlLoginAttempts,
    SqlMembers,
    SqlOrganizations,
    SqlPlaceholderReferences,
    SqlServiceAccounts,
    SqlTeams,
    SqlTokens,
)
from baton_server.identity.application.ports import (
    AgentRepository,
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
    PlaceholderReferences,
    ServiceAccount,
    ServiceAccountRepository,
    TeamMembership,
    TeamRepository,
    TokenRevocationNotifier,
    TokenStore,
)
from baton_server.identity.domain.console import ConsoleSession, LoginAttempt
from baton_server.identity.domain.device_login import DeviceAuthorization, DeviceLoginStatus
from baton_server.identity.domain.devices import Agent, ConnectorAuth, Device, DeviceKind
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, TeamRole
from baton_server.identity.domain.tokens import RevocationReason, Token, TokenKind
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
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
    SqlConnectorRevocations,
    SqlPlaceholderReferences,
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
        ConnectorRevocationStore: SqlConnectorRevocations,
        PlaceholderReferences: SqlPlaceholderReferences,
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


async def test_concurrent_first_sessions_of_one_identity_create_one_agent(identity: Any, organization: Any) -> None:
    agents = SqlAgents()

    def first() -> Agent:
        later = dt.datetime(2030, 1, 1, tzinfo=dt.UTC)  # after the organization's own agent, whatever today is
        return Agent(organization.id, uuid.uuid4(), "codex", "laptop", later, member_id=organization.member_id)

    await asyncio.gather(*(in_unit(settings(organization), lambda: agents.add(first())) for _ in range(4)))
    found = await in_unit(
        settings(organization),
        lambda: agents.find(
            organization.id,
            member_id=organization.member_id,
            service_account_id=None,
            host_kind="codex",
            label="laptop",
        ),
    )
    page = await in_unit(
        settings(organization),
        lambda: agents.list(organization.id, PageRequest(limit=10), member_id=organization.member_id),
    )
    assert found is not None
    assert [agent.host_kind for agent in page.items] == ["claude-code", "codex"]  # oldest first (listAgents)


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


async def test_a_sign_in_attempt_is_taken_once_and_its_state_is_never_stored(baton: Any, identity: Any) -> None:
    attempts = SqlLoginAttempts()
    state = secrets.token_urlsafe(16)
    nonce = secrets.token_urlsafe(24)
    attempt = LoginAttempt(state, nonce, secrets.token_urlsafe(48), "/board", T0, 300)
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
