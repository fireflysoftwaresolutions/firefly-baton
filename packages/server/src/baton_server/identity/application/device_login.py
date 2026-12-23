"""The device login (RFC 8628) hosted by baton: ``requestDeviceCode``, ``pollDeviceToken``, ``getDeviceApproval``,
``approveDevice`` (ADR 0009, C-BE-05, ADR 0024 for the one-hour admin token)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from pyfly.container import service

from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.identity.application.authentication import require_step_up
from baton_server.identity.application.outbound import ClientNetwork, RateLimiter
from baton_server.identity.application.ports import (
    DeviceAuthorizationStore,
    DeviceRepository,
    MemberRepository,
    OrganizationRepository,
    TokenStore,
)
from baton_server.identity.application.views import ApprovalView
from baton_server.identity.domain.device_login import (
    MAX_PENDING,
    POLL_INTERVAL_SECONDS,
    DeviceAuthorization,
    DeviceLoginStatus,
    PollAnswer,
    hash_device_code,
    new_device_code,
    new_user_code,
    normalize_user_code,
    proposed_device_name,
)
from baton_server.identity.domain.devices import Device
from baton_server.identity.domain.events import DeviceRegistered
from baton_server.identity.domain.organization import Organization
from baton_server.identity.domain.tokens import AGENT_SCOPES, RevocationReason, TokenKind, generate_token, new_token
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import (
    Forbidden,
    NotFound,
    RateLimited,
    Unavailable,
    ValidationFailed,
    with_aftermath,
)
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import OrgRole, Principal, Scope

CODE_REQUESTS_PER_IP = 10
CODE_ENTRIES_PER_CONSOLE_SESSION = 5
WINDOW = dt.timedelta(minutes=10)
ADMIN_SCOPES = frozenset({Scope.ADMIN, Scope.READ, Scope.IMPORT})
"""The admin token's scopes (ADR 0024 decision 1, D255): ``import`` lets an admin who signed in again approve an
import whose identity map names other members (C-MG-02); the import still checks the admin role and the step-up."""


@dataclass(frozen=True, slots=True)
class DeviceCode:
    device_code: str
    user_code: str
    verification_uri: str
    expires_in: int
    interval: int


@dataclass(frozen=True, slots=True)
class IssuedDeviceToken:
    access_token: str
    expires_in: int
    device: Device
    organization: Organization
    token_kind: TokenKind


class OAuthDeviceError(Exception):
    """An RFC 8628 error answer (400 with ``{"error": …}``)."""

    def __init__(self, error: str, description: str) -> None:
        super().__init__(description)
        self.error = error
        self.description = description


@service
class DeviceLoginService:
    def __init__(
        self,
        authorizations: DeviceAuthorizationStore,
        organizations: OrganizationRepository,
        members: MemberRepository,
        devices: DeviceRepository,
        tokens: TokenStore,
        journal: Journal,
        limiter: RateLimiter,
        clock: DatabaseClock,
        properties: BatonProperties,
        facts: FactPublisher,
    ) -> None:
        self._authorizations = authorizations
        self._organizations = organizations
        self._members = members
        self._devices = devices
        self._tokens = tokens
        self._journal = journal
        self._limiter = limiter
        self._clock = clock
        self._verification_uri = properties.device_verification_uri
        self._facts = facts

    async def request_code(
        self,
        *,
        device_name: str,
        platform: str,
        install_id_hash_hex: str,
        network: ClientNetwork,
        os_version: str | None = None,
        organization: str | None = None,
        purpose: str = "device",
    ) -> DeviceCode:
        """No completion URI in the answer (C-BE-05): the person types the code on a page they opened themselves."""
        retry = await self._limiter.allow(f"device-code:{network.address}", limit=CODE_REQUESTS_PER_IP, per=WINDOW)
        if retry is not None:
            raise RateLimited(retry)
        now = await self._clock.now()
        if await self._authorizations.count_pending(now) >= MAX_PENDING:
            raise Unavailable("Too many logins are pending; try again in a few minutes.", retry_after_seconds=30)
        if purpose not in ("device", "admin"):
            raise ValidationFailed("purpose is device or admin.", errors=[("/purpose", "unknown")])
        try:
            install_hash = bytes.fromhex(install_id_hash_hex)
        except ValueError as error:
            raise ValidationFailed(
                "install_id_hash is 64 hex characters.", errors=[("/install_id_hash", "hex")]
            ) from error
        device_code, code_hash = new_device_code()
        authorization = DeviceAuthorization.request(
            authorization_id=uuid7(),
            device_code_hash=code_hash,
            user_code=new_user_code(),
            requested_name=device_name,
            platform=platform,
            install_id_hash=install_hash,
            now=now,
            os_version=os_version,
            ip_country=network.country,
            ip_network=network.network,
            organization_slug=organization,
        )
        authorization.purpose = purpose
        await self._authorizations.add(authorization)
        return DeviceCode(
            device_code=device_code,
            user_code=authorization.user_code,
            verification_uri=self._verification_uri,
            expires_in=int((authorization.expires_at - now).total_seconds()),
            interval=POLL_INTERVAL_SECONDS,
        )

    async def approval_view(self, principal: Principal, entered: str) -> ApprovalView:
        """The pending request a signed-in person is about to approve; wrong codes count against the session.

        A request that is no longer pending still answers, with its state (ADR 0046), to the person who approved it
        (approved or used, with ``used_at``), and to anyone who enters a code that failed approvals locked (the
        flow must restart; the count stays here). Every other closed request answers 404, like an unknown code."""
        authorization = await self._shown(principal, entered)
        member_id = _member_of(principal)
        reused = await self._devices.find_by_install(principal.org_id, member_id, authorization.install_id_hash)
        ordinal = await self._devices.count_for_member(principal.org_id, member_id) + 1
        return ApprovalView(
            authorization,
            proposed_device_name(authorization.requested_name, authorization.platform, ordinal),
            reused,
            authorization.view_state(await self._clock.now()),
        )

    async def _shown(self, principal: Principal, entered: str) -> DeviceAuthorization:
        if principal.console_session_id is None or principal.member_id is None:
            raise Forbidden("Device logins are approved in the console.")
        code = normalize_user_code(entered)
        now = await self._clock.now()
        pending = await self._authorizations.pending_by_user_code(code) if code else None
        if pending is not None and pending.is_open(now):
            return pending
        latest = await self._authorizations.latest_by_user_code(code) if code else None
        if latest is not None and (latest.locked or _approved_by(latest, principal)):
            return latest
        return await self._pending(principal, entered)

    async def _pending(self, principal: Principal, entered: str) -> DeviceAuthorization:
        if principal.console_session_id is None or principal.member_id is None:
            raise Forbidden("Device logins are approved in the console.")
        code = normalize_user_code(entered)
        authorization = await self._authorizations.pending_by_user_code(code) if code else None
        now = await self._clock.now()
        if authorization is None or not authorization.is_open(now):
            retry = await self._limiter.allow(
                f"device-entry:{principal.console_session_id}", limit=CODE_ENTRIES_PER_CONSOLE_SESSION, per=WINDOW
            )
            if retry is not None:
                raise RateLimited(retry)
            raise NotFound("login request")
        return authorization

    async def decide(
        self, principal: Principal, *, entered: str, approve: bool, device_name: str | None, signed_in_at: dt.datetime
    ) -> None:
        """Approve or deny. Approval needs a sign-in under 5 minutes old; an admin-token request needs an admin whose
        sign-in is under 15 minutes old (ADR 0024). A refused approval still counts against the code: the count is
        written in a unit of its own after the refusal rolls back (five lock the code)."""
        authorization = await self._pending(principal, entered)
        now = await self._clock.now()
        if not approve:
            authorization.deny(now)
            await self._authorizations.save(authorization)
            return
        member_id = _member_of(principal)
        try:
            if authorization.purpose == "admin":
                require_step_up(principal, now)
            name = device_name or proposed_device_name(authorization.requested_name, authorization.platform, 1)
            authorization.approve(
                now=now, org_id=principal.org_id, member_id=member_id, device_name=name, signed_in_at=signed_in_at
            )
        except Forbidden as refused:
            raise with_aftermath(refused, self._failed_approval(authorization.device_code_hash)) from None
        await self._authorizations.save(authorization)

    def _failed_approval(self, device_code_hash: bytes) -> Callable[[], Coroutine[Any, Any, None]]:
        async def record() -> None:
            authorization = await self._authorizations.by_device_code(device_code_hash)
            if authorization is not None:
                authorization.record_failed_approval()
                await self._authorizations.save(authorization)

        return record

    async def poll(self, device_code: str) -> tuple[DeviceAuthorization, PollAnswer]:
        """First half of ``pollDeviceToken``, in a resolver transaction (no organization yet)."""
        authorization = await self._authorizations.by_device_code(hash_device_code(device_code))
        if authorization is None:
            raise OAuthDeviceError("invalid_grant", "Unknown device code.")
        now = await self._clock.now()
        answer = authorization.poll(now)
        await self._authorizations.save(authorization)
        return authorization, answer

    async def issue(self, device_code_hash: bytes) -> IssuedDeviceToken:
        """Second half, in the approving organization: register or reuse the device and issue its token once.

        The authorization is read again in this unit (the store locks its row), so two polls racing on one approval
        issue one token: the second finds it consumed and answers ``invalid_grant``."""
        authorization = await self._authorizations.by_device_code(device_code_hash)
        if authorization is None or authorization.status is DeviceLoginStatus.CONSUMED:
            raise OAuthDeviceError("invalid_grant", "The code was used already.")
        if (
            authorization.status is not DeviceLoginStatus.APPROVED
            or authorization.approved_org_id is None
            or authorization.approved_member_id is None
        ):
            raise OAuthDeviceError("authorization_pending", "Not approved yet.")
        org_id, member_id = authorization.approved_org_id, authorization.approved_member_id
        organization = await self._organizations.get(org_id)
        member = await self._members.get(org_id, member_id)
        if organization is None or member is None or not member.active:
            raise OAuthDeviceError("access_denied", "The approving membership is not active.")
        now = await self._clock.now()
        events: list[EntryDraft] = []
        created: Device | None = None
        admin = authorization.purpose == "admin"
        device = await self._devices.find_by_install(org_id, member_id, authorization.install_id_hash)
        if admin:
            # An admin token is bound to the device this installation registered already; it rotates nothing.
            if device is None or not device.active:
                raise OAuthDeviceError("access_denied", "Run baton login on this machine before baton login --admin.")
            if member.org_role is not OrgRole.ADMIN:
                raise OAuthDeviceError("access_denied", "The approving member is no longer an admin.")
        elif device is not None and device.active:
            reused = await self._tokens.revoke_where(org_id, now, RevocationReason.ROTATED, device_id=device.id)
            events.append(device.registered_event(reused=True))
            events.extend(EntryDraft("token.revoked", "token", token.id, {"reason": "rotated"}) for token in reused)
        else:
            device, registered = Device.register_local(
                org_id=org_id,
                device_id=uuid7(),
                member_id=member_id,
                name=authorization.approved_name or authorization.requested_name,
                platform=authorization.platform,
                os_version=authorization.os_version,
                install_id_hash=authorization.install_id_hash,
                now=now,
            )
            await self._devices.add(device)
            events.extend(registered)
            created = device
        secret = generate_token(TokenKind.ADMIN if admin else TokenKind.DEVICE)
        token = new_token(
            org_id=org_id,
            token_id=uuid7(),
            secret=secret,
            scopes=ADMIN_SCOPES if admin else AGENT_SCOPES,
            now=now,
            subject_member_id=member_id,
            device_id=device.id,
        )
        await self._tokens.add(token)
        events.append(token.issued_event())
        authorization.consume(device.id, now)
        await self._authorizations.save(authorization)
        attribution = Attribution(org_id=org_id, trust=TrustLevel.DEVICE_CLI, member_id=member_id, device_id=device.id)
        await self._journal.record(org_id, ChainRef.organization(org_id), events, attribution)
        if created is not None:
            await self._facts.publish(
                DeviceRegistered(
                    org_id=org_id,
                    member_id=member_id,
                    device_id=created.id,
                    kind=created.kind.value,
                    host=created.platform,
                    network=authorization.ip_network,
                )
            )
        return IssuedDeviceToken(
            access_token=secret.plaintext,
            expires_in=int((token.expires_at - now).total_seconds()),
            device=device,
            organization=organization,
            token_kind=token.kind,
        )


def _approved_by(authorization: DeviceAuthorization, principal: Principal) -> bool:
    return (
        authorization.approved_member_id is not None
        and authorization.approved_member_id == principal.member_id
        and authorization.approved_org_id == principal.org_id
    )


def _member_of(principal: Principal) -> uuid.UUID:
    if principal.member_id is None:
        raise Forbidden("Device logins are approved by a member in the console.")
    return principal.member_id


def oauth_error_for(answer: PollAnswer) -> OAuthDeviceError:
    descriptions = {
        PollAnswer.AUTHORIZATION_PENDING: "The person has not approved the login yet.",
        PollAnswer.SLOW_DOWN: "Polling too fast; wait the interval plus 5 seconds.",
        PollAnswer.ACCESS_DENIED: "The login was denied.",
        PollAnswer.EXPIRED_TOKEN: "The code expired; run baton login again.",
        PollAnswer.INVALID_GRANT: "The code was used already.",
    }
    return OAuthDeviceError(answer.value, descriptions[answer])


def problem_for(answer: PollAnswer) -> ProblemType:
    return {
        PollAnswer.AUTHORIZATION_PENDING: ProblemType.AUTHORIZATION_PENDING,
        PollAnswer.SLOW_DOWN: ProblemType.SLOW_DOWN,
        PollAnswer.ACCESS_DENIED: ProblemType.ACCESS_DENIED,
        PollAnswer.EXPIRED_TOKEN: ProblemType.EXPIRED_TOKEN,
    }.get(answer, ProblemType.BAD_REQUEST)
