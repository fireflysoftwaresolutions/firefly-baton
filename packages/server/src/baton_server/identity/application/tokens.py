"""Token use cases: session, connector, service and delegated tokens; rotation with reuse detection; revocation;
listing (ADR 0009, ADR 0024, C-BE-07, C-BE-11, C-BE-33, D54).

A replay of a token-issuing call under the same idempotency key cannot return the first secret, which was never
stored: it revokes the token issued under the key and issues a new one in the same answer shape (D54).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from pyfly.container import service

from baton_protocol.problems import ProblemType
from baton_server.identity.application.authentication import require_step_up, revoke_family
from baton_server.identity.application.ports import (
    DelegationRepository,
    DeviceRepository,
    OrganizationRepository,
    ServiceAccountRepository,
    TokenRevocationNotifier,
    TokenStore,
)
from baton_server.identity.domain.devices import Device
from baton_server.identity.domain.events import SessionTokensRevoked
from baton_server.identity.domain.organization import require_reason
from baton_server.identity.domain.tokens import (
    AGENT_SCOPES,
    IssuedSecret,
    RevocationReason,
    Token,
    TokenKind,
    TokenReuseDetected,
    TokenState,
    generate_token,
    new_token,
)
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import (
    Conflict,
    DomainError,
    Forbidden,
    NotFound,
    Unauthorized,
    ValidationFailed,
)
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Scope, Surface


@dataclass(frozen=True, slots=True)
class TokenSecret:
    """A token and its plain secret, shown once."""

    token: Token
    secret: str = ""

    def __repr__(self) -> str:
        return f"TokenSecret(token={self.token.id})"


@service
class TokenService:
    def __init__(
        self,
        tokens: TokenStore,
        devices: DeviceRepository,
        organizations: OrganizationRepository,
        service_accounts: ServiceAccountRepository,
        delegations: DelegationRepository,
        notifier: TokenRevocationNotifier,
        journal: Journal,
        facts: FactPublisher,
        clock: DatabaseClock,
    ) -> None:
        self._tokens = tokens
        self._devices = devices
        self._organizations = organizations
        self._service_accounts = service_accounts
        self._delegations = delegations
        self._notifier = notifier
        self._journal = journal
        self._facts = facts
        self._clock = clock

    async def _record(self, principal: Principal, events: Sequence[EntryDraft]) -> None:
        await self._journal.record(
            principal.org_id, ChainRef.organization(principal.org_id), events, principal.attribution()
        )

    async def _store(
        self, principal: Principal, token: Token, secret: IssuedSecret, extra: Sequence[EntryDraft] = ()
    ) -> TokenSecret:
        await self._tokens.add(token)
        await self._record(principal, [*extra, token.issued_event()])
        return TokenSecret(token, secret.plaintext)

    async def issue_session_token(
        self,
        principal: Principal,
        *,
        session_id: uuid.UUID,
        device_id: uuid.UUID,
        agent_id: uuid.UUID | None,
    ) -> TokenSecret:
        """The 12-hour token of one session on one device; its scopes never exceed the caller's (R17.5)."""
        now = await self._clock.now()
        secret = generate_token(TokenKind.SESSION)
        scopes = principal.scopes & AGENT_SCOPES
        token = new_token(
            org_id=principal.org_id,
            token_id=uuid7(),
            secret=secret,
            scopes=scopes,
            now=now,
            subject_member_id=principal.member_id,
            subject_service_account_id=principal.service_account_id if principal.member_id is None else None,
            actor_agent_id=agent_id,
            actor_service_account_id=principal.service_account_id if principal.member_id is not None else None,
            device_id=device_id,
            session_id=session_id,
            project_ids=principal.project_ids,
        )
        return await self._store(principal, token, secret)

    async def reissue(self, principal: Principal, issued_token_id: uuid.UUID) -> TokenSecret:
        """D54: a replay revokes the token issued under the key and issues a successor in the same shape."""
        now = await self._clock.now()
        previous = await self._tokens.get(principal.org_id, issued_token_id)
        if previous is None:
            raise NotFound("token")
        if previous.kind is TokenKind.DEVICE and previous.rotated_from_token_id is not None:
            parent = await self._tokens.get(principal.org_id, previous.rotated_from_token_id)
            if parent is None or parent.usable_at(now) is not TokenState.IN_GRACE:
                raise self._family_revoked(previous, now)
        secret = generate_token(previous.kind)
        successor_id = uuid7()
        successor = Token(
            org_id=previous.org_id,
            id=successor_id,
            kind=previous.kind,
            token_hash=secret.token_hash,
            scopes=previous.scopes,
            created_at=now,
            expires_at=previous.expires_at,
            subject_member_id=previous.subject_member_id,
            subject_service_account_id=previous.subject_service_account_id,
            actor_agent_id=previous.actor_agent_id,
            actor_service_account_id=previous.actor_service_account_id,
            device_id=previous.device_id,
            session_id=previous.session_id,
            delegation_id=previous.delegation_id,
            project_ids=previous.project_ids,
            sliding_days=previous.sliding_days,
            family_id=previous.family,
            rotated_from_token_id=previous.id,
        )
        previous.revoke(now, RevocationReason.REISSUED)
        previous.grace_until = None
        await self._tokens.save(previous)
        await self._tokens.add(successor)
        await self._notifier.token_revoked(principal.org_id, [previous.id])
        await self._record(
            principal,
            [
                EntryDraft(
                    "token.rotated",
                    "token",
                    previous.id,
                    {"successor": str(successor_id), "reason": "idempotent_replay"},
                ),
                successor.issued_event(),
            ],
        )
        return TokenSecret(successor, secret.plaintext)

    async def rotate_current(self, principal: Principal) -> TokenSecret:
        """``rotateToken``: the caller's device token; the old one stays valid for 10 minutes. A second rotation
        from the same token revokes the family (C-BE-11)."""
        if principal.token_id is None or principal.token_kind != TokenKind.DEVICE.value:
            raise Forbidden("Only a device token rotates.")
        current = await self._tokens.get(principal.org_id, principal.token_id)
        if current is None:
            raise Unauthorized("Unknown token.")
        now = await self._clock.now()
        secret = generate_token(TokenKind.DEVICE)
        try:
            successor, events = current.rotate(now, uuid7(), secret.token_hash)
        except TokenReuseDetected:
            raise self._family_revoked(current, now) from None
        await self._tokens.save(current)
        await self._tokens.add(successor)
        await self._record(principal, events)
        return TokenSecret(successor, secret.plaintext)

    def _family_revoked(self, token: Token, now: dt.datetime) -> DomainError:
        """401 ``token-revoked`` for a copied token, with the family's revocation as the refusal's aftermath: the
        refusal rolls its own unit back, so the revocation, its entries and the device's compromise commit in a
        unit of their own after it (C-BE-11, AB-13)."""

        async def revoke() -> None:
            await revoke_family(
                token, now, tokens=self._tokens, notifier=self._notifier, journal=self._journal, facts=self._facts
            )

        return Unauthorized("The token was revoked.", slug=ProblemType.TOKEN_REVOKED).recording(revoke)

    async def revoke(
        self,
        principal: Principal,
        token_id: uuid.UUID,
        *,
        reason: str,
        compromised: bool,
        usable_from: dt.datetime | None,
    ) -> Token:
        """``revokeToken``: the token's member or an admin; ``compromised`` journals the usable period (EC-13)."""
        text = require_reason(reason)
        token = await self._tokens.get(principal.org_id, token_id)
        if token is None or not self._may_manage(principal, token):
            raise NotFound("token")
        now = await self._clock.now()
        if not self._own(principal, token):
            require_step_up(principal, now)
        if token.revoked_at is not None and token.revoked_reason is not RevocationReason.ROTATED:
            raise Conflict(ProblemType.TOKEN_REVOKED, "The token is already revoked.")
        revocation = (
            RevocationReason.COMPROMISED
            if compromised
            else (RevocationReason.LOGOUT if self._own(principal, token) else RevocationReason.ADMIN)
        )
        reason_text = (TextField("reason", text, principal.member_id),)
        events = [
            EntryDraft(event.type, event.subject_type, event.subject_id, event.payload, reason_text)
            for event in token.revoke(now, revocation)
        ]
        if compromised:
            start = usable_from or token.created_at
            events.append(
                EntryDraft(
                    "token.compromise_reported",
                    "token",
                    token.id,
                    {"usable_from": start, "usable_until": now, "entries_marked": 0},
                )
            )
        await self._tokens.save(token)
        await self._notifier.token_revoked(principal.org_id, [token.id])
        await self._record(principal, events)
        if token.session_id is not None:
            await self._facts.publish(
                SessionTokensRevoked(org_id=principal.org_id, session_ids=(token.session_id,), reason=revocation.value)
            )
        return token

    @staticmethod
    def _own(principal: Principal, token: Token) -> bool:
        return principal.member_id is not None and principal.member_id == token.subject_member_id

    @classmethod
    def _may_manage(cls, principal: Principal, token: Token) -> bool:
        return principal.org_role is OrgRole.ADMIN or cls._own(principal, token)

    async def list_tokens(
        self,
        principal: Principal,
        page: PageRequest,
        *,
        device_id: uuid.UUID | None = None,
        kind: TokenKind | None = None,
    ) -> Page[Token]:
        """Own tokens; admins see all. Never with secrets."""
        if principal.org_role is OrgRole.ADMIN:
            member = None
        elif principal.member_id is not None:
            member = principal.member_id
        else:
            raise Forbidden("Only members list tokens.")
        return await self._tokens.list(principal.org_id, page, member_id=member, kind=kind, device_id=device_id)

    async def revoke_for_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int:
        """When a session ends its token ends with it (published to execution through the api)."""
        now = await self._clock.now()
        revoked = await self._tokens.revoke_where(org_id, now, RevocationReason.SESSION_ENDED, session_id=session_id)
        if revoked:
            await self._notifier.token_revoked(org_id, [token.id for token in revoked])
        return len(revoked)

    async def create_connector_token(
        self, principal: Principal, *, name: str, scopes: frozenset[Scope], project_ids: frozenset[uuid.UUID] | None
    ) -> TokenSecret:
        """D45: console only, under the Claude connectors switch; one connector device, 30 days, no rotation."""
        if principal.surface is not Surface.CONSOLE or principal.member_id is None:
            raise Forbidden("Connector tokens are created in the console.")
        organization = await self._organizations.get(principal.org_id)
        if organization is None:
            raise NotFound("organization")
        organization.require_surface(Surface.CLAUDE_CONNECTORS)
        now = await self._clock.now()
        device, registered = Device.register_connector(
            org_id=principal.org_id,
            device_id=uuid7(),
            member_id=principal.member_id,
            host="claude-ai",
            now=now,
            name=name,
        )
        await self._devices.add(device)
        secret = generate_token(TokenKind.CONNECTOR)
        token = new_token(
            org_id=principal.org_id,
            token_id=uuid7(),
            secret=secret,
            scopes=scopes,
            now=now,
            subject_member_id=principal.member_id,
            device_id=device.id,
            project_ids=project_ids or None,
        )
        return await self._store(principal, token, secret, registered)

    async def create_service_token(
        self,
        principal: Principal,
        service_account_id: uuid.UUID,
        *,
        scopes: frozenset[Scope],
        project_ids: frozenset[uuid.UUID] | None,
        expires_in_days: int,
    ) -> TokenSecret:
        """Scopes fixed at issue, never admin; only while the API tokens surface is on (C-BE-07); an admin with a fresh
        sign-in or an admin token issues them (C-BE-08)."""
        require_step_up(principal, await self._clock.now())
        organization = await self._organizations.get(principal.org_id)
        if organization is None:
            raise NotFound("organization")
        organization.require_surface(Surface.API_TOKENS)
        account = await self._service_accounts.get(principal.org_id, service_account_id)
        if account is None:
            raise NotFound("service account")
        if not account.active:
            raise Conflict(ProblemType.FORBIDDEN, "The service account is disabled.")
        if not 1 <= expires_in_days <= 365:
            raise ValidationFailed("expires_in_days is 1 to 365.", errors=[("/expires_in_days", "out of range")])
        now = await self._clock.now()
        secret = generate_token(TokenKind.SERVICE)
        token = new_token(
            org_id=principal.org_id,
            token_id=uuid7(),
            secret=secret,
            scopes=scopes,
            now=now,
            lifetime=dt.timedelta(days=expires_in_days),
            subject_service_account_id=account.id,
            project_ids=project_ids or None,
        )
        return await self._store(principal, token, secret)

    async def create_delegated_token(self, principal: Principal, delegation_id: uuid.UUID) -> TokenSecret:
        """The delegation's service account obtains a token whose subject is the member (D11)."""
        organization = await self._organizations.get(principal.org_id)
        if organization is None:
            raise NotFound("organization")
        organization.require_surface(Surface.API_TOKENS)
        delegation = await self._delegations.get(principal.org_id, delegation_id)
        now = await self._clock.now()
        if (
            delegation is None
            or principal.service_account_id is None
            or delegation.service_account_id != principal.service_account_id
        ):
            raise NotFound("delegation")
        if delegation.revoked_at is not None or delegation.expires_at <= now:
            raise Forbidden("The delegation ended.")
        secret = generate_token(TokenKind.DELEGATED)
        token = new_token(
            org_id=principal.org_id,
            token_id=uuid7(),
            secret=secret,
            scopes=delegation.scopes,
            now=now,
            lifetime=delegation.expires_at - now,
            subject_member_id=delegation.member_id,
            actor_service_account_id=delegation.service_account_id,
            delegation_id=delegation.id,
            project_ids=delegation.project_ids,
        )
        attribution = Attribution(
            org_id=principal.org_id,
            trust=TrustLevel.SERVICE,
            member_id=delegation.member_id,
            service_account_id=delegation.service_account_id,
            on_behalf_of=delegation.member_id,
        )
        await self._tokens.add(token)
        await self._journal.record(
            principal.org_id, ChainRef.organization(principal.org_id), [token.issued_event()], attribution
        )
        return TokenSecret(token, secret.plaintext)
