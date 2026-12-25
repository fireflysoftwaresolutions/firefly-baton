"""In-memory identity ports for unit tests."""

from __future__ import annotations

import dataclasses
import datetime as dt
import secrets
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Protocol

from baton_server.identity.application.ports import (
    AgentsWithMembersAndDevices,
    Delegation,
    IdentityMembership,
    LinkedVia,
    MemberIdentity,
    MergeCounts,
    ResolvedToken,
    ServiceAccount,
    TeamProject,
    UnlinkReason,
)
from baton_server.identity.domain.availability import AwayPeriod
from baton_server.identity.domain.console import ConsoleSession, PendingSignIn
from baton_server.identity.domain.device_login import DeviceAuthorization, DeviceLoginStatus
from baton_server.identity.domain.devices import Agent, Device, DeviceKind
from baton_server.identity.domain.joining import email_key
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, Organization
from baton_server.identity.domain.providers import identity_key
from baton_server.identity.domain.teams import Invitation, Team, TeamMembership
from baton_server.identity.domain.tokens import RevocationReason, Token, TokenKind
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.assignment import DIRECT_HOST
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of


class _Clock(Protocol):
    async def now(self) -> dt.datetime: ...


class MemoryIdentity:
    def __init__(self) -> None:
        self.organizations: dict[uuid.UUID, Organization] = {}
        self.members: dict[uuid.UUID, Member] = {}
        self.devices: dict[uuid.UUID, Device] = {}
        self.tokens: dict[uuid.UUID, Token] = {}
        self.ended_sessions: set[uuid.UUID] = set()
        self.identities: dict[uuid.UUID, MemberIdentity] = {}
        self.break_glass: set[uuid.UUID] = set()
        self.provider_tests_by: dict[uuid.UUID, int] = {}
        self.service_accounts: dict[uuid.UUID, ServiceAccount] = {}
        self.console: dict[uuid.UUID, ConsoleSession] = {}
        self.authorizations: dict[uuid.UUID, DeviceAuthorization] = {}
        self.delegations: dict[uuid.UUID, Delegation] = {}
        self.teams: dict[uuid.UUID, Team] = {}
        self.memberships: dict[tuple[uuid.UUID, uuid.UUID], TeamMembership] = {}
        self.invitations: dict[uuid.UUID, Invitation] = {}
        self.agents: dict[uuid.UUID, Agent] = {}
        self.watermarks: dict[tuple[uuid.UUID, str], dt.datetime] = {}
        self.runner_subjects: dict[tuple[uuid.UUID, str], uuid.UUID] = {}
        """(environment, subject) to the member a cloud runner's workload token names."""
        self.link_reasons: dict[uuid.UUID, set[uuid.UUID]] = {}
        """The reason texts of the links that move each member."""
        self.capabilities: dict[uuid.UUID, tuple[str, ...]] = {}
        self.away: dict[uuid.UUID, AwayPeriod] = {}
        self.erased_histories: list[uuid.UUID] = []
        self.pseudonym_counter = 0
        self.moments: list[AsOf] = []
        """The memory identity keeps no versions: a read asked for a past moment answers the present and records the
        moment here, so a test checks that the read passed its moment on (the SQL is tested against PostgreSQL)."""
        self.resolve_calls = 0
        self.notified: list[uuid.UUID] = []
        self.uses: list[uuid.UUID] = []


def _seen(state: MemoryIdentity, moment: AsOf | None) -> None:
    if moment is not None:
        state.moments.append(moment)


class Organizations:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, *, moment: AsOf | None = None) -> Organization | None:
        _seen(self.state, moment)
        return self.state.organizations.get(org_id)

    async def get_by_slug(self, slug: str) -> Organization | None:
        return next((org for org in self.state.organizations.values() if org.slug == slug), None)

    async def count(self) -> int:
        return len(self.state.organizations)

    async def list_ids(self) -> Sequence[uuid.UUID]:
        return sorted(self.state.organizations)

    async def add(self, organization: Organization) -> None:
        self.state.organizations[organization.id] = organization

    async def save(self, organization: Organization, based_on: int) -> None:
        self.state.organizations[organization.id] = organization

    async def next_pseudonym(self, org_id: uuid.UUID) -> int:
        self.state.pseudonym_counter += 1
        return self.state.pseudonym_counter


class Members:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, member_id: uuid.UUID, *, moment: AsOf | None = None) -> Member | None:
        _seen(self.state, moment)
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

    async def find_by_email_sha256(self, org_id: uuid.UUID, digest: bytes) -> Member | None:
        import hashlib

        return next(
            (
                m
                for m in self.state.members.values()
                if m.org_id == org_id
                and m.active
                and m.email is not None
                and hashlib.sha256(m.email.strip().lower().encode()).digest() == digest
            ),
            None,
        )

    async def find_by_email(self, org_id: uuid.UUID, email: str) -> Member | None:
        return next((m for m in self.state.members.values() if m.org_id == org_id and m.email == email), None)

    async def holding_email(self, org_id: uuid.UUID, email: str) -> list[Member]:
        held = (MemberStatus.ACTIVE, MemberStatus.DEACTIVATED)
        return sorted(
            (
                m
                for m in self.state.members.values()
                if m.org_id == org_id and m.status in held and email_key(m.email) == email_key(email)
            ),
            key=lambda m: m.id,
        )

    async def add(self, member: Member) -> None:
        self.state.members[member.id] = member

    async def save(self, member: Member, based_on: int) -> None:
        self.state.members[member.id] = member

    async def count_active_people(self, org_id: uuid.UUID) -> int:
        return sum(
            1 for m in self.state.members.values() if m.org_id == org_id and m.active and m.kind.value == "person"
        )

    async def count_active_admins(self, org_id: uuid.UUID) -> int:
        return sum(
            1 for m in self.state.members.values() if m.org_id == org_id and m.org_role.value == "admin" and m.active
        )

    async def active_admin_ids(self, org_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return sorted(
            m.id for m in self.state.members.values() if m.org_id == org_id and m.org_role.value == "admin" and m.active
        )

    async def get_many(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, Member]:
        _seen(self.state, moment)
        return {m.id: m for m in self.state.members.values() if m.org_id == org_id and m.id in member_ids}

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        status: str | None = None,
        team_id: uuid.UUID | None = None,
        name_prefix: str | None = None,
        moment: AsOf | None = None,
    ) -> Page[Member]:
        _seen(self.state, moment)
        rows = [
            m
            for m in self.state.members.values()
            if m.org_id == org_id
            and (status is None or m.status.value == status)
            and (name_prefix is None or m.display_name.casefold().startswith(name_prefix.casefold()))
        ]
        return page_of(rows[: page.limit + 1], page, lambda row: Cursor((None,), row.id))

    async def display_names(self, org_id: uuid.UUID, member_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        return {m.id: m.display_name for m in self.state.members.values() if m.id in member_ids}

    async def lock(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Member | None:
        return await self.get(org_id, member_id)

    async def lock_merged_into(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[Member]:
        merged = [m for m in self.state.members.values() if m.org_id == org_id and m.merged_into_member_id == member_id]
        return sorted(merged, key=lambda m: (m.created_at, m.id))

    async def capabilities(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, tuple[str, ...]]:
        _seen(self.state, moment)
        return {m: tuple(sorted(c)) for m, c in self.state.capabilities.items() if m in member_ids and c}

    async def set_capabilities(self, org_id: uuid.UUID, member_id: uuid.UUID, capabilities: Collection[str]) -> None:
        self.state.capabilities[member_id] = tuple(sorted(capabilities))

    async def erase_history(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """As ``baton_erase_member_history``: the member is erased and has no current away period first."""
        member = self.state.members[member_id]
        if member.status is not MemberStatus.ERASED:
            raise RuntimeError("member is not erased: pseudonymize the state rows first")
        if any(period.member_id == member_id for period in self.state.away.values()):
            raise RuntimeError("member still has away periods: delete them first")
        if any(one.member_id == member_id and one.subject is not None for one in self.state.identities.values()):
            raise RuntimeError("member still has identities that name them: erase them first")
        self.state.erased_histories.append(member_id)
        return 1


class ErasableIdentities:
    """``member_identities`` as the erasure reaches them."""

    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def erase_for_member(
        self, org_id: uuid.UUID, member_id: uuid.UUID
    ) -> Sequence[tuple[uuid.UUID, uuid.UUID | None]]:
        erased: list[tuple[uuid.UUID, uuid.UUID | None]] = []
        for key, one in sorted(self.state.identities.items(), key=lambda item: item[0]):
            if one.member_id != member_id:
                continue
            self.state.identities[key] = dataclasses.replace(
                one,
                issuer=None,
                subject=None,
                pairwise_sub=None,
                subject_hash=secrets.token_bytes(32),
                unlinked_reason=UnlinkReason.ERASED,
            )
            erased.append((key, one.provider_id))
        return erased


class ErasablePolicies:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def forget_break_glass_admin(self, org_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        named = member_id in self.state.break_glass
        self.state.break_glass.discard(member_id)
        return named


class ErasableProviderTests:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def delete_started_by(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        return self.state.provider_tests_by.pop(member_id, 0)


class ErasableLinks:
    """``identity_links`` as the erasure reaches them: the reasons of the links that move a member."""

    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def erase_reasons_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        return len(self.state.link_reasons.pop(member_id, set()))


class RunnerSubjects:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def delete_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        theirs = [key for key, owner in self.state.runner_subjects.items() if owner == member_id]
        for key in theirs:
            del self.state.runner_subjects[key]
        return len(theirs)


class Devices:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state
        self.locked: list[tuple[uuid.UUID, bool]] = []
        """Each device row lock, in order: the device and whether it was shared."""

    async def get(self, org_id: uuid.UUID, device_id: uuid.UUID, *, moment: Any = None) -> Device | None:
        return self.state.devices.get(device_id)

    async def lock(self, org_id: uuid.UUID, device_id: uuid.UUID, *, shared: bool = False) -> Device | None:
        self.locked.append((device_id, shared))
        return self.state.devices.get(device_id)

    async def get_many(self, org_id: uuid.UUID, device_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Device]:
        return {d.id: d for d in self.state.devices.values() if d.id in device_ids}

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

    async def find_cloud(self, org_id: uuid.UUID, member_id: uuid.UUID, runner_platform: str) -> Device | None:
        clouds = [
            d
            for d in self.state.devices.values()
            if d.member_id == member_id
            and d.kind is DeviceKind.CLOUD
            and d.runner_platform == runner_platform
            and d.active
        ]
        return min(clouds, key=lambda d: (d.created_at, d.id), default=None)

    async def count_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        return sum(1 for d in self.state.devices.values() if d.member_id == member_id)

    async def add(self, device: Device) -> None:
        self.state.devices[device.id] = device

    async def save(self, device: Device, based_on: int) -> None:
        self.state.devices[device.id] = device

    async def pseudonymize_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        mine = sorted(
            (d for d in self.state.devices.values() if d.member_id == member_id), key=lambda d: (d.created_at, d.id)
        )
        for number, device in enumerate(mine, start=1):
            device.name = f"former device {number}"
        return len(mine)

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        member_id: uuid.UUID | None = None,
        status: str | None = None,
        moment: Any = None,
    ) -> Page[Device]:
        rows = [
            d
            for d in self.state.devices.values()
            if (member_id is None or d.member_id == member_id) and (status is None or d.status.value == status)
        ]
        return page_of(rows[: page.limit + 1], page, lambda row: Cursor((None,), row.id))

    async def touch(self, org_id: uuid.UUID, device_id: uuid.UUID, at: dt.datetime) -> None:
        self.state.devices[device_id].last_seen_at = at


def _revoked(token: Token, at: dt.datetime, reason: RevocationReason) -> bool:
    """Revoke a live token, or end the grace of a rotated one still in it, as ``SqlTokens._revoke`` does; False for a
    token already revoked otherwise."""
    in_grace = (
        token.revoked_reason is RevocationReason.ROTATED and token.grace_until is not None and token.grace_until > at
    )
    if token.revoked_at is not None and not in_grace:
        return False
    token.revoked_at = token.revoked_at or at
    token.revoked_reason, token.grace_until = reason, None
    return True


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

    async def lock_work_session(self, org_id: uuid.UUID, session_id: uuid.UUID, *, shared: bool) -> bool:
        return session_id not in self.state.ended_sessions

    async def revoke_family(
        self, org_id: uuid.UUID, family_id: uuid.UUID, at: dt.datetime, reason: RevocationReason
    ) -> Sequence[Token]:
        """The family's live tokens and its rotated tokens still in their grace, as ``SqlTokens.revoke_family``
        revokes them: a rotated token past its grace keeps its rotation, so presented again it is a reuse again."""
        return [
            token for token in self.state.tokens.values() if token.family == family_id and _revoked(token, at, reason)
        ]

    async def revoke_where(
        self,
        org_id: uuid.UUID,
        at: dt.datetime,
        reason: RevocationReason,
        *,
        device_id: uuid.UUID | None = None,
        session_id: uuid.UUID | None = None,
        member_id: uuid.UUID | None = None,
        service_account_id: uuid.UUID | None = None,
        delegation_id: uuid.UUID | None = None,
    ) -> Sequence[Token]:
        revoked = []
        for token in self.state.tokens.values():
            if (
                (device_id and token.device_id == device_id)
                or (session_id and token.session_id == session_id)
                or (member_id and token.subject_member_id == member_id)
                or (
                    service_account_id
                    and service_account_id in (token.subject_service_account_id, token.actor_service_account_id)
                )
                or (delegation_id and token.delegation_id == delegation_id)
            ) and _revoked(token, at, reason):
                revoked.append(token)
        return revoked

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        member_id: uuid.UUID | None = None,
        kind: TokenKind | None = None,
        device_id: uuid.UUID | None = None,
        moment: Any = None,
    ) -> Page[Token]:
        rows = [
            t
            for t in self.state.tokens.values()
            if (member_id is None or t.subject_member_id == member_id)
            and (kind is None or t.kind is kind)
            and (device_id is None or t.device_id == device_id)
        ]
        return page_of(rows[: page.limit + 1], page, lambda row: Cursor((None,), row.id))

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

    async def get_many(
        self, org_id: uuid.UUID, service_account_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, ServiceAccount]:
        return {a.id: a for a in self.state.service_accounts.values() if a.id in service_account_ids}

    async def add(self, account: ServiceAccount) -> None:
        self.state.service_accounts[account.id] = account

    async def save(self, account: ServiceAccount, based_on: int) -> None:
        self.state.service_accounts[account.id] = account

    async def list(self, org_id: uuid.UUID, page: PageRequest, *, moment: Any = None) -> Page[ServiceAccount]:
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


class PendingSignIns:
    """``console_pending_sign_ins`` in memory: rows live while ``expires_at`` is after the clock's time, and ``take``
    removes a row once."""

    def __init__(self, state: MemoryIdentity, clock: _Clock) -> None:
        self.state = state
        self.clock = clock
        self.rows: dict[bytes, PendingSignIn] = {}

    async def put(self, pending: PendingSignIn) -> None:
        self.rows[pending.id_hash] = pending

    async def find(self, id_hash: bytes) -> PendingSignIn | None:
        pending = self.rows.get(id_hash)
        return pending if pending is not None and pending.expires_at > await self.clock.now() else None

    async def take(self, id_hash: bytes) -> PendingSignIn | None:
        pending = await self.find(id_hash)
        if pending is not None:
            del self.rows[id_hash]
        return pending


def deployment_identity(member: Member) -> MemberIdentity:
    """The deployment provider identity the backfill of ``member_identities`` links from a member's ``oidc_*``."""
    issuer, subject = member.oidc_issuer or "", member.oidc_subject or ""
    return MemberIdentity(
        org_id=member.org_id,
        id=uuid.uuid4(),
        member_id=member.id,
        provider_id=None,
        issuer=issuer,
        subject=subject,
        subject_hash=identity_key(issuer, subject),
        linked_via=LinkedVia.BACKFILL,
    )


def identity_memberships(
    state: MemoryIdentity, identities: Collection[MemberIdentity], issuer: str, subject: str
) -> list[IdentityMembership]:
    """``baton_memberships_for_identity`` in memory: the linked deployment provider identities of active people, by
    organization name, slug, then id (the SQL is tested against PostgreSQL). No organization provider is on here."""
    found = [
        IdentityMembership(one.org_id, member.id, organization.slug, organization.name, None)
        for one in identities
        if (one.provider_id, one.issuer, one.subject) == (None, issuer, subject)
        and one.linked
        and (member := state.members.get(one.member_id)) is not None
        and member.kind is MemberKind.PERSON
        and member.status is MemberStatus.ACTIVE
        and (organization := state.organizations.get(one.org_id)) is not None
    ]
    return sorted(found, key=lambda one: (one.name, one.slug, str(one.org_id)))


class SignInIdentities:
    """``member_identities`` in ``state.identities``, as a console sign-in reads and links them."""

    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def find(
        self, org_id: uuid.UUID, provider_id: uuid.UUID | None, issuer: str, subject: str
    ) -> MemberIdentity | None:
        return next(
            (
                one
                for one in self.state.identities.values()
                if (one.org_id, one.provider_id, one.issuer, one.subject) == (org_id, provider_id, issuer, subject)
                and one.linked
            ),
            None,
        )

    async def add(self, identity: MemberIdentity) -> bool:
        self.state.identities[identity.id] = identity
        return True

    async def record_sign_in(self, org_id: uuid.UUID, identity_id: uuid.UUID) -> None:
        return None

    async def memberships_for_identity(self, issuer: str, subject: str) -> Sequence[IdentityMembership]:
        return identity_memberships(self.state, list(self.state.identities.values()), issuer, subject)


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

    async def latest_by_user_code(self, user_code: str) -> DeviceAuthorization | None:
        found = [a for a in self.state.authorizations.values() if a.user_code == user_code]
        return max(found, key=lambda a: (a.created_at, a.id)) if found else None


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
    def __init__(self, state: MemoryIdentity | None = None) -> None:
        self.state = state or MemoryIdentity()

    async def get(self, org_id: uuid.UUID, delegation_id: uuid.UUID) -> Delegation | None:
        return self.state.delegations.get(delegation_id)

    async def lock_shared(self, org_id: uuid.UUID, delegation_id: uuid.UUID) -> Delegation | None:
        return self.state.delegations.get(delegation_id)

    async def add(self, delegation: Delegation) -> None:
        self.state.delegations[delegation.id] = delegation

    async def revoke(self, org_id: uuid.UUID, delegation_id: uuid.UUID, at: dt.datetime) -> bool:
        delegation = self.state.delegations.get(delegation_id)
        if delegation is None:
            return False
        delegation.revoked_at = delegation.revoked_at or at
        return True

    async def revoke_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime) -> Sequence[uuid.UUID]:
        ended = [d.id for d in self.state.delegations.values() if d.member_id == member_id and d.revoked_at is None]
        for delegation_id in ended:
            self.state.delegations[delegation_id].revoked_at = at
        return ended

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        member_id: uuid.UUID | None = None,
        service_account_id: uuid.UUID | None = None,
        moment: Any = None,
    ) -> Page[Delegation]:
        rows = [
            d
            for d in self.state.delegations.values()
            if (member_id is None or d.member_id == member_id)
            and (service_account_id is None or d.service_account_id == service_account_id)
        ]
        return Page(rows, None)


class Teams:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, team_id: uuid.UUID, *, moment: AsOf | None = None) -> Team | None:
        _seen(self.state, moment)
        return self.state.teams.get(team_id)

    async def add(self, team: Team) -> None:
        self.state.teams[team.id] = team

    async def save(self, team: Team, based_on: int) -> None:
        self.state.teams[team.id] = team

    async def list(self, org_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None) -> Page[Team]:
        _seen(self.state, moment)
        return Page(sorted(self.state.teams.values(), key=lambda team: (team.name, str(team.id))), None)

    async def put_member(self, org_id: uuid.UUID, membership: TeamMembership) -> None:
        self.state.memberships[(membership.team_id, membership.member_id)] = membership

    async def remove_member(self, org_id: uuid.UUID, team_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        return self.state.memberships.pop((team_id, member_id), None) is not None

    async def memberships_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[TeamMembership]:
        return [m for m in self.state.memberships.values() if m.member_id == member_id]

    async def members(
        self, org_id: uuid.UUID, team_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[TeamMembership]:
        _seen(self.state, moment)
        return [m for m in self.state.memberships.values() if m.team_id == team_id]

    async def members_of_teams(
        self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, list[TeamMembership]]:
        _seen(self.state, moment)
        found: dict[uuid.UUID, list[TeamMembership]] = {}
        for membership in sorted(self.state.memberships.values(), key=lambda m: m.member_id):
            if membership.team_id in team_ids:
                found.setdefault(membership.team_id, []).append(membership)
        return found

    async def membership(self, org_id: uuid.UUID, team_id: uuid.UUID, member_id: uuid.UUID) -> TeamMembership | None:
        return self.state.memberships.get((team_id, member_id))

    async def lock(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Team | None:
        return self.state.teams.get(team_id)


class Invitations:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, invitation_id: uuid.UUID) -> Invitation | None:
        return self.state.invitations.get(invitation_id)

    async def find_open_for(
        self, org_id: uuid.UUID, *, email: str | None, issuer: str, subject: str
    ) -> Invitation | None:
        return next(
            (i for i in self.state.invitations.values() if i.accepted_at is None and email and i.email == email), None
        )

    async def unaccepted_for(self, org_id: uuid.UUID, email: str) -> Invitation | None:
        found = sorted(
            (
                i
                for i in self.state.invitations.values()
                if i.accepted_at is None and i.email is not None and email_key(i.email) == email_key(email)
            ),
            key=lambda i: i.expires_at,
            reverse=True,  # the latest end first: an open one, when there is one
        )
        return found[0] if found else None

    async def add(self, invitation: Invitation) -> None:
        self.state.invitations[invitation.id] = invitation

    async def accept(self, org_id: uuid.UUID, invitation_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime) -> bool:
        invitation = self.state.invitations[invitation_id]
        if invitation.accepted_at is not None:
            return False
        invitation.accepted_at, invitation.member_id = at, member_id
        return True

    async def list_open(self, org_id: uuid.UUID, page: PageRequest) -> Page[Invitation]:
        return Page([i for i in self.state.invitations.values() if i.accepted_at is None], None)

    async def delete(self, org_id: uuid.UUID, invitation_id: uuid.UUID) -> bool:
        return self.state.invitations.pop(invitation_id, None) is not None

    async def delete_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID, email: str | None) -> int:
        gone = [
            i.id
            for i in self.state.invitations.values()
            if i.member_id == member_id or (email is not None and (i.email or "").lower() == email.lower())
        ]
        for invitation_id in gone:
            del self.state.invitations[invitation_id]
        return len(gone)


class AwayPeriods:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    def _of(self, member_id: uuid.UUID, ends_on_or_after: dt.date) -> list[AwayPeriod]:
        return sorted(
            (p for p in self.state.away.values() if p.member_id == member_id and p.ends_on >= ends_on_or_after),
            key=lambda p: (p.starts_on, p.id),
        )

    async def add(self, period: AwayPeriod) -> None:
        self.state.away[period.id] = period

    async def get(self, org_id: uuid.UUID, period_id: uuid.UUID) -> AwayPeriod | None:
        return self.state.away.get(period_id)

    async def delete(self, org_id: uuid.UUID, period_id: uuid.UUID) -> bool:
        return self.state.away.pop(period_id, None) is not None

    async def list(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        page: PageRequest,
        *,
        ends_on_or_after: dt.date,
        moment: AsOf | None = None,
    ) -> Page[AwayPeriod]:
        _seen(self.state, moment)
        return Page(self._of(member_id, ends_on_or_after), None)

    async def upcoming(
        self,
        org_id: uuid.UUID,
        member_ids: Collection[uuid.UUID],
        *,
        ends_on_or_after: dt.date,
        moment: AsOf | None = None,
    ) -> dict[uuid.UUID, list[AwayPeriod]]:
        _seen(self.state, moment)
        found = {member_id: self._of(member_id, ends_on_or_after) for member_id in member_ids}
        return {member_id: periods for member_id, periods in found.items() if periods}

    async def count_upcoming(self, org_id: uuid.UUID, member_id: uuid.UUID, *, ends_on_or_after: dt.date) -> int:
        return len(self._of(member_id, ends_on_or_after))

    async def delete_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        gone = [p.id for p in self.state.away.values() if p.member_id == member_id]
        for period_id in gone:
            del self.state.away[period_id]
        return len(gone)


class Projects:
    """The portfolio as identity sees it: projects per team, and the projects each person holds a role on."""

    def __init__(self) -> None:
        self.owned: dict[uuid.UUID, list[TeamProject]] = {}
        self.held: dict[uuid.UUID, frozenset[uuid.UUID]] = {}

    async def team_projects(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[TeamProject]:
        return list(self.owned.get(team_id, []))

    async def projects_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, frozenset[uuid.UUID]]:
        return {member_id: self.held.get(member_id, frozenset()) for member_id in member_ids}


class Notices:
    def __init__(self) -> None:
        self.told: list[tuple[uuid.UUID, str]] = []

    async def tell(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, summary: str, ref_type: str, ref_id: str
    ) -> None:
        self.told += [(member_id, summary) for member_id in member_ids]


class Agents:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, agent_id: uuid.UUID) -> Agent | None:
        return self.state.agents.get(agent_id)

    async def get_many(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Agent]:
        return {a.id: a for a in self.state.agents.values() if a.id in agent_ids}

    async def get_many_with_members_and_devices(
        self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]
    ) -> AgentsWithMembersAndDevices:
        agents = await self.get_many(org_id, agent_ids)
        members = {a.member_id: self.state.members.get(a.member_id) for a in agents.values() if a.member_id}
        devices = {a.device_id: self.state.devices.get(a.device_id) for a in agents.values() if a.device_id}
        return AgentsWithMembersAndDevices(
            agents,
            {key: member for key, member in members.items() if member is not None},
            {key: device for key, device in devices.items() if device is not None},
        )

    async def ids_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[uuid.UUID]]:
        found: dict[uuid.UUID, list[uuid.UUID]] = {}
        for agent in sorted(self.state.agents.values(), key=lambda a: a.id):
            if agent.member_id is not None and agent.member_id in member_ids and agent.host_kind != DIRECT_HOST:
                found.setdefault(agent.member_id, []).append(agent.id)
        return found

    async def find(
        self,
        org_id: uuid.UUID,
        *,
        member_id: uuid.UUID | None,
        service_account_id: uuid.UUID | None,
        host_kind: str,
        device_id: uuid.UUID | None,
    ) -> Agent | None:
        return next(
            (
                a
                for a in self.state.agents.values()
                if (a.member_id, a.service_account_id, a.host_kind, a.device_id)
                == (member_id, service_account_id, host_kind, device_id)
            ),
            None,
        )

    async def add(self, agent: Agent) -> Agent:
        key = (agent.member_id, agent.service_account_id, agent.host_kind, agent.device_id)
        for stored in self.state.agents.values():
            if agent.device_id is not None and (
                (stored.member_id, stored.service_account_id, stored.host_kind, stored.device_id) == key
            ):
                return stored
        self.state.agents[agent.id] = agent
        return agent

    async def save(self, agent: Agent, based_on: int) -> None:
        self.state.agents[agent.id] = agent

    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, member_id: uuid.UUID | None = None, moment: Any = None
    ) -> Page[Agent]:
        """Never a person's direct record, as the port says."""
        listed = [a for a in self.state.agents.values() if a.host_kind != DIRECT_HOST]
        return Page([a for a in listed if member_id is None or a.member_id == member_id], None)


class Watermarks:
    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def put(self, org_id: uuid.UUID, member_id: uuid.UUID, mcp_client_id: str, not_before: dt.datetime) -> None:
        key = (member_id, mcp_client_id)
        known = self.state.watermarks.get(key)
        self.state.watermarks[key] = max(known, not_before) if known is not None else not_before

    async def not_before(self, org_id: uuid.UUID, member_id: uuid.UUID, mcp_client_id: str) -> dt.datetime | None:
        return self.state.watermarks.get((member_id, mcp_client_id))

    async def delete_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        theirs = [key for key in self.state.watermarks if key[0] == member_id]
        for key in theirs:
            del self.state.watermarks[key]
        return len(theirs)


class References:
    """Placeholder references: counts set by the test, moves recorded."""

    def __init__(self, counts: MergeCounts | None = None) -> None:
        self.counts = counts or MergeCounts(imported_records=3, items=2)
        self.moves: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def count(self, org_id: uuid.UUID, placeholder_id: uuid.UUID) -> MergeCounts:
        return self.counts

    async def move(self, org_id: uuid.UUID, placeholder_id: uuid.UUID, into_id: uuid.UUID) -> MergeCounts:
        self.moves.append((placeholder_id, into_id))
        return self.counts
