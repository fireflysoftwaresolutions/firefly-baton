"""Service accounts and delegations (D11, C-BE-07, C-BE-08).

Service accounts and their tokens are an admin's, with a fresh sign-in or an admin token. A member delegates to a
service account only while the API tokens surface is on, only scopes they hold themselves and never ``admin``;
the member or an admin (with step-up) revokes it, and its delegated tokens end with it.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Final

from pyfly.container import service

from baton_server.identity.application.authentication import require_step_up
from baton_server.identity.application.people import record, require_admin
from baton_server.identity.application.ports import (
    DelegationRepository,
    MemberRepository,
    OrganizationRepository,
    ServiceAccountRepository,
    TokenRevocationNotifier,
    TokenStore,
)
from baton_server.identity.domain.accounts import Delegation, ServiceAccount
from baton_server.identity.domain.organization import Member, require_reason
from baton_server.identity.domain.tokens import RevocationReason, Token
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.assignment import Channel, channel_of
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, PersonRequired
from baton_server.shared.kernel.events import EntryDraft, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Scope, Surface
from baton_server.shared.kernel.versions import require_version


def revoked_events(tokens: Sequence[Token], reason: RevocationReason) -> list[EntryDraft]:
    return [EntryDraft("token.revoked", "token", token.id, {"reason": reason.value}) for token in tokens]


MY_AGENTS: Final = "/my-agents"
"""The console page of the member's devices, tokens and delegations."""


def refuse_agents(principal: Principal, what: str, command: str | None) -> None:
    """A member's reach as themself (a delegation, another of their tokens or devices) changes only by the person:
    the console session, the device token with a person confirmation (ADR 0047) or the admin token. A token an agent
    holds (a session, connector, delegated or service token) answers 403 ``person-required`` (C-BE-07), naming the
    CLI command when one exists."""
    if channel_of(principal) is Channel.AGENT:
        where = f"in the console or with {command} outside an agent session" if command else "in the console"
        raise PersonRequired(f"{what}, {where}.", console_path=MY_AGENTS, command=command)


@service
class ServiceAccountService:
    def __init__(
        self,
        accounts: ServiceAccountRepository,
        tokens: TokenStore,
        notifier: TokenRevocationNotifier,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._accounts = accounts
        self._tokens = tokens
        self._notifier = notifier
        self._journal = journal
        self._clock = clock

    async def list(
        self, principal: Principal, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[ServiceAccount]:
        """The service accounts, for an admin; as of ``moment``, those then."""
        require_admin(principal)
        return await self._accounts.list(principal.org_id, page, moment=moment)

    async def create(self, principal: Principal, *, name: str) -> ServiceAccount:
        require_admin(principal)
        now = await self._clock.now()
        require_step_up(principal, now)
        if principal.member_id is None:
            raise Forbidden("A member creates service accounts.")
        account, event = ServiceAccount.create(
            org_id=principal.org_id, account_id=uuid7(), name=name, created_by=principal.member_id, now=now
        )
        await self._accounts.add(account)
        await record(self._journal, principal, [event])
        return account

    async def update(
        self, principal: Principal, account_id: uuid.UUID, *, based_on: int | None, active: bool, reason: str
    ) -> ServiceAccount:
        """Disabling revokes every token the account holds or acts with, in the same unit."""
        require_admin(principal)
        now = await self._clock.now()
        require_step_up(principal, now)
        text = require_reason(reason)
        account = await self._accounts.get(principal.org_id, account_id)
        if account is None:
            raise NotFound("service account")
        previous = account.version
        require_version(previous, based_on)
        events = account.set_active(active, TextField("reason", text, principal.member_id))
        if account.version == previous:
            return account
        await self._accounts.save(account, previous)
        if not active:
            revoked = await self._tokens.revoke_where(
                principal.org_id, now, RevocationReason.ADMIN, service_account_id=account.id
            )
            if revoked:
                await self._notifier.token_revoked(principal.org_id, [token.id for token in revoked])
            events += revoked_events(revoked, RevocationReason.ADMIN)
        await record(self._journal, principal, events)
        return account


@dataclass(frozen=True, slots=True)
class DelegationView:
    delegation: Delegation
    member: Member | None


@service
class DelegationService:
    def __init__(
        self,
        delegations: DelegationRepository,
        accounts: ServiceAccountRepository,
        organizations: OrganizationRepository,
        members: MemberRepository,
        tokens: TokenStore,
        notifier: TokenRevocationNotifier,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._members = members
        self._delegations = delegations
        self._accounts = accounts
        self._organizations = organizations
        self._tokens = tokens
        self._notifier = notifier
        self._journal = journal
        self._clock = clock

    async def list(self, principal: Principal, page: PageRequest, *, moment: AsOf | None = None) -> Page[Delegation]:
        """A member's own delegations; an admin or auditor sees all; a service account its own. As of ``moment``,
        those then."""
        org_id = principal.org_id
        if principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR):
            return await self._delegations.list(org_id, page, moment=moment)
        if principal.member_id is not None:
            return await self._delegations.list(org_id, page, member_id=principal.member_id, moment=moment)
        if principal.service_account_id is not None:
            account = principal.service_account_id
            return await self._delegations.list(org_id, page, service_account_id=account, moment=moment)
        raise Forbidden("Only members list delegations.")

    async def create(
        self,
        principal: Principal,
        *,
        service_account_id: uuid.UUID,
        scopes: frozenset[Scope],
        project_ids: Collection[uuid.UUID],
        days: int,
    ) -> DelegationView:
        """The delegating member for themself, while the API tokens surface is on (D11)."""
        if principal.member_id is None or principal.service_account_id is not None:
            raise Forbidden("A member delegates for themself.")
        organization = await self._organizations.get(principal.org_id)
        if organization is None:
            raise NotFound("organization")
        organization.require_surface(Surface.API_TOKENS)
        account = await self._accounts.get(principal.org_id, service_account_id)
        if account is None:
            raise NotFound("service account")
        unseen = [project for project in project_ids if not principal.can_see_project(project)]
        if unseen:
            raise NotFound("project")
        refuse_agents(principal, "Only you let a service account act as you", "baton delegation grant")
        delegation, event = Delegation.grant(
            org_id=principal.org_id,
            delegation_id=uuid7(),
            member_id=principal.member_id,
            account=account,
            scopes=scopes,
            project_ids=project_ids,
            days=days,
            caller_scopes=principal.scopes,
            now=await self._clock.now(),
        )
        await self._delegations.add(delegation)
        await record(self._journal, principal, [event])
        return DelegationView(delegation, await self._members.get(principal.org_id, delegation.member_id))

    async def revoke(self, principal: Principal, delegation_id: uuid.UUID) -> DelegationView:
        """The delegating member, or an admin with step-up; its delegated tokens are revoked with it."""
        delegation = await self._delegations.get(principal.org_id, delegation_id)
        now = await self._clock.now()
        own = delegation is not None and delegation.member_id == principal.member_id
        if delegation is None or not (own or principal.org_role is OrgRole.ADMIN):
            raise NotFound("delegation")
        if own:
            refuse_agents(principal, "Only you revoke your delegation", "baton delegation revoke")
        else:
            require_step_up(principal, now)
        events = delegation.revoke(now)
        member = await self._members.get(principal.org_id, delegation.member_id)
        if not events:
            return DelegationView(delegation, member)
        await self._delegations.revoke(principal.org_id, delegation.id, now)
        reason = RevocationReason.LOGOUT if own else RevocationReason.ADMIN
        revoked = await self._tokens.revoke_where(principal.org_id, now, reason, delegation_id=delegation.id)
        if revoked:
            await self._notifier.token_revoked(principal.org_id, [token.id for token in revoked])
        await record(self._journal, principal, events + revoked_events(revoked, reason))
        return DelegationView(delegation, member)
