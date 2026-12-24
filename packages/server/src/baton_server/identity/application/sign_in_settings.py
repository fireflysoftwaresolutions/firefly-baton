"""An organization's own provider and its sign-in policy, as its admins set them up (ADR 0049 decisions 7 to 10; ADR
0051 decisions 2 and 3; R61.1 to R61.4, R61.8, R61.10).

**Who.** Every write needs the admin's console session signed in within 15 minutes, a reason of 10 to 500
characters journaled in ``texts``, and is refused to admin tokens and every token an agent holds: these operations
change who can sign in. Reads need an admin.

**Secrets.** A client secret is sealed by the secret store the moment it arrives (``client_secret`` while the
provider is off, ``staged_client_secret`` while it is on), never answered, logged, journaled or kept in an
idempotency answer; answers carry its last 4 characters, its end date and when it was set. Staged settings that keep
the secret carry the live ciphertext under ``client_secret``. When a passing test or a turn-off applies staged
settings with a secret of their own, that secret is sealed again under ``client_secret`` before the provider is
saved.

**Tests.** ``prepare_test`` checks the rights and the limits (10 tests per organization per hour, one discovery or
key set fetch per provider per minute); the controller then reads discovery and the key set outside any unit; and
``start_test`` records the test (failed at its first failing step, or waiting for a sign-in) with a login attempt
whose purpose is ``test``. The callback finishes it (``record_test``): it signs nobody in and links nobody.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from pyfly.container import service

from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.identity.application.outbound import (
    OrganizationProviderClient,
    ProviderStep,
    ProviderStepFailed,
    RateLimiter,
    RefusedBy,
    SecretSealer,
)
from baton_server.identity.application.ports import (
    ConsoleSessionStore,
    IdentityLinkRepository,
    IdentityProviderRepository,
    LoginAttemptStore,
    MemberIdentity,
    MemberIdentityRepository,
    MemberRepository,
    ProviderTest,
    ProviderTestState,
    ProviderTestStore,
    SignInPolicy,
    SignInPolicyRepository,
    StoredProvider,
    UnlinkReason,
)
from baton_server.identity.application.window_notices import WindowNotices
from baton_server.identity.domain.console import LoginAttempt, LoginPurpose
from baton_server.identity.domain.organization import MemberKind, MemberStatus
from baton_server.identity.domain.providers import GroupsFrom, ProviderKind, ProviderSettings, groups_claim
from baton_server.identity.domain.sign_in_policy import (
    DEFAULT_SUSPEND_AFTER_DAYS,
    SUSPENSION_NOTICE,
    Connection,
    IdentityProvider,
    NoKeyRing,
    ProviderStatus,
    SealedSecret,
    SecretField,
    SettingsUnderTest,
    provider_name,
    suspend_after_days,
    suspension,
)
from baton_server.journal.application.api import AsOf, EntryQuery, Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import (
    Forbidden,
    NotFound,
    RateLimited,
    TransitionNotAllowed,
    Unavailable,
    ValidationFailed,
)
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.shared.kernel.versions import require_version

if TYPE_CHECKING:
    from baton_server.identity.application.domains import DomainView

REASON_MIN, REASON_MAX = 10, 500


class TurnedOffAfterRestore(StrEnum):
    """What ``SignInSettingsService.turn_off_after_restore`` did with one provider."""

    APPLIED = "applied"
    ALREADY = "already"
    ABSENT = "absent"
    REQUIRED = "required"
    """On, and its organization requires it in the restored database: turning it off is refused, and nothing is
    turned on or loosened to make it possible, so it stays on."""


TESTS_PER_HOUR = 10
FETCHES_PER_MINUTE = 1
TEST_LIFETIME = dt.timedelta(minutes=10)
EXPIRED_PER_RUN = 500
"""The waiting tests one run of the hourly job expires in an organization; ten tests an hour keep it far below."""
SECRET_NOTICE = dt.timedelta(days=30)
PREVIEW_NAMED = 20
NOTICE_LOOKBACK = dt.timedelta(days=7)
NOTICES_READ = 50
_HOUR, _MINUTE = dt.timedelta(hours=1), dt.timedelta(minutes=1)
CONNECTION_FIELDS = (
    "tenant_id",
    "issuer",
    "workspace_domain",
    "client_id",
    "client_secret",
    "groups_from",
    "groups_claim",
)
_KIND_FIELD = {
    ProviderKind.ENTRA_ID: "tenant_id",
    ProviderKind.GOOGLE_WORKSPACE: "workspace_domain",
    ProviderKind.OIDC: "issuer",
}


# -- who may change sign-in ------------------------------------------------------------------------------------------


def require_admin(principal: Principal) -> None:
    if principal.org_role is not OrgRole.ADMIN:
        raise Forbidden("This operation needs an organization admin.")


def require_sign_in_write(principal: Principal, now: dt.datetime) -> None:
    """An admin in the console, signed in within 15 minutes: an admin token or any token an agent holds is refused,
    because these operations change who can sign in (ADR 0049 decision 7)."""
    require_admin(principal)
    if principal.console_session_id is None or principal.agent_id is not None:
        raise Forbidden("Change sign-in from the console.")
    if not principal.stepped_up(now):
        raise Forbidden("Sign in again in the console to change sign-in.", slug=ProblemType.RECENT_SIGN_IN_REQUIRED)


def reason_text(principal: Principal, reason: str | None) -> tuple[TextField, ...]:
    text = (reason or "").strip()
    if not REASON_MIN <= len(text) <= REASON_MAX:
        raise ValidationFailed(
            f"A reason of {REASON_MIN} to {REASON_MAX} characters is required.",
            errors=[("/reason", "missing or too short")],
            slug=ProblemType.REASON_REQUIRED,
        )
    return (TextField("reason", text, principal.member_id),)


# -- settings as the admin enters them -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ProviderFields:
    """The connection fields of ``createIdentityProvider`` and ``updateIdentityProvider``; ``given`` names those the
    request sent (a field sent as null is given)."""

    tenant_id: str | None = None
    workspace_domain: str | None = None
    issuer: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    client_secret_ends_on: dt.date | None = None
    groups_from: str | None = None
    groups_claim: str | None = None
    given: frozenset[str] = frozenset()

    def connection_given(self) -> list[str]:
        return [name for name in CONNECTION_FIELDS if name in self.given]


def _refuse_other_kinds(kind: ProviderKind, fields: ProviderFields) -> None:
    others = [name for other, name in _KIND_FIELD.items() if other is not kind and name in fields.given]
    if others:
        raise ValidationFailed(
            f"A {kind.value} provider does not take {', '.join(others)}.",
            errors=[(f"/{name}", "not for this kind") for name in others],
        )


def checked_issuer(issuer: str, *, insecure_hosts: frozenset[str]) -> str:
    """An ``oidc`` issuer: https, or http only for a host of ``baton.identity.emulation.insecure-issuers`` (dev and
    test profiles only; the prod profile refuses the setting, so every http issuer answers 422 there; D307, D327)."""
    parts = urlsplit(issuer.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and host:
        return issuer.strip()
    if parts.scheme == "http" and host and host in insecure_hosts:
        return issuer.strip()
    raise ValidationFailed(
        "An issuer is an https URL; http is only for the emulation's hosts.", errors=[("/issuer", "not https")]
    )


def build_settings(
    kind: ProviderKind,
    fields: ProviderFields,
    *,
    base: ProviderSettings | None,
    properties: BatonProperties,
) -> ProviderSettings:
    """The settings of ``kind`` from ``fields``, each missing field taken from ``base`` (an update)."""
    _refuse_other_kinds(kind, fields)
    emulation = properties.identity.emulation

    def chosen(name: str, current: Any) -> Any:
        return getattr(fields, name) if name in fields.given else current

    client_id = chosen("client_id", base.client_id if base is not None else None)
    if not client_id:
        raise ValidationFailed("A client id is required.", errors=[("/client_id", "missing")])
    groups_value = chosen("groups_from", base.groups_from.value if base is not None else None)
    if kind is ProviderKind.ENTRA_ID:
        if "groups_claim" in fields.given and fields.groups_claim is not None:
            raise ValidationFailed("Entra ID sends groups or roles.", errors=[("/groups_claim", "not for this kind")])
        tenant = chosen("tenant_id", str(base.tenant_id) if base is not None and base.tenant_id else None)
        if tenant is None:
            raise ValidationFailed("Entra ID needs the directory (tenant) id.", errors=[("/tenant_id", "missing")])
        return ProviderSettings.entra(
            tenant_id=tenant,
            client_id=client_id,
            groups_from=GroupsFrom(groups_value or GroupsFrom.GROUPS.value),
            emulated_authority=emulation.entra_authority,
        )
    if kind is ProviderKind.GOOGLE_WORKSPACE:
        if groups_value not in (None, GroupsFrom.NONE.value) or (
            "groups_claim" in fields.given and fields.groups_claim is not None
        ):
            raise ValidationFailed(
                "Google Workspace sends no groups at sign-in, so teams are set in baton.",
                errors=[("/groups_from", "not for this kind")],
            )
        domain = chosen("workspace_domain", base.workspace_domain if base is not None else None)
        if domain is None:
            raise ValidationFailed("Google Workspace needs its domain.", errors=[("/workspace_domain", "missing")])
        return ProviderSettings.google(domain=domain, client_id=client_id, emulated_issuer=emulation.google_issuer)
    issuer = chosen("issuer", base.issuer if base is not None else None)
    if issuer is None:
        raise ValidationFailed("Another provider needs its issuer.", errors=[("/issuer", "missing")])
    issuer = checked_issuer(issuer, insecure_hosts=frozenset(emulation.insecure_issuers))
    groups = GroupsFrom(groups_value or GroupsFrom.CLAIM.value)
    if groups is GroupsFrom.NONE:
        claim_name: str | None = None
    elif groups is GroupsFrom.CLAIM:
        current = base.groups_claim if base is not None else None
        claim_name = groups_claim(chosen("groups_claim", current))
    else:
        raise ValidationFailed(
            "Another provider sends groups in a claim, or none.", errors=[("/groups_from", "not for this kind")]
        )
    return ProviderSettings.oidc(issuer=issuer, client_id=client_id, groups_claim_name=claim_name)


# -- views -----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ProviderView:
    stored: StoredProvider
    last_test: ProviderTest | None
    callback_uri: str
    now: dt.datetime

    @property
    def provider(self) -> IdentityProvider:
        return self.stored.provider

    def ending(self, secret: SealedSecret) -> bool:
        return secret.ends_on is not None and dt.datetime.combine(secret.ends_on, dt.time(), dt.UTC) - self.now <= (
            SECRET_NOTICE
        )


@dataclass(frozen=True, slots=True)
class ProviderTestView:
    test: ProviderTest
    authorization_url: str | None = None
    browser: str | None = field(default=None, repr=False)
    """The browser secret of the test's login attempt, for the login cookie (never stored)."""


@dataclass(frozen=True, slots=True)
class PreparedTest:
    """What ``prepare_test`` read: the provider, which settings the test uses, and at which version."""

    provider_id: uuid.UUID
    of: SettingsUnderTest
    version: int
    settings: ProviderSettings


@dataclass(frozen=True, slots=True)
class PolicyView:
    policy: SignInPolicy
    changed_at: dt.datetime | None = None


@dataclass(frozen=True, slots=True)
class PolicyPreview:
    suspend_after_days: int
    stopped_at_once: int
    warned_at_once: int
    members: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class SignInNotice:
    """A notice of the settings page (``SignInNotice``): a kind, baton's fixed words and when it began."""

    kind: str
    text: str
    at: dt.datetime


@dataclass(frozen=True, slots=True)
class SignInSettingsPage:
    """``getSignInSettings``: the policy, the provider that is not removed, the first domains and the notices."""

    policy: SignInPolicy
    provider: ProviderView | None
    domains: Sequence[DomainView]
    notices: Sequence[SignInNotice]


def _midnight(day: dt.date) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(), dt.UTC)


def sign_in_notices(
    provider: ProviderView | None, domains: Sequence[DomainView], journaled: Sequence[SignInNotice] = ()
) -> list[SignInNotice]:
    """The page's notices, newest first: the client secret within 30 days of its end date or past it, each failing
    or lapsed domain (names are the admins' own, through ``sanitize_inline``), and the ``journaled`` ones."""
    found: list[SignInNotice] = list(journaled)
    live = provider.provider.live if provider is not None else None
    if provider is not None and live is not None and live.secret.ends_on is not None:
        ends_on = live.secret.ends_on
        name = sanitize_inline(provider.provider.name)
        if ends_on < provider.now.date():
            found.append(
                SignInNotice(
                    "secret_ended",
                    f"The client secret of {name} ended on {ends_on.isoformat()}. Sign-in through it stops until an "
                    "admin enters a new one.",
                    _midnight(ends_on + dt.timedelta(days=1)),
                )
            )
        elif provider.ending(live.secret):
            found.append(
                SignInNotice(
                    "secret_ending",
                    f"The client secret of {name} ends on {ends_on.isoformat()}. Sign-in through it stops then.",
                    _midnight(ends_on) - SECRET_NOTICE,
                )
            )
    for view in domains:
        domain = view.domain
        name = sanitize_inline(domain.domain)
        if domain.status.value == "failing" and domain.failing_since is not None:
            text = f"baton no longer finds the TXT record of {name}; it lapses after 7 days without it."
            found.append(SignInNotice("domain_failing", text, domain.failing_since))
        elif domain.status.value == "lapsed" and domain.last_checked_at is not None:
            # A lapsed domain keeps no time of its own: the notice is dated by the last lookup that confirmed it.
            text = f"{name} lapsed: it no longer routes sign-ins or lets people join."
            found.append(SignInNotice("domain_lapsed", text, domain.last_checked_at))
    return sorted(found, key=lambda notice: notice.at, reverse=True)


DEFAULT_POLICY = SignInPolicy(
    required=False, suspend_after_days=DEFAULT_SUSPEND_AFTER_DAYS, version=1, required_since=None
)


def _test_steps(failure: ProviderStepFailed) -> tuple[Mapping[str, Any], ...]:
    """The steps up to the first failed one, the rest skipped (``IdentityProviderTest.steps``)."""
    order = [ProviderStep.DISCOVERY, ProviderStep.KEYS, ProviderStep.SIGN_IN, ProviderStep.TOKEN, ProviderStep.ID_TOKEN]
    order.append(ProviderStep.CLAIMS)
    steps: list[Mapping[str, Any]] = []
    for step in order:
        if step is failure.step:
            steps.append(
                {
                    "step": step.value,
                    "outcome": "failed",
                    "message": failure.message,
                    "provider_code": failure.provider_code,
                }
            )
        elif any(item["outcome"] == "failed" for item in steps):
            steps.append({"step": step.value, "outcome": "skipped", "message": None, "provider_code": None})
        else:
            steps.append({"step": step.value, "outcome": "passed", "message": None, "provider_code": None})
    return tuple(steps)


# -- the service -----------------------------------------------------------------------------------------------------


@service
class SignInSettingsService:
    def __init__(
        self,
        providers: IdentityProviderRepository,
        tests: ProviderTestStore,
        policies: SignInPolicyRepository,
        members: MemberRepository,
        identities: MemberIdentityRepository,
        links: IdentityLinkRepository,
        attempts: LoginAttemptStore,
        console_sessions: ConsoleSessionStore,
        sealer: SecretSealer,
        client: OrganizationProviderClient,
        limiter: RateLimiter,
        journal: Journal,
        clock: DatabaseClock,
        properties: BatonProperties,
        windows: WindowNotices | None = None,
    ) -> None:
        """``windows`` is the application's (always registered): a slice without it announces no window change."""
        self._providers = providers
        self._tests = tests
        self._policies = policies
        self._members = members
        self._identities = identities
        self._links = links
        self._attempts = attempts
        self._console_sessions = console_sessions
        self._sealer = sealer
        self._client = client
        self._limiter = limiter
        self._journal = journal
        self._clock = clock
        self._properties = properties
        self._callback_uri = properties.callback_uri
        self._windows = windows

    async def _record(self, principal: Principal, events: Sequence[EntryDraft]) -> None:
        if events:
            await self._journal.record(
                principal.org_id, ChainRef.organization(principal.org_id), events, principal.attribution()
            )

    async def _view(self, stored: StoredProvider, now: dt.datetime) -> ProviderView:
        last = await self._tests.latest(stored.provider.org_id, stored.provider.id)
        return ProviderView(stored, last, self._callback_uri, now)

    def _seal(
        self,
        principal: Principal,
        provider_id: uuid.UUID,
        secret: str,
        field: SecretField,
        ends_on: dt.date | None,
        now: dt.datetime,
    ) -> SealedSecret:
        try:
            return self._sealer.seal(
                secret, org_id=principal.org_id, provider_id=provider_id, field=field, ends_on=ends_on, now=now
            )
        except NoKeyRing:
            raise Unavailable("This deployment has no key ring for client secrets.", retry_after_seconds=300) from None

    def _settle_secret(self, provider: IdentityProvider) -> None:
        """Staged settings with a secret of their own became live: seal it again under ``client_secret``."""
        if provider.live is not None and not provider.live.secret.live_field:
            live = provider.live
            secret = self._sealer.reseal(
                live.secret, org_id=provider.org_id, provider_id=provider.id, to_field=SecretField.CLIENT_SECRET
            )
            provider.live = replace(live, secret=secret)
        provider.reseal_staged_secret = False

    async def _locked(self, principal: Principal, provider_id: uuid.UUID) -> StoredProvider:
        stored = await self._providers.lock(principal.org_id, provider_id)
        if stored is None:
            raise NotFound("identity provider")
        return stored

    # -- reads ---------------------------------------------------------------------------------------------------

    async def get(self, principal: Principal, provider_id: uuid.UUID, *, moment: AsOf | None = None) -> ProviderView:
        require_admin(principal)
        stored = await self._providers.get(principal.org_id, provider_id, moment=moment)
        if stored is None:
            raise NotFound("identity provider")
        return await self._view(stored, await self._clock.now())

    async def list(
        self, principal: Principal, page: PageRequest, *, include_removed: bool, moment: AsOf | None = None
    ) -> Page[ProviderView]:
        require_admin(principal)
        found = await self._providers.list(principal.org_id, page, include_removed=include_removed, moment=moment)
        now = await self._clock.now()
        return Page([await self._view(stored, now) for stored in found.items], found.next_cursor)

    async def current(self, principal: Principal) -> ProviderView | None:
        require_admin(principal)
        stored = await self._providers.current(principal.org_id)
        return await self._view(stored, await self._clock.now()) if stored is not None else None

    async def journal_notices(self, principal: Principal) -> list[SignInNotice]:
        """The page's notices of the last 7 days that the journal holds: each break-glass sign-in
        (``member.break_glass_signed_in``) and each sign-in whose groups could not be read
        (``operation.reported`` ``provider_groups_overage``), naming the member."""
        require_admin(principal)
        now = await self._clock.now()
        found = await self._journal.entries(
            principal.org_id,
            EntryQuery(
                type_prefixes=("member.break_glass_signed_in", "operation.reported"), since=now - NOTICE_LOOKBACK
            ),
            PageRequest(limit=NOTICES_READ),
        )
        wanted: list[tuple[str, uuid.UUID, dt.datetime]] = []
        for entry in found.items:
            if entry.type == "member.break_glass_signed_in":
                wanted.append(("break_glass_used", uuid.UUID(str(entry.subject_id)), entry.recorded_at))
            elif entry.type == "operation.reported" and entry.payload.get("kind") == "provider_groups_overage":
                target = entry.payload.get("target")
                if isinstance(target, str):
                    wanted.append(("groups_overage", uuid.UUID(target), entry.recorded_at))
        names = await self._members.display_names(principal.org_id, sorted({item[1] for item in wanted}, key=str))
        notices: list[SignInNotice] = []
        for kind, member_id, at in wanted:
            who = sanitize_inline(names.get(member_id, "A former member"))
            text = (
                f"{who} signed in with break-glass, through the deployment's provider."
                if kind == "break_glass_used"
                else f"{who} signed in without a usable groups claim, so their mapped teams did not change."
            )
            notices.append(SignInNotice(kind, text, at))
        return notices

    async def policy(self, principal: Principal, *, moment: AsOf | None = None) -> SignInPolicy:
        require_admin(principal)
        return await self._policies.get(principal.org_id, moment=moment) or DEFAULT_POLICY

    # -- the provider --------------------------------------------------------------------------------------------

    async def create(
        self, principal: Principal, *, kind: ProviderKind, name: str, fields: ProviderFields, reason: str
    ) -> ProviderView:
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        texts = reason_text(principal, reason)
        if principal.member_id is None:
            raise Forbidden("A member adds a provider.")
        settings = build_settings(kind, fields, base=None, properties=self._properties)
        if fields.client_secret is None:
            raise ValidationFailed("A client secret is required.", errors=[("/client_secret", "missing")])
        provider_id = uuid7()
        secret = self._seal(
            principal, provider_id, fields.client_secret, SecretField.CLIENT_SECRET, fields.client_secret_ends_on, now
        )
        provider = IdentityProvider(
            org_id=principal.org_id,
            id=provider_id,
            name=provider_name(name),
            status=ProviderStatus.OFF,
            live=Connection(settings, secret),
        )
        await self._providers.add(provider, created_by_member_id=principal.member_id)
        await self._record(
            principal,
            [EntryDraft("identity_provider.created", "identity_provider", provider_id, {"kind": kind.value}, texts)],
        )
        stored = await self._providers.get(principal.org_id, provider_id)
        if stored is None:
            raise NotFound("identity provider")
        return await self._view(stored, now)

    async def update(
        self,
        principal: Principal,
        provider_id: uuid.UUID,
        *,
        based_on: int | None,
        name: str | None,
        name_given: bool,
        fields: ProviderFields,
        reason: str,
    ) -> ProviderView:
        """While off a change applies at once and voids the last test; while on, a connection change is staged until
        a test of it passes (AC-374). The name and the secret's end date apply at once."""
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        texts = reason_text(principal, reason)
        stored = await self._locked(principal, provider_id)
        provider = stored.provider
        require_version(provider.version, based_on)
        if provider.status is ProviderStatus.REMOVED or provider.live is None:
            raise TransitionNotAllowed("identity provider", provider.status.value, "change", [])
        previous = provider.version
        changed = list(fields.connection_given())
        connection = None
        base = provider.staged if provider.staged is not None else provider.live
        if changed:
            settings = build_settings(base.settings.kind, fields, base=base.settings, properties=self._properties)
            if fields.client_secret is not None:
                field = (
                    SecretField.STAGED_CLIENT_SECRET
                    if provider.status is ProviderStatus.ON
                    else SecretField.CLIENT_SECRET
                )
                ends_on = (
                    fields.client_secret_ends_on if "client_secret_ends_on" in fields.given else base.secret.ends_on
                )
                secret = self._seal(principal, provider.id, fields.client_secret, field, ends_on, now)
            else:
                secret = base.secret
            if settings != base.settings or secret != base.secret:
                connection = Connection(settings, secret)
        if "client_secret_ends_on" in fields.given and fields.client_secret is None:
            provider.live = replace(
                provider.live, secret=replace(provider.live.secret, ends_on=fields.client_secret_ends_on)
            )
            if provider.staged is not None and provider.staged.secret.live_field:
                provider.staged = replace(provider.staged, secret=provider.live.secret)
            changed.append("client_secret_ends_on")
        if name_given:
            changed.insert(0, "name")
        outcome = provider.change(now=now, name=name if name_given else None, connection=connection)
        await self._providers.save(provider, previous)
        payload = {"changed": sorted(set(changed)), "staged": outcome.staged}
        await self._record(
            principal, [EntryDraft("identity_provider.changed", "identity_provider", provider.id, payload, texts)]
        )
        return await self._view(stored, now)

    async def enable(
        self, principal: Principal, provider_id: uuid.UUID, *, based_on: int | None, reason: str
    ) -> ProviderView:
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        texts = reason_text(principal, reason)
        stored = await self._locked(principal, provider_id)
        provider = stored.provider
        require_version(provider.version, based_on)
        previous = provider.version
        provider.turn_on(now)
        await self._providers.save(provider, previous)
        await self._record(
            principal, [EntryDraft("identity_provider.enabled", "identity_provider", provider.id, {}, texts)]
        )
        if self._windows is not None:
            # A window of 1 or 2 days brings every linked member within 2 days of their end at once.
            policy = await self._policies.get(principal.org_id)
            await self._windows.changed(principal.org_id, provider, stored.kind, {}, policy)
        return await self._view(stored, now)

    async def disable(
        self, principal: Principal, provider_id: uuid.UUID, *, based_on: int | None, reason: str
    ) -> ProviderView:
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        texts = reason_text(principal, reason)
        stored = await self._locked(principal, provider_id)
        provider = stored.provider
        require_version(provider.version, based_on)
        policy = await self._policies.get(principal.org_id) or DEFAULT_POLICY
        previous = provider.version
        provider.turn_off(required=policy.required)
        if provider.reseal_staged_secret:
            self._settle_secret(provider)
        await self._providers.save(provider, previous)
        await self._record(
            principal, [EntryDraft("identity_provider.disabled", "identity_provider", provider.id, {}, texts)]
        )
        return await self._view(stored, now)

    async def remove(
        self, principal: Principal, provider_id: uuid.UUID, *, based_on: int | None, reason: str
    ) -> ProviderView:
        """Only while off: wipes the secrets, keeps the record, its identities (unlinked) and its mappings; its open
        identity links are revoked."""
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        texts = reason_text(principal, reason)
        stored = await self._locked(principal, provider_id)
        provider = stored.provider
        require_version(provider.version, based_on)
        previous = provider.version
        provider.remove(now)
        events = await self._removal(principal.org_id, provider, texts)
        await self._providers.save(provider, previous)
        await self._record(principal, events)
        return await self._view(stored, now)

    async def turn_off_after_restore(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, *, remove: bool
    ) -> TurnedOffAfterRestore:
        """A provider turned off, or removed, after the moment a restore went back to, applied again by the system
        (``baton-server revocations reapply``, ADR 0037): as ``disable`` and ``remove`` do, with no reason text (the
        admin's went with the replaced database), journaled as ``system``. It never turns a provider on: one off or
        removed already answers ``ALREADY`` (``remove`` removes one that is off), one the organization requires stays
        on (``REQUIRED``), since lifting the requirement would open the deployment provider's sign-in again."""
        now = await self._clock.now()
        stored = await self._providers.lock(org_id, provider_id)
        if stored is None:
            return TurnedOffAfterRestore.ABSENT
        provider = stored.provider
        if provider.status is ProviderStatus.REMOVED or (provider.status is ProviderStatus.OFF and not remove):
            return TurnedOffAfterRestore.ALREADY
        previous = provider.version
        events: list[EntryDraft] = []
        if provider.status is ProviderStatus.ON:
            if (await self._policies.get(org_id) or DEFAULT_POLICY).required:
                return TurnedOffAfterRestore.REQUIRED
            provider.turn_off(required=False)
            if provider.reseal_staged_secret:
                self._settle_secret(provider)
            events.append(EntryDraft("identity_provider.disabled", "identity_provider", provider.id, {}))
        if remove:
            provider.remove(now)
            events += await self._removal(org_id, provider, ())
        await self._providers.save(provider, previous)
        await self._journal.record(org_id, ChainRef.organization(org_id), events, Attribution.system(org_id))
        return TurnedOffAfterRestore.APPLIED

    async def _removal(
        self, org_id: uuid.UUID, provider: IdentityProvider, texts: tuple[TextField, ...]
    ) -> list[EntryDraft]:
        """A removed provider's identities unlinked and open links revoked, and the entries that say so."""
        unlinked = await self._identities.unlink_for_provider(org_id, provider.id, UnlinkReason.PROVIDER_REMOVED)
        revoked = await self._links.revoke_for_provider(org_id, provider.id)
        events = [EntryDraft("identity_provider.removed", "identity_provider", provider.id, {}, texts)]
        events += [
            EntryDraft(
                "member.identity_unlinked",
                "member",
                identity.member_id,
                {
                    "identity": str(identity.id),
                    "provider": str(provider.id),
                    "reason": UnlinkReason.PROVIDER_REMOVED.value,
                },
            )
            for identity in unlinked
        ]
        events += [
            EntryDraft("identity_link.revoked", "identity_link", link_id, {"provider": str(provider.id)})
            for link_id in revoked
        ]
        return events

    # -- tests ---------------------------------------------------------------------------------------------------

    async def prepare_test(self, principal: Principal, provider_id: uuid.UUID) -> PreparedTest:
        """Read only: the rights, the limits, and the settings a test uses (the staged ones when there are some)."""
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        stored = await self._providers.get(principal.org_id, provider_id)
        if stored is None:
            raise NotFound("identity provider")
        provider = stored.provider
        if provider.status is ProviderStatus.REMOVED or provider.live is None:
            raise TransitionNotAllowed("identity provider", provider.status.value, "test", [])
        tested_version = provider.staged_version if provider.staged is not None else provider.version
        # The minute's limit first, so a test it refuses spends none of the hour's 10; it is kept per provider and
        # settings version, so the one test right after a change (a new secret, say) goes ahead at once (D392) and
        # still counts toward the hour.
        for key, limit, per in (
            (f"identity-provider-fetch:{provider.id}:{tested_version}", FETCHES_PER_MINUTE, _MINUTE),
            (f"identity-provider-tests:{principal.org_id}", TESTS_PER_HOUR, _HOUR),
        ):
            wait = await self._limiter.allow(key, limit=limit, per=per)
            if wait is not None:
                raise RateLimited(wait, detail="Too many provider tests; try again later.")
        if provider.staged is not None and provider.staged_version is not None:
            return PreparedTest(
                provider.id, SettingsUnderTest.STAGED, provider.staged_version, provider.staged.settings
            )
        return PreparedTest(provider.id, SettingsUnderTest.LIVE, provider.version, provider.live.settings)

    async def start_test(
        self, principal: Principal, prepared: PreparedTest, failure: ProviderStepFailed | None
    ) -> ProviderTestView:
        """Record the test: failed at its first failing step (journaled at once), or waiting for the admin's sign-in
        through the provider with a login attempt bound to it (``prompt=login``, ``max_age=0``)."""
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        if principal.member_id is None:
            raise Forbidden("A member tests a provider.")
        stored = await self._locked(principal, prepared.provider_id)
        test_id = uuid7()
        test = ProviderTest(
            org_id=principal.org_id,
            id=test_id,
            provider_id=prepared.provider_id,
            of=prepared.of,
            provider_version=prepared.version,
            started_by_member_id=principal.member_id,
        )
        await self._tests.add(test)
        url = None
        browser = None
        if failure is None:
            attempt = LoginAttempt.start(
                return_to=None,
                now=now,
                max_age_seconds=0,
                purpose=LoginPurpose.TEST,
                org_id=principal.org_id,
                provider_id=prepared.provider_id,
                member_id=principal.member_id,
                target_id=test_id,
            )
            url = self._client.authorization_url(
                prepared.provider_id,
                prepared.settings,
                redirect_uri=self._callback_uri,
                state=attempt.state,
                nonce=attempt.nonce,
                code_challenge=attempt.code_challenge,
                fresh=True,
            )
            if url is None:
                failure = ProviderStepFailed(
                    ProviderStep.DISCOVERY,
                    f"baton could not read {prepared.settings.kind.label}'s discovery document.",
                    refused_by=RefusedBy.DISCOVERY,
                    setting="issuer",
                )
            else:
                await self._attempts.put(attempt)
                browser = attempt.browser_secret
        if failure is not None:
            ended = await self._tests.finish(
                principal.org_id, test_id, state=ProviderTestState.FAILED, steps=_test_steps(failure)
            )
            test = ended or test
            await self._record(
                principal,
                [
                    EntryDraft(
                        "identity_provider.tested",
                        "identity_provider",
                        stored.provider.id,
                        {
                            "test": str(test_id),
                            "of": prepared.of.value,
                            "outcome": "failed",
                            "failed_step": failure.step.value,
                            "applied": False,
                        },
                    )
                ],
            )
            return ProviderTestView(test)
        added = await self._tests.get(principal.org_id, test_id)
        return ProviderTestView(added or test, url, browser)

    async def expire_tests(self, org_id: uuid.UUID) -> int:
        """In the organization's system unit (the hourly sign-in job): each test whose sign-in did not come back
        within ``TEST_LIFETIME`` of its start ends expired, journaled ``identity_provider.tested`` by the system; a
        test its callback ended meanwhile is left as the callback ended it. Answers how many expired."""
        before = await self._clock.now() - TEST_LIFETIME
        expired = 0
        for test in await self._tests.waiting_since(org_id, before, EXPIRED_PER_RUN):
            if await self._tests.finish(org_id, test.id, state=ProviderTestState.EXPIRED, steps=test.steps) is None:
                continue
            payload = {"test": str(test.id), "of": test.of.value, "outcome": "expired", "applied": False}
            entry = EntryDraft("identity_provider.tested", "identity_provider", test.provider_id, payload)
            await self._journal.record(org_id, ChainRef.organization(org_id), [entry], Attribution.system(org_id))
            expired += 1
        return expired

    async def get_test(self, principal: Principal, provider_id: uuid.UUID, test_id: uuid.UUID) -> ProviderTest:
        """The admin who started it only (404 for anyone else): its claims are that admin's personal data."""
        require_admin(principal)
        test = await self._tests.get(principal.org_id, test_id)
        if test is None or test.provider_id != provider_id or test.started_by_member_id != principal.member_id:
            raise NotFound("identity provider test")
        if principal.console_session_id is None:
            raise NotFound("identity provider test")
        return test

    # -- the sign-in policy --------------------------------------------------------------------------------------

    async def preview(self, principal: Principal, window_days: int) -> PolicyPreview:
        """``previewSignInPolicy`` (D347): by ADR 0051 decision 3's rule, the active members linked to the provider
        whom ``window_days`` would stop at once (deadline past) or warn at once (deadline within 2 days); zeros while
        the provider is off."""
        require_admin(principal)
        days = suspend_after_days(window_days)
        stored = await self._providers.current(principal.org_id)
        if stored is None or stored.provider.status is not ProviderStatus.ON:
            return PolicyPreview(days, 0, 0, ())
        provider = stored.provider
        policy = await self._policies.get(principal.org_id) or DEFAULT_POLICY
        now = await self._clock.now()
        times = await self._identities.provider_times(principal.org_id, provider.id)
        members = await self._members.get_many(principal.org_id, list(times))
        stopped: list[tuple[str, uuid.UUID]] = []
        warned = 0
        for member_id, member_times in times.items():
            member = members.get(member_id)
            if member is None or member.status is not MemberStatus.ACTIVE or member.kind is not MemberKind.PERSON:
                continue
            current = suspension(
                member_times,
                turned_on_at=provider.turned_on_at,
                required_since=policy.required_since,
                window_days=policy.suspend_after_days,
                service_account=False,
                now=now,
            )
            if current.suspended:
                continue
            would = suspension(
                member_times,
                turned_on_at=provider.turned_on_at,
                required_since=policy.required_since,
                window_days=days,
                service_account=False,
                now=now,
            )
            if would.suspended:
                stopped.append((member.display_name, member_id))
            elif would.ends_at is not None and would.ends_at - SUSPENSION_NOTICE <= now:
                warned += 1
        named = tuple(member_id for _, member_id in sorted(stopped, key=lambda item: (item[0], str(item[1]))))
        return PolicyPreview(days, len(stopped), warned, named[:PREVIEW_NAMED])

    async def put_policy(
        self,
        principal: Principal,
        *,
        based_on: int | None,
        required: bool,
        break_glass_admins: Sequence[uuid.UUID],
        window_days: int,
        reason: str,
    ) -> SignInPolicy:
        """``putSignInPolicy`` (R61.8, D298, D328). Requiring needs the provider on, 1 or 2 break-glass admins (active
        admins, each with an identity at the deployment provider) and the asking admin's console session to have come
        through the provider; ``required_since`` is set once when requiring starts and cleared when it stops."""
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        texts = reason_text(principal, reason)
        current = await self._policies.get(principal.org_id) or DEFAULT_POLICY
        require_version(current.version, based_on)
        days = suspend_after_days(window_days)
        admins = tuple(dict.fromkeys(break_glass_admins))
        if len(admins) != len(break_glass_admins) or len(admins) > 2:
            raise ValidationFailed(
                "Name 1 or 2 different break-glass admins.", errors=[("/break_glass_admins", "1 or 2, unique")]
            )
        named = await self._members.get_many(principal.org_id, admins)
        identities = await self._identities.of_members(principal.org_id, admins)
        for index, member_id in enumerate(admins):
            member = named.get(member_id)
            deployment = [identity for identity in identities.get(member_id, []) if identity.provider_id is None]
            if (
                member is None
                or not member.active
                or member.kind is not MemberKind.PERSON
                or member.org_role is not OrgRole.ADMIN
                or not deployment
            ):
                raise ValidationFailed(
                    "A break-glass admin is an active admin who signs in through the deployment provider.",
                    errors=[(f"/break_glass_admins/{index}", "not an active admin of the deployment provider")],
                )
        on = await self._providers.current(principal.org_id)
        before = (
            await self._windows.suspensions(principal.org_id, on.provider, current, now)
            if self._windows is not None and on is not None
            else {}
        )
        required_since = None
        if required:
            stored = on
            if stored is None or stored.provider.status is not ProviderStatus.ON:
                raise TransitionNotAllowed("sign-in policy", "not required", "require", ["turn the provider on"])
            if not admins:
                raise TransitionNotAllowed("sign-in policy", "not required", "require", ["name a break-glass admin"])
            if not current.required:
                session = (
                    await self._console_sessions.get(principal.org_id, principal.console_session_id)
                    if principal.console_session_id is not None
                    else None
                )
                if session is None or session.provider_id != stored.provider.id:
                    raise TransitionNotAllowed(
                        "sign-in policy", "not required", "require", ["sign in through the provider"]
                    )
            required_since = current.required_since if current.required else now
        policy = SignInPolicy(
            required=required,
            suspend_after_days=days,
            version=current.version + 1,
            required_since=required_since,
            break_glass_admins=admins,
        )
        await self._policies.save(principal.org_id, policy, current.version)
        payload: dict[str, Any] = {
            "required": required,
            "break_glass_admins": sorted(str(member_id) for member_id in admins),
            "suspend_after_days": days,
            "required_since": required_since,
        }
        await self._record(
            principal, [EntryDraft("org.sign_in_policy_changed", "org", principal.org_id, payload, texts)]
        )
        if self._windows is not None and on is not None:
            # A shorter window warns at once those it brings within 2 days of their end, and journals those it stops.
            await self._windows.changed(principal.org_id, on.provider, on.kind, before, policy)
        return await self._policies.get(principal.org_id) or policy

    # -- member identities ---------------------------------------------------------------------------------------

    async def member_identities(
        self, principal: Principal, member_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> tuple[Sequence[MemberIdentity], Mapping[uuid.UUID, StoredProvider]]:
        """``listMemberIdentities``: admins, and the member about themself (404 for anyone else); issuer and subject
        are personal data, shown only here. Answers the providers they name too."""
        if principal.org_role is not OrgRole.ADMIN and principal.member_id != member_id:
            raise NotFound("member")
        if await self._members.get(principal.org_id, member_id, moment=moment) is None:
            raise NotFound("member")
        found = await self._identities.of_member(principal.org_id, member_id, moment=moment)
        providers: dict[uuid.UUID, StoredProvider] = {}
        for identity in found:
            if identity.provider_id is not None and identity.provider_id not in providers:
                stored = await self._providers.get(principal.org_id, identity.provider_id, moment=moment)
                if stored is not None:
                    providers[identity.provider_id] = stored
        return found, providers

    async def unlink(self, principal: Principal, member_id: uuid.UUID, identity_id: uuid.UUID, *, reason: str) -> None:
        """``unlinkMemberIdentity``: the last linked identity of an active member stays (409), so nobody is left
        without a way to sign in by an admin's mistake."""
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        texts = reason_text(principal, reason)
        member = await self._members.lock(principal.org_id, member_id)
        identity = await self._identities.get(principal.org_id, identity_id)
        if member is None or identity is None or identity.member_id != member_id or not identity.linked:
            raise NotFound("member identity")
        linked = [item for item in await self._identities.of_member(principal.org_id, member_id) if item.linked]
        if member.active and len(linked) <= 1:
            raise TransitionNotAllowed("member identity", "linked", "unlink", ["link another identity first"])
        if await self._identities.unlink(principal.org_id, identity_id, UnlinkReason.ADMIN) is None:
            raise NotFound("member identity")
        payload: dict[str, Any] = {
            "identity": str(identity_id),
            "provider": str(identity.provider_id) if identity.provider_id is not None else None,
            "reason": UnlinkReason.ADMIN.value,
        }
        await self._record(principal, [EntryDraft("member.identity_unlinked", "member", member_id, payload, texts)])
