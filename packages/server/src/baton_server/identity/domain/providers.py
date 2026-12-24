"""Organization identity providers and the checks of their ID tokens (ADR 0049 decisions 1 to 3, D289, D290, D308,
D309).

An organization signs its people in through at most one provider of its own, of one of three kinds: Microsoft Entra
ID (one tenant), Google Workspace (one domain) or another OpenID Connect provider. The adapter verifies the ID
token's signature with that provider's own key set; ``check_sign_in`` then checks everything else against database
time and returns the ``CheckedIdentity`` the sign-in uses:

- for every kind: the issuer exactly, ``aud`` holding the client id exactly (``azp`` required with several audiences
  and equal to the client id when present), ``exp``, ``iat`` and ``nbf`` (when present) with 30 seconds of leeway,
  the login attempt's ``nonce`` in constant time, and an ``auth_time`` no more than 60 seconds ahead;
- per kind: the subject (Entra ``oid``, else ``sub``), the verified email (Entra ``xms_edov``, Google
  ``email_verified`` with ``hd``, ``oidc`` ``email_verified``) and the groups.

An organization's admin runs its provider and can make it assert anything (D308): ``CheckedIdentity`` therefore holds
no ``amr`` or ``acr``. ``second_factor`` reads them, for the deployment provider's break-glass sign-ins only.

A refusal is a ``ProviderRefusal``: baton's fixed words, the step that failed, the claim and the setting to check;
never a value or a text the provider sent.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import re
import secrets
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, cast

from pyfly.domain import ValueObject

from baton_server.shared.kernel.errors import Unauthorized, ValidationFailed
from baton_server.shared.kernel.text import sanitize_inline

ENTRA_AUTHORITY = "https://login.microsoftonline.com"
GOOGLE_ISSUER = "https://accounts.google.com"
# Entra's multi-tenant and consumer authorities, and the tenant of personal Microsoft accounts: never one tenant.
REFUSED_ENTRA_TENANTS = frozenset({"common", "organizations", "consumers", "9188040d-6c67-4c5b-b112-36a304b66dad"})
ID_TOKEN_LEEWAY = dt.timedelta(seconds=30)
AUTH_TIME_AHEAD = dt.timedelta(seconds=60)
FRESH_SIGN_IN = dt.timedelta(minutes=5)
MAX_GROUPS = 500
MAX_GROUP_VALUE = 200
MAX_SUBJECT = 255
MAX_EMAIL = 254
MAX_NAME = 200
_GROUPS_CLAIM = re.compile(r"^[A-Za-z0-9_.:/-]{1,100}$")
_WORKSPACE_DOMAIN = re.compile(
    r"^(?=.{3,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)


class ProviderKind(StrEnum):
    ENTRA_ID = "entra_id"
    GOOGLE_WORKSPACE = "google_workspace"
    OIDC = "oidc"

    @property
    def label(self) -> str:
        """The kind as the fixed words of a refusal name it."""
        return {
            ProviderKind.ENTRA_ID: "Microsoft Entra ID",
            ProviderKind.GOOGLE_WORKSPACE: "Google Workspace",
            ProviderKind.OIDC: "The identity provider",
        }[self]

    def word(self, name: str) -> str:
        """The provider in a notice's fixed words, as the console's Sign-in page names it: its kind ("Entra ID",
        "Google Workspace"), or ``name``, the one its admin gave another provider."""
        if self is ProviderKind.ENTRA_ID:
            return "Entra ID"
        if self is ProviderKind.GOOGLE_WORKSPACE:
            return "Google Workspace"
        return name

    def check(
        self,
        claims: Mapping[str, Any],
        *,
        settings: ProviderSettings,
        nonce: str,
        now: dt.datetime,
        fresh: bool = False,
    ) -> CheckedIdentity:
        """``check_sign_in`` for settings of this kind (a kind mismatch is a programming error)."""
        if settings.kind is not self:
            raise ValueError("the settings are of another kind")
        return check_sign_in(claims, settings=settings, nonce=nonce, now=now, fresh=fresh)


class GroupsFrom(StrEnum):
    """Where a provider's groups come from: Entra ``groups`` (object ids) or ``roles`` (app role values), an
    ``oidc`` claim, or none (Google Workspace sends no groups at sign-in)."""

    GROUPS = "groups"
    ROLES = "roles"
    CLAIM = "claim"
    NONE = "none"


class GroupsState(StrEnum):
    """What the ID token said about groups. Only ``present`` changes teams; ``overage`` (Entra's group limit) and
    ``missing`` (no claim from a provider that sends one) change nothing and ask for the admins' daily notice;
    ``not_sent`` is a provider set up to send none."""

    PRESENT = "present"
    OVERAGE = "overage"
    MISSING = "missing"
    NOT_SENT = "not_sent"


class CheckStep(StrEnum):
    """The test step a refusal names (``IdentityProviderTest.steps[].step``)."""

    ID_TOKEN = "id_token"  # noqa: S105 - the name of a test step, not a secret
    CLAIMS = "claims"


class RefusalReason(StrEnum):
    """``sign_in.refused``'s fixed reason words (ADR 0051 decision 1, ADR 0052 decision 3, D376): what baton refused,
    never what the provider said."""

    PROVIDER_ERROR = "provider_error"
    TOKEN_REQUEST = "token_request"  # noqa: S105 - a reason word, not a secret
    ISS_PARAMETER = "iss_parameter"
    SIGNATURE = "signature"
    ISSUER = "issuer"
    AUDIENCE = "audience"
    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"
    NONCE = "nonce"
    AUTH_TIME = "auth_time"
    TENANT = "tenant"
    TOKEN_VERSION = "token_version"  # noqa: S105 - a reason word, not a secret
    GUEST = "guest"
    HOSTED_DOMAIN = "hosted_domain"
    SECRET_ENDED = "secret_ended"  # noqa: S105 - a reason word, not a secret
    PROVIDER_REQUIRED = "provider_required"
    SECOND_FACTOR_REQUIRED = "second_factor_required"
    NOT_A_MEMBER = "not_a_member"
    MEMBER_INACTIVE = "member_inactive"
    IDENTITY_LINKED_ELSEWHERE = "identity_linked_elsewhere"
    EMAIL_OF_MEMBER = "email_of_member"
    SUBJECT = "subject"


_CLAIM_REASONS = {
    "iss": RefusalReason.ISSUER,
    "aud": RefusalReason.AUDIENCE,
    "azp": RefusalReason.AUDIENCE,
    "exp": RefusalReason.EXPIRED,
    "iat": RefusalReason.NOT_YET_VALID,
    "nbf": RefusalReason.NOT_YET_VALID,
    "nonce": RefusalReason.NONCE,
    "auth_time": RefusalReason.AUTH_TIME,
    "tid": RefusalReason.TENANT,
    "ver": RefusalReason.TOKEN_VERSION,
    "acct": RefusalReason.GUEST,
    "hd": RefusalReason.HOSTED_DOMAIN,
    "sub": RefusalReason.SUBJECT,
    "oid": RefusalReason.SUBJECT,
}


class ProviderRefusal(Unauthorized):
    """A sign-in the provider's ID token does not allow: fixed words, the step, the claim and the setting to check."""

    def __init__(self, message: str, *, step: CheckStep, claim: str, setting: str | None = None) -> None:
        super().__init__(message)
        self.step = step
        self.claim = claim
        self.setting = setting

    @property
    def reason(self) -> RefusalReason:
        """The reason word ``sign_in.refused`` journals for the claim that failed; ``signature`` for any other."""
        return _CLAIM_REASONS.get(self.claim, RefusalReason.SIGNATURE)


def entra_tenant(value: str) -> uuid.UUID:
    """An Entra directory (tenant) id: a GUID, never a multi-tenant or consumer authority (422 otherwise)."""
    cleaned = value.strip().lower()
    if cleaned in REFUSED_ENTRA_TENANTS:
        raise ValidationFailed(
            "Use your organization's own directory (tenant) id, not a multi-tenant or personal account authority.",
            errors=[("/tenant_id", "not a single tenant")],
        )
    try:
        tenant = uuid.UUID(cleaned)
    except ValueError:
        raise ValidationFailed("A directory (tenant) id is a GUID.", errors=[("/tenant_id", "format")]) from None
    if str(tenant) in REFUSED_ENTRA_TENANTS:
        raise ValidationFailed(
            "Use your organization's own directory (tenant) id, not a multi-tenant or personal account authority.",
            errors=[("/tenant_id", "not a single tenant")],
        )
    return tenant


def entra_issuer(tenant_id: uuid.UUID, *, emulated_authority: str | None = None) -> str:
    """The one issuer an Entra tenant's tokens carry; an emulated authority (dev and test only) stands in as
    ``<authority>/<tenant id>``, a Keycloak realm named after the tenant (ADR 0049 decision 15)."""
    if emulated_authority is not None:
        return f"{emulated_authority.rstrip('/')}/{tenant_id}"
    return f"{ENTRA_AUTHORITY}/{tenant_id}/v2.0"


def workspace_domain(value: str) -> str:
    """A Google Workspace domain as ``hd`` sends it: lowercase letters, digits, dashes and dots."""
    cleaned = value.strip().lower()
    if not _WORKSPACE_DOMAIN.fullmatch(cleaned):
        raise ValidationFailed(
            "A Workspace domain is a domain name such as acme.example.", errors=[("/workspace_domain", "format")]
        )
    return cleaned


def groups_claim(value: str | None) -> str:
    cleaned = (value or "groups").strip()
    if not _GROUPS_CLAIM.fullmatch(cleaned):
        raise ValidationFailed("A groups claim is a claim name such as groups.", errors=[("/groups_claim", "format")])
    return cleaned


@dataclass(frozen=True, slots=True)
class ProviderSettings(ValueObject):
    """The settings of a provider that reach it (its connection), without the secret, which only adapters see."""

    kind: ProviderKind
    issuer: str
    client_id: str
    tenant_id: uuid.UUID | None = None
    workspace_domain: str | None = None
    groups_from: GroupsFrom = GroupsFrom.NONE
    groups_claim: str | None = None
    emulated_authority: str | None = field(default=None, compare=False, repr=False)
    """Dev and test only: the authority standing in for Entra ID (``baton.identity.emulation.entra-authority``),
    under which an Entra tenant's one issuer is ``<authority>/<tenant id>``. Not part of the settings' value: it is
    the deployment's, passed in wherever settings are built (the API and the stored row alike)."""

    def __post_init__(self) -> None:
        if not 1 <= len(self.client_id) <= 200:
            raise ValidationFailed("A client id is 1 to 200 characters.", errors=[("/client_id", "length")])
        if (self.kind is ProviderKind.ENTRA_ID) != (self.tenant_id is not None):
            raise ValueError("an Entra provider and only it names a tenant")
        if self.tenant_id is not None and self.issuer != entra_issuer(
            self.tenant_id, emulated_authority=self.emulated_authority
        ):
            # Exactly the tenant's own issuer (or, with an emulated authority, its stand-in realm) may speak for the
            # tenant: an Entra provider built with any other issuer would fetch its keys from that issuer.
            raise ValueError("an Entra provider's issuer is its tenant's")
        if (self.kind is ProviderKind.GOOGLE_WORKSPACE) != (self.workspace_domain is not None):
            raise ValueError("a Google Workspace provider and only it names a domain")
        allowed = {
            ProviderKind.ENTRA_ID: {GroupsFrom.GROUPS, GroupsFrom.ROLES},
            ProviderKind.GOOGLE_WORKSPACE: {GroupsFrom.NONE},
            ProviderKind.OIDC: {GroupsFrom.CLAIM, GroupsFrom.NONE},
        }[self.kind]
        if self.groups_from not in allowed:
            raise ValidationFailed(
                "This kind of provider cannot send groups that way.", errors=[("/groups_from", "not for this kind")]
            )
        if (self.groups_from is GroupsFrom.CLAIM) != (self.groups_claim is not None):
            raise ValueError("a groups claim goes with groups_from claim only")

    @classmethod
    def entra(
        cls,
        *,
        tenant_id: str,
        client_id: str,
        groups_from: GroupsFrom = GroupsFrom.GROUPS,
        emulated_authority: str | None = None,
    ) -> ProviderSettings:
        tenant = entra_tenant(tenant_id)
        return cls(
            kind=ProviderKind.ENTRA_ID,
            issuer=entra_issuer(tenant, emulated_authority=emulated_authority),
            client_id=client_id,
            tenant_id=tenant,
            groups_from=groups_from,
            emulated_authority=emulated_authority,
        )

    @classmethod
    def google(cls, *, domain: str, client_id: str, emulated_issuer: str | None = None) -> ProviderSettings:
        return cls(
            kind=ProviderKind.GOOGLE_WORKSPACE,
            issuer=emulated_issuer or GOOGLE_ISSUER,
            client_id=client_id,
            workspace_domain=workspace_domain(domain),
        )

    @classmethod
    def oidc(cls, *, issuer: str, client_id: str, groups_claim_name: str | None = "groups") -> ProviderSettings:
        """An ``oidc`` provider; ``groups_claim_name`` None sends no groups. The issuer's scheme and host are the
        fetcher's to check (``adapters.oidc.fetcher``), since only it knows the profile's insecure issuers."""
        cleaned = issuer.strip()
        if not 9 <= len(cleaned) <= 500:
            raise ValidationFailed("An issuer is a URL of at most 500 characters.", errors=[("/issuer", "length")])
        name = groups_claim(groups_claim_name) if groups_claim_name is not None else None
        return cls(
            kind=ProviderKind.OIDC,
            issuer=cleaned,
            client_id=client_id,
            groups_from=GroupsFrom.CLAIM if name is not None else GroupsFrom.NONE,
            groups_claim=name,
        )


@dataclass(frozen=True, slots=True)
class CheckedIdentity(ValueObject):
    """A sign-in the checks accepted. ``subject`` is the kind's stable subject; ``auth_time`` is never later than the
    callback's database time; ``groups`` is None unless ``groups_state`` is ``present``. No ``amr`` or ``acr``."""

    kind: ProviderKind
    issuer: str
    subject: str
    email: str | None = field(repr=False)
    email_verified: bool
    name: str | None = field(repr=False)
    groups: tuple[str, ...] | None
    groups_state: GroupsState
    auth_time: dt.datetime | None
    pairwise_sub: str | None = field(default=None, repr=False)
    hosted_domain: str | None = None

    @property
    def verified_email(self) -> str | None:
        return self.email if self.email_verified else None

    @property
    def identity_key(self) -> bytes:
        return identity_key(self.issuer, self.subject)


def identity_key(issuer: str, subject: str) -> bytes:
    """``member_identities.subject_hash``: SHA-256 of the issuer, a 0x00 byte and the subject; an erasure replaces it
    with random bytes, in the identities and their history, so nothing recomputes it (D382)."""
    return hashlib.sha256(issuer.encode("utf-8") + b"\x00" + subject.encode("utf-8")).digest()


def _refuse(
    kind: ProviderKind, words: str, *, claim: str, setting: str | None = None, step: CheckStep = CheckStep.ID_TOKEN
) -> ProviderRefusal:
    return ProviderRefusal(f"{kind.label}: {words}", step=step, claim=claim, setting=setting)


def _instant(claims: Mapping[str, Any], name: str) -> dt.datetime | bool | None:
    """A NumericDate claim as a time; None when absent; False when present but not a usable number."""
    if name not in claims:
        return None
    value = claims[name]
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return False
    try:
        return dt.datetime.fromtimestamp(value, dt.UTC)
    except (OverflowError, OSError, ValueError):
        return False


def _text(value: object, maximum: int) -> str | None:
    return value if isinstance(value, str) and 1 <= len(value) <= maximum else None


def _strings(value: object) -> tuple[str, ...] | None:
    """A list of group values: None when it is not a list or holds more than ``MAX_GROUPS``; values that are not
    strings of 1 to 200 characters are left out (no mapping can name them)."""
    if not isinstance(value, list):
        return None
    items = cast("list[object]", value)
    if len(items) > MAX_GROUPS:
        return None
    kept: dict[str, None] = {}
    for item in items:
        if isinstance(item, str) and 1 <= len(item) <= MAX_GROUP_VALUE:
            kept[item] = None
    return tuple(kept)


def _check_common(
    claims: Mapping[str, Any], settings: ProviderSettings, *, nonce: str, now: dt.datetime, fresh: bool
) -> dt.datetime | None:
    """The checks of every kind (D309); answers the ``auth_time`` to keep (D308)."""
    kind = settings.kind
    if claims.get("iss") != settings.issuer:
        raise _refuse(kind, "the ID token names another issuer.", claim="iss", setting="issuer")
    audience = claims.get("aud")
    if isinstance(audience, str):
        audiences: tuple[str, ...] = (audience,)
    elif isinstance(audience, list) and all(isinstance(item, str) for item in cast("list[object]", audience)):
        audiences = tuple(cast("list[str]", audience))
    else:
        raise _refuse(kind, "the ID token is for another application.", claim="aud", setting="client_id")
    if settings.client_id not in audiences:
        raise _refuse(kind, "the ID token is for another application.", claim="aud", setting="client_id")
    azp = claims.get("azp")
    if (len(audiences) > 1 and azp is None) or (azp is not None and azp != settings.client_id):
        raise _refuse(kind, "the ID token was issued to another application.", claim="azp", setting="client_id")
    expires = _instant(claims, "exp")
    if not isinstance(expires, dt.datetime) or expires + ID_TOKEN_LEEWAY <= now:
        raise _refuse(kind, "the ID token has expired or names no end.", claim="exp")
    issued = _instant(claims, "iat")
    if not isinstance(issued, dt.datetime) or issued - ID_TOKEN_LEEWAY > now:
        raise _refuse(kind, "the ID token names no issue time or one in the future.", claim="iat")
    not_before = _instant(claims, "nbf")
    if not_before is False or (isinstance(not_before, dt.datetime) and not_before - ID_TOKEN_LEEWAY > now):
        raise _refuse(kind, "the ID token is not valid yet.", claim="nbf")
    presented = claims.get("nonce")
    if not isinstance(presented, str) or not presented.isascii() or not nonce.isascii():
        raise _refuse(kind, "the ID token does not belong to this sign-in.", claim="nonce")
    if not secrets.compare_digest(presented, nonce):
        raise _refuse(kind, "the ID token does not belong to this sign-in.", claim="nonce")
    auth_time = _instant(claims, "auth_time")
    if auth_time is False or (isinstance(auth_time, dt.datetime) and auth_time - AUTH_TIME_AHEAD > now):
        raise _refuse(kind, "the ID token names a sign-in time in the future.", claim="auth_time")
    kept = min(auth_time, now) if isinstance(auth_time, dt.datetime) else None
    if fresh:
        if kept is None and kind is ProviderKind.GOOGLE_WORKSPACE:
            # Google sends auth_time only when asked and enabled: the fresh sign-in is the callback's time
            # (ADR 0049 decision 11, an accepted risk).
            return now
        if kept is None or now - kept > FRESH_SIGN_IN:
            raise _refuse(
                kind,
                "the ID token shows no sign-in in the last 5 minutes.",
                claim="auth_time",
                setting="optional claim auth_time",
            )
    return kept


def _entra(claims: Mapping[str, Any], settings: ProviderSettings, auth_time: dt.datetime | None) -> CheckedIdentity:
    kind = settings.kind
    tid = claims.get("tid")
    try:
        tenant = uuid.UUID(tid) if isinstance(tid, str) else None
    except ValueError:
        tenant = None
    if tenant is None or tenant != settings.tenant_id or str(tenant) in REFUSED_ENTRA_TENANTS:
        raise _refuse(
            kind, "the ID token is from another tenant.", claim="tid", setting="tenant_id", step=CheckStep.CLAIMS
        )
    if claims.get("ver") != "2.0":
        raise _refuse(
            kind,
            "the ID token is not a v2.0 token.",
            claim="ver",
            setting="accessTokenAcceptedVersion",
            step=CheckStep.CLAIMS,
        )
    acct = claims.get("acct")
    if isinstance(acct, bool) or acct != 0:
        # 1 is a guest of the tenant; a missing acct cannot tell a guest from a member, so it is refused too.
        words = (
            "guests of the tenant cannot sign in."
            if acct == 1
            else "the ID token does not say whether this is a guest."
        )
        raise _refuse(kind, words, claim="acct", setting="optional claim acct", step=CheckStep.CLAIMS)
    oid = claims.get("oid")
    try:
        subject = str(uuid.UUID(oid)) if isinstance(oid, str) else None
    except ValueError:
        subject = None
    if subject is None:
        raise _refuse(kind, "the ID token names no object id.", claim="oid", step=CheckStep.CLAIMS)
    email = _text(claims.get("email"), MAX_EMAIL)
    if settings.groups_from is GroupsFrom.GROUPS:
        names = claims.get("_claim_names")
        overage = "hasgroups" in claims or (isinstance(names, dict) and "groups" in cast("dict[str, object]", names))
        groups, state = _groups(claims.get("groups") if not overage else None, overage=overage)
    else:
        groups, state = _groups(claims.get("roles"), overage=False)
    return CheckedIdentity(
        kind=kind,
        issuer=settings.issuer,
        subject=subject,
        email=email,
        email_verified=email is not None and claims.get("xms_edov") is True,
        name=_text(claims.get("name"), MAX_NAME),
        groups=groups,
        groups_state=state,
        auth_time=auth_time,
        pairwise_sub=_text(claims.get("sub"), MAX_SUBJECT),
    )


def _groups(value: object, *, overage: bool) -> tuple[tuple[str, ...] | None, GroupsState]:
    if overage:
        return None, GroupsState.OVERAGE
    if value is None:
        return None, GroupsState.MISSING
    found = _strings(value)
    if found is None:
        return None, GroupsState.OVERAGE if isinstance(value, list) else GroupsState.MISSING
    return found, GroupsState.PRESENT


def _google(claims: Mapping[str, Any], settings: ProviderSettings, auth_time: dt.datetime | None) -> CheckedIdentity:
    kind = settings.kind
    hosted = claims.get("hd")
    if not isinstance(hosted, str) or hosted != settings.workspace_domain:
        raise _refuse(
            kind,
            "the account is not in the Workspace domain.",
            claim="hd",
            setting="workspace_domain",
            step=CheckStep.CLAIMS,
        )
    subject = _text(claims.get("sub"), MAX_SUBJECT)
    if subject is None:
        raise _refuse(kind, "the ID token names no subject.", claim="sub", step=CheckStep.CLAIMS)
    email = _text(claims.get("email"), MAX_EMAIL)
    return CheckedIdentity(
        kind=kind,
        issuer=settings.issuer,
        subject=subject,
        email=email,
        email_verified=email is not None and claims.get("email_verified") is True,
        name=_text(claims.get("name"), MAX_NAME),
        groups=None,
        groups_state=GroupsState.NOT_SENT,
        auth_time=auth_time,
        hosted_domain=hosted,
    )


def _oidc(claims: Mapping[str, Any], settings: ProviderSettings, auth_time: dt.datetime | None) -> CheckedIdentity:
    kind = settings.kind
    subject = _text(claims.get("sub"), MAX_SUBJECT)
    if subject is None:
        raise _refuse(kind, "the ID token names no subject.", claim="sub", step=CheckStep.CLAIMS)
    email = _text(claims.get("email"), MAX_EMAIL)
    if settings.groups_claim is not None:
        groups, state = _groups(claims.get(settings.groups_claim), overage=False)
    else:
        groups, state = None, GroupsState.NOT_SENT
    return CheckedIdentity(
        kind=kind,
        issuer=settings.issuer,
        subject=subject,
        email=email,
        email_verified=email is not None and claims.get("email_verified") is True,
        name=_text(claims.get("name"), MAX_NAME),
        groups=groups,
        groups_state=state,
        auth_time=auth_time,
    )


def check_sign_in(
    claims: Mapping[str, Any],
    *,
    settings: ProviderSettings,
    nonce: str,
    now: dt.datetime,
    fresh: bool = False,
) -> CheckedIdentity:
    """The checks of an ID token whose signature the adapter verified with the provider's own key set, against
    database time ``now``; ``fresh`` (a step-up or a test, ``max_age=0``) needs a sign-in within 5 minutes."""
    auth_time = _check_common(claims, settings, nonce=nonce, now=now, fresh=fresh)
    if settings.kind is ProviderKind.ENTRA_ID:
        return _entra(claims, settings, auth_time)
    if settings.kind is ProviderKind.GOOGLE_WORKSPACE:
        return _google(claims, settings, auth_time)
    return _oidc(claims, settings, auth_time)


def second_factor(claims: Mapping[str, Any], *, amr_values: Sequence[str], acr_values: Sequence[str]) -> bool:
    """Whether a deployment provider's ID token shows a second factor (decision 9): ``amr`` holds one of
    ``amr_values`` (RFC 8176), or ``acr`` equals one of ``acr_values``. Never call it for an organization's
    provider, whose admin can make it assert anything (D308)."""
    amr = claims.get("amr")
    if isinstance(amr, list) and any(
        isinstance(value, str) and value in amr_values for value in cast("list[object]", amr)
    ):
        return True
    acr = claims.get("acr")
    return isinstance(acr, str) and acr in acr_values


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def day_words(day: dt.date) -> str:
    """A day as the console writes one in a sentence, with its year: "Mar 1, 2027"; never the locale's."""
    return f"{_MONTHS[day.month - 1]} {day.day}, {day.year}"


class SecretNotice:
    """The client secret's notices to an organization's admins, on the Sign-in page and in their inbox (R61.2,
    AC-374): "Acme's Entra ID secret ends Mar 1, 2027. Sign-in through Entra ID stops then." The organization's and
    the provider's names pass through ``sanitize_inline``."""

    def __init__(self, organization: str, kind: ProviderKind, name: str) -> None:
        self._word = sanitize_inline(kind.word(name))
        self._whose = f"{sanitize_inline(organization)}'s {self._word} secret"

    def ending(self, ends_on: dt.date) -> str:
        """From 30 days before the end date."""
        return f"{self._whose} ends {day_words(ends_on)}. Sign-in through {self._word} stops then."

    def ends_today(self) -> str:
        """On the end date, the last day the secret works."""
        return f"{self._whose} ends today. Sign-in through {self._word} stops tomorrow until an admin enters a new one."

    def ended(self, ends_on: dt.date) -> str:
        """After the end date."""
        return (
            f"{self._whose} ended {day_words(ends_on)}. Sign-in through {self._word} stops until an admin enters a "
            "new one."
        )
