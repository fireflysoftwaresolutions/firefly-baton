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
from baton_server.identity.application.accounts import refuse_agents
from baton_server.identity.application.authentication import require_step_up, revoke_family
from baton_server.identity.application.ports import (
    DelegationRepository,
    DeviceRepository,
    OrganizationRepository,
    ServiceAccountRepository,
    TokenRevocationNotifier,
    TokenStore,
)
from baton_server.identity.domain.accounts import Delegation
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
    TokenRevokedMeanwhile,
    TokenState,
    generate_token,
    new_token,
)
from baton_server.journal.application.api import AsOf, Journal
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
        """D54: a replay revokes the token issued under the key and issues a successor in the same shape.

        The stored first answer always names the first token issued under the key, so each replacement is linked
        from the one it replaced (``successor_token_id``): a replay follows those links to the newest one, revokes
        it and issues the next one from it, and only one token issued under the key is ever live."""
        now = await self._clock.now()
        issued = await self._tokens.get(principal.org_id, issued_token_id)
        if issued is None:
            raise NotFound("token")
        if issued.kind is TokenKind.DEVICE and issued.rotated_from_token_id is not None:
            parent = await self._tokens.get(principal.org_id, issued.rotated_from_token_id)
            if parent is None or parent.usable_at(now) is not TokenState.IN_GRACE:
                raise self._family_revoked(issued, now)
        delegation = (
            await self._delegations.lock_shared(issued.org_id, issued.delegation_id)
            if issued.delegation_id is not None
            else None
        )
        # A session token's work session is locked before its tokens, as its end locks it: an end that committed
        # first is seen here, and an end that waits for this replay sees the successor it committed.
        if issued.session_id is not None and not await self._tokens.lock_work_session(
            issued.org_id, issued.session_id, shared=True
        ):
            raise Unauthorized("The work session ended; nothing is issued again.", slug=ProblemType.TOKEN_REVOKED)
        line = await self._replacements(principal.org_id, issued)
        previous = line[-1]
        self._require_reissuable(previous, delegation, now)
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
        revoked: list[uuid.UUID] = []
        events: list[EntryDraft] = []
        for replaced in line[:-1]:
            # Already reissued, unless the first one was rotated since and is still in its grace: that ends too.
            ended = replaced.revoke(now, RevocationReason.REISSUED)
            if ended:
                await self._save_replaced(replaced, now)
                revoked.append(replaced.id)
                events += ended
        previous.revoke(now, RevocationReason.REISSUED)
        previous.successor_token_id = successor_id
        # Conditional on no other successor stored and on the token not revoked meanwhile: a replay racing this one
        # finds this link and is a reuse; a revocation that committed first keeps its reason.
        await self._save_replaced(previous, now)
        await self._tokens.add(successor)
        await self._notifier.token_revoked(principal.org_id, [*revoked, previous.id])
        await self._record(
            principal,
            [
                *events,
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

    async def _save_replaced(self, token: Token, now: dt.datetime) -> None:
        """Save a token that names its successor: 401 ``token-revoked`` when a revocation committed while the write
        waited for its row, and the family's revocation when another successor was stored first."""
        try:
            await self._tokens.save(token)
        except TokenRevokedMeanwhile:
            raise Unauthorized(
                "The token was revoked; nothing is issued again.", slug=ProblemType.TOKEN_REVOKED
            ) from None
        except TokenReuseDetected:
            raise self._family_revoked(token, now) from None

    @staticmethod
    def _require_reissuable(newest: Token, delegation: Delegation | None, now: dt.datetime) -> None:
        """A replay issues again only what the first call could still issue now: the newest token under the key was
        not ended by anything but a reissue or a rotation (a revoked delegation, an ended work session, a logout, a
        removed member or an admin's revocation each end it for good), and a delegated token's delegation is still
        live. Otherwise 401 ``token-revoked`` and nothing is issued."""
        if newest.revoked_at is not None and newest.revoked_reason not in (
            RevocationReason.REISSUED,
            RevocationReason.ROTATED,
        ):
            raise Unauthorized("The token was revoked; nothing is issued again.", slug=ProblemType.TOKEN_REVOKED)
        # The delegation was read FOR SHARE before the line of tokens, so a racing revokeDelegation comes before
        # or after this replay.
        if newest.delegation_id is not None and (
            delegation is None or delegation.revoked_at is not None or delegation.expires_at <= now
        ):
            raise Unauthorized("The delegation ended; nothing is issued again.", slug=ProblemType.TOKEN_REVOKED)

    async def _replacements(self, org_id: uuid.UUID, issued: Token) -> list[Token]:
        """``issued`` and the tokens that replaced it in turn, through their ``successor_token_id`` links; the last
        one is the newest."""
        line = [issued]
        seen = {issued.id}
        while line[-1].successor_token_id is not None and line[-1].successor_token_id not in seen:
            replacement = await self._tokens.get(org_id, line[-1].successor_token_id)
            if replacement is None:
                break
            line.append(replacement)
            seen.add(replacement.id)
        return line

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
        # The write is conditional on no successor stored yet and on the token not revoked meanwhile: of two
        # rotations racing from one token, the later one finds the earlier's successor here and is a reuse, as in
        # sequence; a logout or revocation that committed while this write waited keeps the token revoked (401).
        await self._save_replaced(current, now)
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
        """``revokeToken``: the token's member or an admin; ``compromised`` journals the usable period (EC-13).
        A token an agent holds revokes only itself (a logout); another of its member's tokens only the person revokes
        (``refuse_agents``), the device CLI with a person confirmation.

        For a device token, ``compromised`` revokes its whole rotation family, a rotated parent still in its grace
        included. A logout or an admin revocation of a device token that was live does too: the rotated tokens it
        came from would otherwise keep signing in until their grace ends. Revoking a rotated token still in its
        grace revokes that token only, and its live successor keeps working.

        The usable period runs from ``usable_from``, or from the token's issue when it names none or an earlier
        moment, to now. Whoever holds a copy can report the token compromised first, with a period of its own: its
        member, in a console sign-in under 15 minutes old, or an admin then reports it again, as one more
        ``token.compromise_reported`` ending at the revocation, and nothing more is revoked."""
        text = require_reason(reason)
        token = await self._tokens.get(principal.org_id, token_id)
        if token is None or not self._may_manage(principal, token):
            raise NotFound("token")
        now = await self._clock.now()
        if not self._own(principal, token):
            require_step_up(principal, now)
        elif token.id != principal.token_id:
            refuse_agents(principal, "Only you revoke another of your tokens", "baton token revoke")
        if token.revoked_at is not None and token.revoked_reason is not RevocationReason.ROTATED:
            if not compromised:
                raise Conflict(ProblemType.TOKEN_REVOKED, "The token is already revoked.")
            return await self._report_again(principal, token, token.revoked_at, text, usable_from, now)
        was_live = token.revoked_at is None
        revocation = (
            RevocationReason.COMPROMISED
            if compromised
            else (RevocationReason.LOGOUT if self._own(principal, token) else RevocationReason.ADMIN)
        )
        period = self._usable_period(token, usable_from, now) if compromised else None
        reason_text = (TextField("reason", text, principal.member_id),)
        events = [
            EntryDraft(event.type, event.subject_type, event.subject_id, event.payload, reason_text)
            for event in token.revoke(now, revocation)
        ]
        if period is not None:
            events.append(period)
        await self._tokens.save(token)
        revoked = [token.id]
        if token.kind is TokenKind.DEVICE and (compromised or was_live):
            # Whoever copied a device token may hold its rotated parent, still in its grace, or a successor: the
            # whole family goes, as on a detected reuse (C-BE-11, AB-13). Ending the device's live token ends the
            # grace of the tokens it was rotated from as well, so a logged-out device stops at once.
            family = await self._tokens.revoke_family(principal.org_id, token.family, now, revocation)
            others = [member.id for member in family if member.id != token.id]
            revoked += others
            events += [EntryDraft("token.revoked", "token", other, {"reason": revocation.value}) for other in others]
        await self._notifier.token_revoked(principal.org_id, revoked)
        await self._record(principal, events)
        if token.session_id is not None:
            await self._facts.publish(
                SessionTokensRevoked(
                    org_id=principal.org_id,
                    session_ids=(token.session_id,),
                    reason=revocation.value,
                    token_id=token.id,
                )
            )
        return token

    @staticmethod
    def _usable_period(
        token: Token, usable_from: dt.datetime | None, until: dt.datetime, texts: tuple[TextField, ...] = ()
    ) -> EntryDraft:
        """``token.compromise_reported`` for the period that ends at ``until``: it starts at ``usable_from``, or at
        the token's issue when ``usable_from`` names none or an earlier moment. A ``usable_from`` after ``until``
        answers 422, so a report never names a period that ends before it starts."""
        if usable_from is not None and usable_from > until:
            raise ValidationFailed(
                "usable_from is a moment the token could be used: not after now, nor after its revocation.",
                errors=[("/usable_from", "after the period the token was usable")],
            )
        start = token.created_at if usable_from is None else max(usable_from, token.created_at)
        return EntryDraft(
            "token.compromise_reported",
            "token",
            token.id,
            {"usable_from": start, "usable_until": until, "entries_marked": 0},
            texts,
        )

    async def _report_again(
        self,
        principal: Principal,
        token: Token,
        revoked_at: dt.datetime,
        reason: str,
        usable_from: dt.datetime | None,
        now: dt.datetime,
    ) -> Token:
        """A compromise reported for a token already revoked: whoever held a copy may have reported it first, with a
        period of its own choosing, so a person corrects it with one more ``token.compromise_reported`` whose
        period ends at the revocation. The token's member needs a console sign-in under 15 minutes old (an admin
        passed the same step-up before); a token an agent holds gets 403. Nothing more is revoked."""
        if not principal.stepped_up(now):
            raise Forbidden(
                "Sign in again in the console, or use an admin token from baton login --admin.",
                slug=ProblemType.RECENT_SIGN_IN_REQUIRED,
            )
        texts = (TextField("reason", reason, principal.member_id),)
        await self._record(principal, [self._usable_period(token, usable_from, revoked_at, texts)])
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
        moment: AsOf | None = None,
    ) -> Page[Token]:
        """Own tokens; admins see all. Never with secrets. As of ``moment``, the tokens then."""
        if principal.org_role is OrgRole.ADMIN:
            member = None
        elif principal.member_id is not None:
            member = principal.member_id
        else:
            raise Forbidden("Only members list tokens.")
        return await self._tokens.list(
            principal.org_id, page, member_id=member, kind=kind, device_id=device_id, moment=moment
        )

    async def revoke_for_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int:
        """When a session ends its token ends with it (published to execution through the api)."""
        now = await self._clock.now()
        # The session's row first, as a replay of its token locks it: a replay that committed while this end waited
        # left a successor this statement now sees and revokes.
        await self._tokens.lock_work_session(org_id, session_id, shared=False)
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
