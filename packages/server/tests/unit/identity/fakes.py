"""In-memory identity ports for unit tests."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Sequence

from baton_server.identity.application.ports import Delegation, ResolvedToken, ServiceAccount
from baton_server.identity.domain.console import ConsoleSession
from baton_server.identity.domain.device_login import DeviceAuthorization, DeviceLoginStatus
from baton_server.identity.domain.devices import Device
from baton_server.identity.domain.organization import Member, MemberStatus, Organization
from baton_server.identity.domain.tokens import RevocationReason, Token, TokenKind
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of


class MemoryIdentity:
    def __init__(self) -> None:
        self.organizations: dict[uuid.UUID, Organization] = {}
        self.members: dict[uuid.UUID, Member] = {}
        self.devices: dict[uuid.UUID, Device] = {}
        self.tokens: dict[uuid.UUID, Token] = {}
        self.service_accounts: dict[uuid.UUID, ServiceAccount] = {}
        self.console: dict[uuid.UUID, ConsoleSession] = {}
        self.authorizations: dict[uuid.UUID, DeviceAuthorization] = {}
        self.resolve_calls = 0
        self.notified: list[uuid.UUID] = []
        self.uses: list[uuid.UUID] = []


class Organizations:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID) -> Organization | None:
        return self.state.organizations.get(org_id)

    async def get_by_slug(self, slug: str) -> Organization | None:
        return next((org for org in self.state.organizations.values() if org.slug == slug), None)

    async def count(self) -> int:
        return len(self.state.organizations)

    async def add(self, organization: Organization) -> None:
        self.state.organizations[organization.id] = organization

    async def save(self, organization: Organization, based_on: int) -> None:
        self.state.organizations[organization.id] = organization


class Members:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Member | None:
        member = self.state.members.get(member_id)
        return member if member is not None and member.org_id == org_id else None

    async def find_by_oidc(self, org_id: uuid.UUID, issuer: str, subject: str) -> Member | None:
        return next(
            (
                m
                for m in self.state.members.values()
                if (m.org_id, m.oidc_issuer, m.oidc_subject) == (org_id, issuer, subject)
            ),
            None,
        )

    async def find_by_email(self, org_id: uuid.UUID, email: str) -> Member | None:
        return next((m for m in self.state.members.values() if m.org_id == org_id and m.email == email), None)

    async def find_by_runner_subject(self, org_id: uuid.UUID, environment_id: uuid.UUID, subject: str) -> Member | None:
        return None

    async def add(self, member: Member) -> None:
        self.state.members[member.id] = member

    async def save(self, member: Member, based_on: int) -> None:
        self.state.members[member.id] = member

    async def count_active_admins(self, org_id: uuid.UUID) -> int:
        return sum(
            1 for m in self.state.members.values() if m.org_id == org_id and m.org_role.value == "admin" and m.active
        )

    async def list(self, org_id: uuid.UUID, page: PageRequest, *, status: str | None = None) -> Page[Member]:
        rows = [m for m in self.state.members.values() if m.org_id == org_id]
        return page_of(rows[: page.limit + 1], page, lambda row: Cursor(None, row.id))

    async def display_names(self, org_id: uuid.UUID, member_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        return {m.id: m.display_name for m in self.state.members.values() if m.id in member_ids}


class Devices:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, device_id: uuid.UUID) -> Device | None:
        return self.state.devices.get(device_id)

    async def find_by_install(self, org_id: uuid.UUID, member_id: uuid.UUID, install_id_hash: bytes) -> Device | None:
        return next(
            (
                d
                for d in self.state.devices.values()
                if d.member_id == member_id and d.install_id_hash == install_id_hash and d.active
            ),
            None,
        )

    async def find_connector(self, org_id: uuid.UUID, member_id: uuid.UUID, client_id: str) -> Device | None:
        return next((d for d in self.state.devices.values() if d.mcp_client_id == client_id), None)

    async def find_cloud(self, org_id: uuid.UUID, member_id: uuid.UUID, environment_id: uuid.UUID) -> Device | None:
        return next((d for d in self.state.devices.values() if d.runner_environment_id == environment_id), None)

    async def count_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        return sum(1 for d in self.state.devices.values() if d.member_id == member_id)

    async def add(self, device: Device) -> None:
        self.state.devices[device.id] = device

    async def save(self, device: Device, based_on: int) -> None:
        self.state.devices[device.id] = device

    async def list(self, org_id: uuid.UUID, page: PageRequest, *, member_id: uuid.UUID | None = None) -> Page[Device]:
        rows = list(self.state.devices.values())
        return page_of(rows[: page.limit + 1], page, lambda row: Cursor(None, row.id))

    async def touch(self, org_id: uuid.UUID, device_id: uuid.UUID, at: dt.datetime) -> None:
        self.state.devices[device_id].last_seen_at = at


class Tokens:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def resolve(self, token_hash: bytes) -> ResolvedToken | None:
        self.state.resolve_calls += 1
        token = next((t for t in self.state.tokens.values() if t.token_hash == token_hash), None)
        return ResolvedToken(token.org_id, token.id, token.kind) if token else None

    async def get(self, org_id: uuid.UUID, token_id: uuid.UUID) -> Token | None:
        token = self.state.tokens.get(token_id)
        return dataclasses.replace(token) if token is not None and token.org_id == org_id else None

    async def add(self, token: Token) -> None:
        self.state.tokens[token.id] = token

    async def save(self, token: Token) -> None:
        self.state.tokens[token.id] = dataclasses.replace(token)

    async def revoke_family(
        self, org_id: uuid.UUID, family_id: uuid.UUID, at: dt.datetime, reason: RevocationReason
    ) -> Sequence[Token]:
        revoked = []
        for token in self.state.tokens.values():
            if token.family == family_id and (
                token.revoked_at is None or token.revoked_reason is RevocationReason.ROTATED
            ):
                token.revoked_at, token.revoked_reason, token.grace_until = at, reason, None
                revoked.append(token)
        return revoked

    async def revoke_where(
        self,
        org_id: uuid.UUID,
        at: dt.datetime,
        reason: RevocationReason,
        *,
        device_id: uuid.UUID | None = None,
        session_id: uuid.UUID | None = None,
        member_id: uuid.UUID | None = None,
    ) -> Sequence[Token]:
        revoked = []
        for token in self.state.tokens.values():
            if token.revoked_at is not None:
                continue
            if (
                (device_id and token.device_id == device_id)
                or (session_id and token.session_id == session_id)
                or (member_id and token.subject_member_id == member_id)
            ):
                token.revoked_at, token.revoked_reason = at, reason
                revoked.append(token)
        return revoked

    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, member_id: uuid.UUID | None = None, kind: TokenKind | None = None
    ) -> Page[Token]:
        rows = [t for t in self.state.tokens.values() if member_id is None or t.subject_member_id == member_id]
        return page_of(rows[: page.limit + 1], page, lambda row: Cursor(None, row.id))

    async def record_use(
        self, org_id: uuid.UUID, token_id: uuid.UUID, at: dt.datetime, expires_at: dt.datetime
    ) -> None:
        self.state.uses.append(token_id)
        self.state.tokens[token_id].last_used_at = at
        self.state.tokens[token_id].expires_at = expires_at


class Notifier:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def token_revoked(self, org_id: uuid.UUID, token_ids: Sequence[uuid.UUID]) -> None:
        self.state.notified.extend(token_ids)


class ServiceAccounts:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, service_account_id: uuid.UUID) -> ServiceAccount | None:
        return self.state.service_accounts.get(service_account_id)

    async def add(self, account: ServiceAccount) -> None:
        self.state.service_accounts[account.id] = account

    async def save(self, account: ServiceAccount, based_on: int) -> None:
        self.state.service_accounts[account.id] = account

    async def list(self, org_id: uuid.UUID, page: PageRequest) -> Page[ServiceAccount]:
        return Page(list(self.state.service_accounts.values()), None)


class ConsoleSessions:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def resolve(self, session_hash: bytes) -> tuple[uuid.UUID, uuid.UUID] | None:
        session = next((s for s in self.state.console.values() if s.session_hash == session_hash), None)
        return (session.org_id, session.id) if session else None

    async def get(self, org_id: uuid.UUID, session_id: uuid.UUID) -> ConsoleSession | None:
        return self.state.console.get(session_id)

    async def add(self, session: ConsoleSession) -> None:
        self.state.console[session.id] = session

    async def save(self, session: ConsoleSession) -> None:
        self.state.console[session.id] = session

    async def end_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime) -> Sequence[uuid.UUID]:
        ended = [s.id for s in self.state.console.values() if s.member_id == member_id and s.ended_at is None]
        for session_id in ended:
            self.state.console[session_id].end(at)
        return ended


class Authorizations:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def add(self, authorization: DeviceAuthorization) -> None:
        self.state.authorizations[authorization.id] = authorization

    async def by_device_code(self, device_code_hash: bytes) -> DeviceAuthorization | None:
        return next((a for a in self.state.authorizations.values() if a.device_code_hash == device_code_hash), None)

    async def pending_by_user_code(self, user_code: str) -> DeviceAuthorization | None:
        return next(
            (
                a
                for a in self.state.authorizations.values()
                if a.user_code == user_code and a.status is DeviceLoginStatus.PENDING
            ),
            None,
        )

    async def save(self, authorization: DeviceAuthorization) -> None:
        self.state.authorizations[authorization.id] = authorization

    async def count_pending(self, at: dt.datetime) -> int:
        return sum(1 for a in self.state.authorizations.values() if a.is_open(at))


class OpenLimiter:
    """Allows ``limit`` calls per key, then answers the window as the wait."""

    def __init__(self) -> None:
        self.calls: dict[str, int] = {}

    async def allow(self, key: str, *, limit: int, per: dt.timedelta) -> int | None:
        self.calls[key] = self.calls.get(key, 0) + 1
        return None if self.calls[key] <= limit else int(per.total_seconds())


def active_member(org_id: uuid.UUID, member_id: uuid.UUID, now: dt.datetime, role: str = "member") -> Member:
    from baton_server.identity.domain.organization import MemberKind
    from baton_server.shared.kernel.principal import OrgRole

    return Member(org_id, member_id, MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole(role), "Ana", now)


class Delegations:
    """No delegations exist in these tests."""

    async def get(self, org_id: uuid.UUID, delegation_id: uuid.UUID) -> Delegation | None:
        return None

    async def add(self, delegation: Delegation) -> None:
        raise AssertionError("not used")

    async def revoke(self, org_id: uuid.UUID, delegation_id: uuid.UUID, at: dt.datetime) -> bool:
        return False

    async def revoke_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime) -> Sequence[uuid.UUID]:
        return []

    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, member_id: uuid.UUID | None = None
    ) -> Page[Delegation]:
        return Page([], None)
