"""The identity controls this context enforces: step-up for privileged work (C-BE-08), a fresh sign-in on the
console (C-BE-03), refused approvals that still count (C-BE-05), connector header tokens (D45), delegations
(D11), the history access reason (D51), team leads, invitations, devices and the connector watermark (C-SE-04)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.identity.application.accounts import DelegationService, ServiceAccountService
from baton_server.identity.application.authentication import console_principal, require_recent_sign_in
from baton_server.identity.application.devices import DeviceService
from baton_server.identity.application.history import HistoryAccess
from baton_server.identity.application.outbound import ClientNetwork
from baton_server.identity.application.people import InvitationService, MemberService
from baton_server.identity.application.teams import TeamService
from baton_server.identity.domain.accounts import ServiceAccount
from baton_server.identity.domain.console import ConsoleSession, IdTokenClaims, check_id_token, signed_in_at
from baton_server.identity.domain.devices import Agent, ConnectorAuth, Device
from baton_server.identity.domain.events import DeviceRevoked, MemberDeactivated
from baton_server.identity.domain.history import HistoryOperation
from baton_server.identity.domain.joining import email_key
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.identity.domain.teams import Invitation, Team, TeamMembership, TeamRole
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    NotFound,
    StaleVersion,
    TransitionNotAllowed,
    Unauthorized,
    ValidationFailed,
    aftermath_of,
)
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Scope, Surface
from packages.server.tests.unit.identity.fakes import (
    Agents,
    ConsoleSessions,
    Delegations,
    Invitations,
    Notices,
    Organizations,
    Projects,
    References,
    ServiceAccounts,
    Teams,
    Watermarks,
    active_member,
)
from packages.server.tests.unit.identity.test_identity_services import ANA, ORG, World
from packages.server.tests.unit.shared.clock import START

BEA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
CLIENT = "dyn-claude-1"


class Directory(World):
    """The services world plus the directory services over the same in-memory state."""

    def __init__(self) -> None:
        super().__init__()
        self.state.members[BEA] = active_member(ORG, BEA, START)
        self.state.members[BEA].display_name = "Bea"
        self.teams = Teams(self.state)
        self.delegations = Delegations(self.state)
        self.watermarks = Watermarks(self.state)
        self.references = References()
        self.member_service = MemberService(
            self.members,
            self.teams,
            self.organizations,
            self.tokens,
            self.notifier,
            ConsoleSessions(self.state),
            self.delegations,
            self.references,
            self.authenticator,
            self.journal,
            self.facts,
            self.clock,
        )
        self.projects = Projects()
        self.notices = Notices()
        self.team_service = TeamService(
            self.teams,
            self.members,
            self.organizations,
            self.projects,
            self.notices,
            self.journal,
            self.facts,
            self.clock,
        )
        self.invitation_service = InvitationService(
            Invitations(self.state), self.teams, self.journal, self.clock, self.members, Organizations(self.state)
        )
        self.device_service = DeviceService(
            self.devices,
            Agents(self.state),
            self.tokens,
            self.notifier,
            self.watermarks,
            self.journal,
            self.facts,
            self.clock,
            self.teams,
        )
        self.accounts = ServiceAccountService(
            ServiceAccounts(self.state),
            self.tokens,
            self.notifier,
            self.journal,
            self.clock,
        )
        self.delegation_service = DelegationService(
            self.delegations,
            ServiceAccounts(self.state),
            self.organizations,
            self.members,
            self.tokens,
            self.notifier,
            self.journal,
            self.clock,
        )

    def as_member(self, member_id: uuid.UUID, role: OrgRole, *, signed_in: dt.timedelta) -> Principal:
        session, _, _ = ConsoleSession.open(
            org_id=ORG,
            session_id=uuid.uuid4(),
            member_id=member_id,
            baton_session_id=uuid.uuid4(),
            now=self.clock.current,
            auth_time=self.clock.current - signed_in,
        )
        self.state.members[member_id].org_role = role
        return console_principal(session, role)

    def profile_changes(self) -> list[object]:
        return [
            entry.payload
            for entries in self.journal_store.entries_by_chain.values()
            for entry in entries
            if entry.type == "member.profile_changed"
        ]

    def fresh_admin(self) -> Principal:
        return self.as_member(ANA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=1))

    def stale_admin(self) -> Principal:
        return self.as_member(ANA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=20))


def _claims(**changes: object) -> IdTokenClaims:
    values: dict[str, object] = {
        "issuer": "https://id.example",
        "subject": "sub",
        "audience": ("baton-console",),
        "authorized_party": "baton-console",
        "expires_at": START + dt.timedelta(minutes=5),
        "issued_at": START,
        "nonce": "n" * 22,
        "auth_time": START,
        "email": None,
        "email_verified": False,
        "name": None,
    }
    values.update(changes)
    return IdTokenClaims(**values)  # type: ignore[arg-type]


# -- the console's sign-in time ---------------------------------------------------------------------------------------


def test_an_id_token_without_auth_time_grants_no_step_up() -> None:
    """A provider that leaves out auth_time proves no recent sign-in: admin work and approvals ask again."""
    session, _, _ = ConsoleSession.open(
        org_id=ORG,
        session_id=uuid.uuid4(),
        member_id=ANA,
        baton_session_id=uuid.uuid4(),
        now=START,
        auth_time=signed_in_at(_claims(auth_time=None), START),
    )
    assert not console_principal(session, OrgRole.ADMIN).stepped_up(START)
    assert signed_in_at(_claims(auth_time=START - dt.timedelta(minutes=3)), START) == START - dt.timedelta(minutes=3)


def test_a_step_up_sign_in_needs_a_fresh_auth_time() -> None:
    check = {"issuer": "https://id.example", "client_id": "baton-console", "nonce": "n" * 22, "now": START}
    check_id_token(_claims(auth_time=START - dt.timedelta(seconds=30)), max_age_seconds=0, **check)
    with pytest.raises(ValidationFailed) as stale:
        check_id_token(_claims(auth_time=START - dt.timedelta(minutes=10)), max_age_seconds=0, **check)
    assert stale.value.extensions["errors"] == [{"pointer": "/auth_time", "message": "not a fresh sign-in"}]
    with pytest.raises(ValidationFailed):
        check_id_token(_claims(auth_time=None), max_age_seconds=0, **check)
    check_id_token(_claims(auth_time=None), **check)


# -- device approval ---------------------------------------------------------------------------------------------------


async def test_a_refused_approval_still_counts_against_the_code() -> None:
    """The refusal rolls its unit back; the failed approval is written by the aftermath, in a unit of its own."""
    world = Directory()
    code = await world.device_login.request_code(
        device_name="x", platform="linux", install_id_hash_hex="ab" * 32, network=_network()
    )
    stale = world.clock.current - dt.timedelta(minutes=6)
    with pytest.raises(Forbidden) as refused:
        await world.device_login.decide(
            world.console(), entered=code.user_code, approve=True, device_name=None, signed_in_at=stale
        )
    assert refused.value.code == "recent-sign-in-required"
    aftermath = aftermath_of(refused.value)
    assert aftermath is not None
    authorization = next(iter(world.state.authorizations.values()))
    before = authorization.failed_approvals
    await aftermath()
    assert authorization.failed_approvals == before + 1


async def test_an_admin_token_request_needs_an_admin_signed_in_within_fifteen_minutes() -> None:
    world = Directory()
    await world.login()
    code = await world.device_login.request_code(
        device_name="x", platform="linux", install_id_hash_hex="ab" * 32, network=_network(), purpose="admin"
    )
    with pytest.raises(Forbidden) as refused:
        await world.device_login.decide(
            world.stale_admin(),
            entered=code.user_code,
            approve=True,
            device_name=None,
            signed_in_at=world.clock.current - dt.timedelta(minutes=1),
        )
    assert refused.value.code == "recent-sign-in-required"


# -- tokens -----------------------------------------------------------------------------------------------------------


async def test_revoking_another_members_token_needs_a_fresh_admin_sign_in() -> None:
    world = Directory()
    await world.login()
    token = next(iter(world.state.tokens.values()))
    world.state.members[BEA].org_role = OrgRole.ADMIN
    stale = world.as_member(BEA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=20))
    with pytest.raises(Forbidden) as refused:
        await world.token_service.revoke(
            stale, token.id, reason="left the laptop at the airport", compromised=False, usable_from=None
        )
    assert refused.value.code == "recent-sign-in-required"
    fresh = world.as_member(BEA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=1))
    revoked = await world.token_service.revoke(
        fresh, token.id, reason="left the laptop at the airport", compromised=False, usable_from=None
    )
    assert revoked.revoked_reason is not None
    assert revoked.revoked_reason.value == "admin"


async def test_a_member_revokes_their_own_token_without_step_up() -> None:
    world = Directory()
    await world.login()
    token = next(iter(world.state.tokens.values()))
    own = world.as_member(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=3))
    revoked = await world.token_service.revoke(
        own, token.id, reason="rotating this laptop out", compromised=False, usable_from=None
    )
    assert revoked.revoked_reason is not None
    assert revoked.revoked_reason.value == "logout"


async def test_service_tokens_need_a_fresh_admin_sign_in() -> None:
    world = Directory()
    world.state.organizations[ORG].surfaces[Surface.API_TOKENS] = True
    account = ServiceAccount(ORG, uuid.uuid4(), "forge", True, ANA, START)
    world.state.service_accounts[account.id] = account
    with pytest.raises(Forbidden) as refused:
        await world.token_service.create_service_token(
            world.stale_admin(), account.id, scopes=frozenset({Scope.READ}), project_ids=None, expires_in_days=30
        )
    assert refused.value.code == "recent-sign-in-required"
    issued = await world.token_service.create_service_token(
        world.fresh_admin(), account.id, scopes=frozenset({Scope.READ}), project_ids=None, expires_in_days=30
    )
    assert issued.token.kind is TokenKind.SERVICE


async def test_a_service_token_ends_the_days_asked_after_its_issue_and_never_past_365() -> None:
    """AC-488: a service account token of 365 days ends 365 days after its issue; one of 400 is refused at its
    field."""
    world = Directory()
    world.state.organizations[ORG].surfaces[Surface.API_TOKENS] = True
    account = ServiceAccount(ORG, uuid.uuid4(), "forge", True, ANA, START)
    world.state.service_accounts[account.id] = account

    async def ask(days: int) -> Any:
        return await world.token_service.create_service_token(
            world.fresh_admin(), account.id, scopes=frozenset({Scope.READ}), project_ids=None, expires_in_days=days
        )

    with pytest.raises(ValidationFailed) as refused:
        await ask(400)
    assert [error["pointer"] for error in refused.value.extensions["errors"]] == ["/expires_in_days"]
    issued = await ask(365)
    assert issued.token.expires_at == issued.token.created_at + dt.timedelta(days=365)


async def test_a_connector_header_token_gets_a_header_token_device_without_a_client_id() -> None:
    world = Directory()
    world.state.organizations[ORG].surfaces[Surface.CLAUDE_CONNECTORS] = True
    issued = await world.token_service.create_connector_token(
        world.console(), name="claude.ai personal", scopes=frozenset({Scope.READ}), project_ids=None
    )
    device = world.state.devices[issued.token.device_id or uuid.uuid4()]
    assert (device.connector_auth, device.mcp_client_id, device.connector_host) == (
        ConnectorAuth.HEADER_TOKEN,
        None,
        "claude-ai",
    )
    assert issued.token.expires_at - issued.token.created_at == dt.timedelta(days=30)


async def test_disabling_a_service_account_revokes_its_tokens() -> None:
    world = Directory()
    world.state.organizations[ORG].surfaces[Surface.API_TOKENS] = True
    account = ServiceAccount(ORG, uuid.uuid4(), "forge", True, ANA, START)
    world.state.service_accounts[account.id] = account
    issued = await world.token_service.create_service_token(
        world.fresh_admin(), account.id, scopes=frozenset({Scope.READ}), project_ids=None, expires_in_days=30
    )
    await world.accounts.update(
        world.fresh_admin(), account.id, based_on=1, active=False, reason="forge is retired now"
    )
    assert world.state.tokens[issued.token.id].revoked_at is not None
    assert issued.token.id in world.state.notified


async def test_enabling_a_disabled_service_account_journals_it_once_with_the_admins_reason() -> None:
    world = Directory()
    account = ServiceAccount(ORG, uuid.uuid4(), "forge", False, ANA, START)
    world.state.service_accounts[account.id] = account

    admin = world.fresh_admin()
    await world.accounts.update(admin, account.id, based_on=1, active=True, reason="forge runs the audit")
    await world.accounts.update(admin, account.id, based_on=2, active=True, reason="it still runs the audit")

    journaled = [
        (entry.type, entry.subject_id, [(text.field, text.body, text.author_member_id) for text in entry.texts])
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type.startswith("service_account.")
    ]
    assert journaled == [("service_account.enabled", str(account.id), [("reason", "forge runs the audit", ANA)])]
    assert world.state.service_accounts[account.id].active


# -- delegations ------------------------------------------------------------------------------------------------------


async def test_a_delegation_carries_only_scopes_the_member_holds() -> None:
    world = Directory()
    world.state.organizations[ORG].surfaces[Surface.API_TOKENS] = True
    account = ServiceAccount(ORG, uuid.uuid4(), "forge", True, ANA, START)
    world.state.service_accounts[account.id] = account
    device = await world.authenticator.authenticate_bearer(await world.login(), "r")
    reader = Principal(
        **{**{f: getattr(device, f) for f in device.__dataclass_fields__}, "scopes": frozenset({Scope.READ})}
    )
    project = uuid.uuid4()
    with pytest.raises(Forbidden, match="claims"):
        await world.delegation_service.create(
            reader,
            service_account_id=account.id,
            scopes=frozenset({Scope.READ, Scope.CLAIMS}),
            project_ids=[project],
            days=7,
        )
    view = await world.delegation_service.create(
        reader, service_account_id=account.id, scopes=frozenset({Scope.READ}), project_ids=[project], days=7
    )
    assert view.delegation.scopes == {Scope.READ}
    assert view.member is not None
    assert view.member.id == ANA


async def test_a_delegation_needs_the_api_tokens_surface() -> None:
    world = Directory()
    account = ServiceAccount(ORG, uuid.uuid4(), "forge", True, ANA, START)
    world.state.service_accounts[account.id] = account
    with pytest.raises(Forbidden) as refused:
        await world.delegation_service.create(
            world.console(),
            service_account_id=account.id,
            scopes=frozenset({Scope.READ}),
            project_ids=[uuid.uuid4()],
            days=7,
        )
    assert refused.value.code == "surface-disabled"


async def test_revoking_another_members_delegation_needs_a_fresh_admin_sign_in() -> None:
    """Bea, an admin, ends Ana's delegation to forge only with a console sign-in under 15 minutes old: a stale one
    answers recent-sign-in-required and the delegation stays live."""
    world = Directory()
    world.state.organizations[ORG].surfaces[Surface.API_TOKENS] = True
    account = ServiceAccount(ORG, uuid.uuid4(), "forge", True, ANA, START)
    world.state.service_accounts[account.id] = account
    ana = world.as_member(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(minutes=1))
    granted = await world.delegation_service.create(
        ana, service_account_id=account.id, scopes=frozenset({Scope.READ}), project_ids=[uuid.uuid4()], days=7
    )
    stale = world.as_member(BEA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=20))

    with pytest.raises(Forbidden) as refused:
        await world.delegation_service.revoke(stale, granted.delegation.id)

    assert refused.value.code == "recent-sign-in-required"
    assert world.state.delegations[granted.delegation.id].revoked_at is None
    fresh = world.as_member(BEA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=1))
    revoked = await world.delegation_service.revoke(fresh, granted.delegation.id)
    assert revoked.delegation.revoked_at is not None


# -- the history access reason (D51) ----------------------------------------------------------------------------------


async def test_reading_another_members_history_needs_a_role_and_a_reason_and_is_journaled() -> None:
    world = Directory()
    history = HistoryAccess(world.journal)
    member = world.as_member(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=1))
    with pytest.raises(Forbidden):
        await history.permit(
            member,
            subject_member_id=BEA,
            operation=HistoryOperation.LIST_SESSIONS,
            filters=["member"],
            reason_header="x" * 20,
        )
    auditor = world.as_member(ANA, OrgRole.AUDITOR, signed_in=dt.timedelta(hours=1))
    with pytest.raises(ValidationFailed) as missing:
        await history.permit(
            auditor,
            subject_member_id=BEA,
            operation=HistoryOperation.LIST_SESSIONS,
            filters=["member"],
            reason_header=None,
        )
    assert missing.value.code == "reason-required"
    with pytest.raises(ValidationFailed):
        await history.permit(
            auditor,
            subject_member_id=BEA,
            operation=HistoryOperation.LIST_SESSIONS,
            filters=["member"],
            reason_header="too short",
        )
    assert "access.member_history_read" not in world.journaled()
    read = await history.permit(
        auditor,
        subject_member_id=BEA,
        operation=HistoryOperation.LIST_JOURNAL_ENTRIES,
        filters=["session", "member"],
        reason_header="Incidente%20del%20lunes%3A%20revisi%C3%B3n",
    )
    assert read is not None
    assert read.reason == "Incidente del lunes: revisión"
    entry = read.entry()
    assert (entry.subject_id, entry.payload) == (
        BEA,
        {"operation": "listJournalEntries", "filters": ["member", "session"], "reader_role": "auditor"},
    )
    assert world.journaled().count("access.member_history_read") == 1


async def test_ones_own_history_needs_no_reason() -> None:
    world = Directory()
    history = HistoryAccess(world.journal)
    member = world.as_member(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=1))
    assert (
        await history.permit(
            member,
            subject_member_id=ANA,
            operation=HistoryOperation.LIST_SESSIONS,
            filters=["member"],
            reason_header=None,
        )
        is None
    )
    assert "access.member_history_read" not in world.journaled()


# -- members, teams and invitations -----------------------------------------------------------------------------------


async def test_a_role_change_needs_a_fresh_admin_sign_in_and_spares_the_last_admin() -> None:
    world = Directory()
    with pytest.raises(Forbidden) as stale:
        await world.member_service.update(world.stale_admin(), BEA, based_on=1, org_role=OrgRole.AUDITOR)
    assert stale.value.code == "recent-sign-in-required"
    changed = await world.member_service.update(world.fresh_admin(), BEA, based_on=1, org_role=OrgRole.AUDITOR)
    assert changed.org_role is OrgRole.AUDITOR
    with pytest.raises(Forbidden, match="last active admin"):
        await world.member_service.update(world.fresh_admin(), ANA, based_on=1, org_role=OrgRole.MEMBER)


async def test_a_member_changes_their_own_name_in_the_console_and_never_through_update_member() -> None:
    world = Directory()
    own = world.as_member(BEA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=2))

    renamed = await world.member_service.update_me(own, based_on=1, display_name="Bea  Ruiz", time_zone="Europe/Madrid")

    assert (renamed.display_name, renamed.time_zone) == ("Bea Ruiz", "Europe/Madrid")
    assert world.profile_changes() == [{"changed": ["display_name", "time_zone"]}]
    with pytest.raises(Forbidden):
        await world.member_service.update(own, BEA, based_on=renamed.version, display_name="Bea")
    with pytest.raises(Forbidden):
        await world.member_service.update(own, BEA, based_on=renamed.version, org_role=OrgRole.ADMIN)


async def test_an_agent_never_renames_its_member() -> None:
    world = Directory()
    console = world.as_member(BEA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=2))
    agent = dataclasses.replace(console, surface=Surface.LOCAL, trust=TrustLevel.DEVICE_HOOK, console_session_id=None)

    with pytest.raises(Forbidden, match="console"):
        await world.member_service.update_me(agent, based_on=1, display_name="Mallory", time_zone=None)
    assert world.state.members[BEA].display_name != "Mallory"


async def test_update_me_checks_the_version_and_journals_only_field_names() -> None:
    world = Directory()
    own = world.as_member(BEA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=2))

    with pytest.raises(StaleVersion):
        await world.member_service.update_me(own, based_on=7, display_name="Bea Ruiz", time_zone=None)
    await world.member_service.update_me(own, based_on=1, display_name="Bea Ruiz", time_zone=None)
    unchanged = await world.member_service.update_me(own, based_on=2, display_name="Bea Ruiz", time_zone=None)

    assert unchanged.version == 2
    assert world.profile_changes() == [{"changed": ["display_name"]}]


async def test_an_inactive_member_cannot_change_their_profile() -> None:
    world = Directory()
    own = world.as_member(BEA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=2))
    world.state.members[BEA].status = MemberStatus.DEACTIVATED

    with pytest.raises(TransitionNotAllowed):
        await world.member_service.update_me(own, based_on=1, display_name="Bea Ruiz", time_zone=None)


async def test_an_admin_changes_another_members_profile_only_after_a_fresh_sign_in() -> None:
    world = Directory()

    with pytest.raises(Forbidden) as stale:
        await world.member_service.update(world.stale_admin(), BEA, based_on=1, display_name="Bea Ruiz")
    changed = await world.member_service.update(world.fresh_admin(), BEA, based_on=1, display_name="Bea Ruiz")

    assert stale.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED
    assert changed.display_name == "Bea Ruiz"


async def test_deactivation_ends_tokens_and_names_the_successor() -> None:
    world = Directory()
    token = await world.login()
    team = Team(ORG, uuid.uuid4(), "Core", START)
    world.state.teams[team.id] = team
    world.state.memberships[(team.id, ANA)] = TeamMembership(team.id, ANA, TeamRole.MEMBER, START)
    world.state.memberships[(team.id, BEA)] = TeamMembership(team.id, BEA, TeamRole.LEAD, START)
    world.state.members[BEA].org_role = OrgRole.ADMIN
    admin = world.as_member(BEA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=1))
    seen: list[MemberDeactivated] = []

    async def capture(fact: MemberDeactivated) -> None:
        seen.append(fact)

    world.facts.subscribe(MemberDeactivated, capture)
    member = await world.member_service.deactivate(admin, ANA, successor_id=None, reason="left the company in May")
    assert member.status is MemberStatus.DEACTIVATED
    assert [fact.successor_id for fact in seen] == [BEA]
    assert all(t.revoked_at is not None for t in world.state.tokens.values() if t.subject_member_id == ANA)
    world.ticks += 10
    with pytest.raises(Unauthorized):
        await world.authenticator.authenticate_bearer(token, "r9")


async def test_a_placeholder_merges_into_an_active_person_once() -> None:
    """AC-189 (in part: dialog wording, lessons stay unconfirmed, journal reason): A placeholder is merged into a
    member, with its counts and no way back. AC-117 (in part: the merge of a placeholder into its member later)."""
    world = Directory()
    placeholder = Member(
        ORG,
        uuid.uuid4(),
        MemberKind.PLACEHOLDER,
        MemberStatus.ACTIVE,
        OrgRole.MEMBER,
        "ana@mbp",
        START,
        placeholder_identity="ana@mbp",
    )
    world.state.members[placeholder.id] = placeholder
    preview = await world.member_service.preview_merge(world.stale_admin(), placeholder.id, BEA)
    assert preview.counts.imported_records == 3
    with pytest.raises(Forbidden):
        await world.member_service.merge(world.stale_admin(), placeholder.id, into_id=BEA, reason="the import of May")
    merged = await world.member_service.merge(
        world.fresh_admin(), placeholder.id, into_id=BEA, reason="the import of May"
    )
    assert merged.merged_into_member_id == BEA
    assert merged.former
    assert world.references.moves == [(placeholder.id, BEA)]
    with pytest.raises(Conflict, match="placeholder"):
        await world.member_service.merge(world.fresh_admin(), placeholder.id, into_id=BEA, reason="the import of May")


def _team_with_lead(world: Directory) -> Team:
    team = Team(ORG, uuid.uuid4(), "Core", START)
    world.state.teams[team.id] = team
    world.state.memberships[(team.id, ANA)] = TeamMembership(team.id, ANA, TeamRole.LEAD, START)
    return team


async def test_a_team_lead_acts_on_their_team_only_from_the_console() -> None:
    world = Directory()
    team = _team_with_lead(world)
    console = world.as_member(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(minutes=1))
    agent = dataclasses.replace(console, surface=Surface.LOCAL, trust=TrustLevel.DEVICE_HOOK, console_session_id=None)

    with pytest.raises(Forbidden, match="console"):
        await world.team_service.put_member(agent, team.id, BEA, TeamRole.MEMBER)
    added = await world.team_service.put_member(console, team.id, BEA, TeamRole.MEMBER)

    assert added.role is TeamRole.MEMBER


async def test_an_admin_changes_any_team_after_a_fresh_sign_in_only() -> None:
    world = Directory()
    team = _team_with_lead(world)

    with pytest.raises(Forbidden) as stale:
        await world.team_service.put_member(world.as_member(BEA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=20)),
                                            team.id, BEA, TeamRole.LEAD)  # fmt: skip
    made = await world.team_service.put_member(
        world.as_member(BEA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=1)), team.id, BEA, TeamRole.LEAD
    )

    assert stale.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED
    assert made.role is TeamRole.LEAD


async def test_archived_teams_and_inactive_people_answer_409() -> None:
    world = Directory()
    team = _team_with_lead(world)
    admin = world.as_member(BEA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=1))
    world.state.members[ANA].status = MemberStatus.DEACTIVATED

    with pytest.raises(TransitionNotAllowed):
        await world.team_service.put_member(admin, team.id, ANA, TeamRole.MEMBER)
    team.archived_at = START
    with pytest.raises(TransitionNotAllowed):
        await world.team_service.put_member(admin, team.id, BEA, TeamRole.MEMBER)


async def test_inviting_an_admin_needs_step_up_and_the_journal_never_holds_the_email() -> None:
    world = Directory()
    with pytest.raises(Forbidden) as stale:
        await world.invitation_service.create(
            world.stale_admin(), email="bea@example.org", org_role=OrgRole.ADMIN, team_id=None, team_role=None
        )
    assert stale.value.code == "recent-sign-in-required"
    invitation = await world.invitation_service.create(
        world.stale_admin(), email="carla@example.org", org_role=OrgRole.MEMBER, team_id=None, team_role=None
    )
    assert invitation.email == "carla@example.org"
    payloads = [entry.payload for entries in world.journal_store.entries_by_chain.values() for entry in entries]
    assert payloads
    assert all("carla" not in str(payload) for payload in payloads)


# -- devices and agents -----------------------------------------------------------------------------------------------


async def test_a_member_never_sees_another_members_device() -> None:
    world = Directory()
    await world.login()
    device_id = next(iter(world.state.devices))
    other = world.as_member(BEA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=1))
    with pytest.raises(NotFound):
        await world.device_service.get(other, device_id)
    with pytest.raises(Forbidden):
        await world.device_service.list(other, PageRequest(), member_id=ANA, status=None)


async def test_revoking_an_oauth_connector_records_the_watermark_and_ends_its_tokens() -> None:
    world = Directory()
    device, _ = Device.register_connector(
        org_id=ORG, device_id=uuid.uuid4(), member_id=ANA, host="claude-ai", now=START, client_id=CLIENT
    )
    world.state.devices[device.id] = device
    own = world.as_member(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=1))
    world.clock.advance(minutes=3)
    revoked = await world.device_service.revoke(own, device.id, lost=False, reason="I removed the connector")
    assert not revoked.active
    assert world.state.watermarks[(ANA, CLIENT)] == world.clock.current


async def test_revoking_a_device_locks_its_row_for_update_so_a_session_start_queues_behind_it() -> None:
    """A session start reads the device ``FOR SHARE``: the revocation takes the row ``FOR UPDATE`` before it ends the
    device's sessions, so a start either commits first and its session is ended, or reads the device revoked."""
    world = Directory()
    await world.login()
    device_id = next(iter(world.state.devices))
    own = world.as_member(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=1))

    await world.device_service.revoke(own, device_id, lost=False, reason="I gave the laptop back")

    assert world.devices.locked == [(device_id, False)]


async def test_revoking_another_members_device_needs_a_fresh_admin_sign_in() -> None:
    world = Directory()
    await world.login()
    device_id = next(iter(world.state.devices))
    world.state.members[BEA].org_role = OrgRole.ADMIN
    stale = world.as_member(BEA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=30))
    with pytest.raises(Forbidden) as refused:
        await world.device_service.revoke(stale, device_id, lost=True, reason="reported stolen today")
    assert refused.value.code == "recent-sign-in-required"


def _network() -> ClientNetwork:
    return ClientNetwork(None, None, None)


async def test_a_session_token_changes_only_the_agent_it_calls_as() -> None:
    world = Directory()
    own, _ = Agent.register(
        org_id=ORG, agent_id=uuid.uuid4(), host_kind="claude-code", label="", now=START, member_id=ANA
    )
    other, _ = Agent.register(org_id=ORG, agent_id=uuid.uuid4(), host_kind="codex", label="", now=START, member_id=ANA)
    world.state.agents[own.id] = own
    world.state.agents[other.id] = other
    console = world.as_member(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=1))
    session = dataclasses.replace(
        console, surface=Surface.LOCAL, trust=TrustLevel.DEVICE_HOOK, console_session_id=None,
        token_kind="session", agent_id=own.id,  # noqa: S106 - a token kind, not a secret
    )  # fmt: skip

    with pytest.raises(Forbidden, match="own agent"):
        await world.device_service.update_agent(
            session, other.id, based_on=1, label="renamed", capabilities=None, surfaces=None
        )
    relabeled = await world.device_service.update_agent(
        session, own.id, based_on=1, label="mine", capabilities=None, surfaces=None
    )
    from_console = await world.device_service.update_agent(
        console, other.id, based_on=1, label="also mine", capabilities=None, surfaces=None
    )

    assert (relabeled.label, from_console.label) == ("mine", "also mine")


def test_a_recent_sign_in_is_the_consoles_within_15_minutes_and_never_an_agents_token() -> None:
    world = Directory()
    fresh = world.as_member(BEA, OrgRole.MEMBER, signed_in=dt.timedelta(minutes=14))
    stale = world.as_member(BEA, OrgRole.MEMBER, signed_in=dt.timedelta(minutes=16))
    agent = dataclasses.replace(fresh, surface=Surface.LOCAL, console_session_id=None, step_up_until=None)

    require_recent_sign_in(fresh, world.clock.current)
    for refused in (stale, agent):
        with pytest.raises(Forbidden) as caught:
            require_recent_sign_in(refused, world.clock.current)
        assert caught.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED


async def test_a_device_revocation_journals_what_its_listeners_ended_and_a_second_one_ends_nothing() -> None:
    """ADR 0052 decision 1: the listeners of ``DeviceRevoked`` run in the revocation's unit and count what they
    ended on the fact; ``device.revoked`` reports those counts, after the device's tokens were revoked."""
    world = Directory()
    await world.login()
    device_id = next(iter(world.state.devices))
    seen: list[bool] = []

    async def ended_its_sessions(fact: DeviceRevoked) -> None:
        seen.append(all(token.revoked_at is not None for token in world.state.tokens.values()))
        fact.ended.sessions_ended += 2
        fact.ended.claims_released += 3

    world.facts.subscribe(DeviceRevoked, ended_its_sessions)
    own = world.as_member(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=1))

    await world.device_service.revoke(own, device_id, lost=True, reason="left it on the train")

    revoked = [
        entry.payload
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == "device.revoked"
    ]
    assert revoked == [{"reason": "lost", "tokens_revoked": 1, "sessions_ended": 2, "claims_released": 3}]
    assert seen == [True]
    with pytest.raises(Conflict):
        await world.device_service.revoke(own, device_id, lost=True, reason="left it on the train")
    assert seen == [True], "a second revocation publishes nothing"


@pytest.mark.parametrize("status", [MemberStatus.ACTIVE, MemberStatus.DEACTIVATED])
async def test_inviting_an_email_a_member_holds_answers_already_member_and_invites_nobody(status: MemberStatus) -> None:
    """D342, D355: the email of an active or deactivated member, compared trimmed, NFC and case-folded."""
    world = Directory()
    world.state.members[BEA].email = "Bea.Lopez@Example.org"
    world.state.members[BEA].status = status
    open_before = len(world.state.invitations)

    with pytest.raises(Conflict) as refused:
        await world.invitation_service.create(
            world.stale_admin(), email="  bea.lopez@example.ORG ", org_role=OrgRole.MEMBER, team_id=None, team_role=None
        )

    assert refused.value.code == "already-member"
    assert len(world.state.invitations) == open_before
    name, organization = world.state.members[BEA].display_name, world.state.organizations[ORG].name
    assert refused.value.detail == (
        f"{name} is a deactivated member of {organization}. Reactivate them in People, then send them a link from "
        "Organization > Sign-in."
        if status is MemberStatus.DEACTIVATED
        else f"{name} is already a member of {organization}. Send them a link from Organization > Sign-in to move "
        "their sign-in."
    )


def _entries(world: Directory) -> list[tuple[str, str, dict[str, object]]]:
    return [
        (entry.type, str(entry.subject_id), dict(entry.payload))
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
    ]


async def _invite(world: Directory, email: str) -> Invitation:
    return await world.invitation_service.create(
        world.stale_admin(), email=email, org_role=OrgRole.MEMBER, team_id=None, team_role=None
    )


async def test_an_email_with_an_open_invitation_answers_invitation_open_naming_it() -> None:
    """D437: the email compared as sign-in compares it; the problem names the open invitation by its id only."""
    world = Directory()
    first = await _invite(world, "carla.ruiz@example.org")
    world.clock.advance(days=13)
    before = _entries(world)

    with pytest.raises(Conflict) as refused:
        await _invite(world, "  Carla.Ruiz@EXAMPLE.org ")

    assert refused.value.code == "invitation-open"
    assert refused.value.extensions == {"invitation": encode("inv", first.id)}
    assert "carla" not in refused.value.detail.lower()
    assert list(world.state.invitations) == [first.id]
    assert _entries(world) == before


async def test_an_expired_invitation_is_replaced_and_both_are_journaled() -> None:
    """D437: the expired, unaccepted invitation goes in the same unit; member.invitation_replaced names the new one
    and comes before its member.invited, and neither names the email."""
    world = Directory()
    old = await _invite(world, "ana@example.com")
    world.clock.advance(days=14)

    new = await _invite(world, "Ana@Example.com")

    assert list(world.state.invitations) == [new.id]
    assert _entries(world)[-2:] == [
        ("member.invitation_replaced", str(old.id), {"replaced_by": str(new.id)}),
        ("member.invited", str(new.id), {"org_role": "member"}),
    ]
    assert all("ana@" not in str(payload).lower() for _, _, payload in _entries(world))


async def test_a_non_admin_learns_nothing_about_open_invitations() -> None:
    """403 before any lookup: a member who sends an invited email gets the same refusal as any other email, and
    nothing is read of invitations, of the members who hold the email, or of the team."""
    world = Directory()
    await _invite(world, "carla.ruiz@example.org")
    team = Team(ORG, uuid.uuid4(), "Field research", START)
    world.state.teams[team.id] = team
    looked_up: list[str] = []
    service = world.invitation_service
    for owner, name in (
        (service._invitations, "unaccepted_for"),
        (service._members, "holding_email"),
        (service._teams, "get"),
    ):
        original = getattr(owner, name)

        async def spy(*args: Any, _name: str = name, _original: Any = original, **kwargs: Any) -> Any:
            looked_up.append(_name)
            return await _original(*args, **kwargs)

        setattr(owner, name, spy)
    member = world.as_member(BEA, OrgRole.MEMBER, signed_in=dt.timedelta(minutes=1))
    refusals = []
    for email in ("carla.ruiz@example.org", "nobody@example.org"):
        with pytest.raises(Forbidden) as refused:
            await world.invitation_service.create(
                member, email=email, org_role=OrgRole.MEMBER, team_id=team.id, team_role=TeamRole.MEMBER
            )
        refusals.append((refused.value.code, refused.value.detail))

    assert refusals[0] == refusals[1]
    assert refusals[0][0] == "forbidden"
    assert looked_up == []


async def test_withdrawing_an_invitation_journals_its_role_and_never_its_email() -> None:
    """AC-428 (in part: first sign-in joins nothing): D455: deleteInvitation leaves member.invitation_withdrawn,
    subject the invitation."""
    world = Directory()
    invitation = await world.invitation_service.create(
        world.as_member(ANA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=1)),
        email="erin@example.org",
        org_role=OrgRole.AUDITOR,
        team_id=None,
        team_role=None,
    )

    await world.invitation_service.delete(world.stale_admin(), invitation.id)

    assert invitation.id not in world.state.invitations
    assert _entries(world)[-1] == ("member.invitation_withdrawn", str(invitation.id), {"org_role": "auditor"})
    with pytest.raises(NotFound):
        await world.invitation_service.delete(world.stale_admin(), invitation.id)
    assert [kind for kind, _, _ in _entries(world)].count("member.invitation_withdrawn") == 1


def test_emails_compare_trimmed_nfc_and_case_folded() -> None:
    assert email_key(" STRASSE@example.org ") == email_key("straße@Example.org") == "strasse@example.org"
    assert email_key("\u00e9mile@example.org") == email_key("e\u0301mile@example.org")  # NFC and NFD
    assert email_key("ana@example.org") != email_key("ana@example.org.evil")
    assert email_key("   ") is None
