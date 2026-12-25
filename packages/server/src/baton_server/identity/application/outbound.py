"""Outbound ports of the identity context: the OIDC provider, the authorization server's client directory, session
revocation and registered clients, the execution session behind a console sign-in, the rate limits of the device flow
and the client network of a request. The provider and the authorization server ports are implemented in
``identity.adapters.oidc``; the console session starter and reader are execution's ``SessionService``; the limiter is
``identity.application.limits``."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from baton_server.identity.domain.console import IdTokenClaims, LoginAttempt
from baton_server.identity.domain.providers import ProviderSettings, RefusalReason
from baton_server.identity.domain.sign_in_policy import SealedSecret, SecretField


class OidcProvider(Protocol):
    async def authorization_url(self, attempt: LoginAttempt, *, redirect_uri: str) -> str:
        """The provider's authorization endpoint with ``state``, ``nonce``, PKCE S256, and ``max_age`` with
        ``prompt=login`` for a step-up sign-in."""
        ...

    async def exchange(self, code: str, *, code_verifier: str, redirect_uri: str) -> IdTokenClaims:
        """Redeem the code (confidential client) and return the ID token's claims after its signature is verified.

        ``iss``, ``aud``, ``azp``, ``exp``, ``nonce`` and ``auth_time`` are checked by the caller
        (``check_id_token``). Raises ``Unauthorized`` when the provider refuses or answers something unusable.
        """
        ...

    @property
    def issuer(self) -> str: ...

    @property
    def client_id(self) -> str: ...


class ConnectorClientDirectory(Protocol):
    async def redirect_uris(self, client_id: str) -> tuple[str, ...] | None:
        """The redirect URIs the authorization server holds for a client registered at it (the vendor of a dynamically
        registered connector), or None when it knows no such client or no directory is configured."""
        ...


class RevocationOutcome(StrEnum):
    """What the authorization server did when baton asked it to end a person's sign-ins for one client."""

    REVOKED = "revoked"
    NOTHING_TO_REVOKE = "nothing_to_revoke"
    """The realm user of the member holds no consent and no session for the client."""
    NO_ACCOUNT = "no_account"
    """The realm holds no user for the member, so nothing could be revoked and nothing is known to be gone."""
    NOT_CONFIGURED = "not_configured"


class AuthorizationServerRefusal(Exception):  # noqa: N818 - a refusal, not a programming error
    """The authorization server refused a request for good (a role baton's admin client lacks, an id it does not
    take): asking again changes nothing. A refusal that may pass on its own raises ``Unavailable`` instead."""


class ConnectorSessionRevoker(Protocol):
    async def revoke_offline_sessions(self, member_id: uuid.UUID, client_id: str) -> RevocationOutcome:
        """Revoke the consent and every offline and online session the member's realm user holds for ``client_id``,
        so the client's refresh tokens stop working (C-SE-04). The realm user is the one the broker's first sign-in
        made for the member (its username and its ``baton_member`` attribute are the member's ``mbr_`` id), never
        one found by the member's subject at the console's provider. ``NOTHING_TO_REVOKE`` when that user holds
        nothing for the client, ``NO_ACCOUNT`` when the realm holds no user for the member. Raises ``Unavailable``
        when the authorization server cannot be reached or asks to come back, and ``AuthorizationServerRefusal`` when
        it refuses for good."""
        ...


@dataclass(frozen=True, slots=True)
class RegisteredClient:
    """A client a connector registered at the authorization server through anonymous dynamic registration.

    ``key`` is the authorization server's own id of the client; ``unused_since`` the moment baton's cleanup first
    found it unused and has not seen it used since (None while it is in use or not looked at yet)."""

    key: str
    client_id: str
    redirect_uris: tuple[str, ...]
    unused_since: dt.datetime | None


@dataclass(frozen=True, slots=True)
class RealmClients:
    """Every client of the realm counted (the registration cap counts them all), and the registered ones."""

    total: int
    cap: int
    registered: tuple[RegisteredClient, ...]


class RegisteredClients(Protocol):
    async def inventory(self) -> RealmClients | None:
        """The realm's clients, or None when no authorization server admin client is configured."""
        ...

    async def has_sessions(self, client: RegisteredClient) -> bool:
        """Whether anyone holds an online or offline session of the client (signed in through it and not ended)."""
        ...

    async def mark_unused(self, client: RegisteredClient, since: dt.datetime) -> None: ...

    async def mark_used(self, client: RegisteredClient) -> None: ...

    async def delete(self, client: RegisteredClient) -> None:
        """Delete the client and with it every session and token issued to it; an unknown client is no error."""
        ...


class ConsoleSessionStarter(Protocol):
    async def start_console_session(self, org_id: uuid.UUID, member_id: uuid.UUID) -> uuid.UUID:
        """The execution session behind a console sign-in (agent ``direct``, device web console), in the open unit."""
        ...

    async def end_console_session(self, org_id: uuid.UUID, session_id: uuid.UUID, *, replaced: bool = False) -> None:
        """Sign-out ends the execution session behind the console sign-in, end reason ``console_logout``, in the open
        unit; a step-up sign-in that replaces the console session (``replaced``) ends it ``console_replaced``. A
        session that ended already, or is gone, is left as it is."""
        ...


class ConsoleSessionReader(Protocol):
    async def console_session_ref(self, org_id: uuid.UUID, session_id: uuid.UUID) -> Mapping[str, Any] | None:
        """The contract's ``SessionRef`` of the execution session getMe names (a console sign-in's, or a session
        token's), in the state it is in now, read in the open unit; None when it is gone."""
        ...


class RateLimiter(Protocol):
    async def allow(self, key: str, *, limit: int, per: dt.timedelta) -> int | None:
        """None when the call may go ahead; otherwise the seconds until it may (answered as 429 ``Retry-After``)."""
        ...


@dataclass(frozen=True, slots=True)
class ClientNetwork:
    """Where a request came from, as the console approval page shows it (C-BE-05, C-BE-06)."""

    address: str | None
    network: str | None
    country: str | None


# -- organization sign-in (ADR 0049) ---------------------------------------------------------------------------------


class ProviderStep(StrEnum):
    """A step of a provider sign-in or test as ``IdentityProviderTest.steps[].step`` names it."""

    DISCOVERY = "discovery"
    KEYS = "keys"
    SIGN_IN = "sign_in"
    TOKEN = "token"  # noqa: S105 - the name of a step, not a secret
    ID_TOKEN = "id_token"  # noqa: S105 - the name of a step, not a secret
    CLAIMS = "claims"


class RefusedBy(StrEnum):
    """What refused a provider call, in ``sign_in.refused``'s fixed words (ADR 0051 decision 1)."""

    PROVIDER_ERROR = "provider_error"
    TOKEN_REQUEST = "token_request"  # noqa: S105 - a reason word, not a secret
    ISS_PARAMETER = "iss_parameter"
    SIGNATURE = "signature"
    DISCOVERY = "discovery"
    """The discovery document or the key set could not be read: a test step, never a sign-in reason."""


class ProviderStepFailed(Exception):  # noqa: N818 - a refusal a test reports and a sign-in journals
    """A provider call that did not get as far as checked claims: the step, baton's fixed words, the setting to
    check and at most the provider's short error code (through ``sanitize_inline()``), never its text."""

    def __init__(
        self,
        step: ProviderStep,
        message: str,
        *,
        refused_by: RefusedBy,
        setting: str | None = None,
        provider_code: str | None = None,
        reason: RefusalReason | None = None,
    ) -> None:
        super().__init__(message)
        self.step = step
        self.message = message
        self.refused_by = refused_by
        self.setting = setting
        self.provider_code = provider_code
        self._reason = reason

    @property
    def reason(self) -> RefusalReason:
        """The word ``sign_in.refused`` journals: the one the check named (an ID token's ``issuer``, ``audience``,
        ``expired`` or ``not_yet_valid`` its signature check found), else what refused the call. A discovery
        document or key set that could not be read at a sign-in is a failed token request."""
        if self._reason is not None:
            return self._reason
        return _REFUSED_BY_REASON[self.refused_by]


_REFUSED_BY_REASON = {
    RefusedBy.PROVIDER_ERROR: RefusalReason.PROVIDER_ERROR,
    RefusedBy.TOKEN_REQUEST: RefusalReason.TOKEN_REQUEST,
    RefusedBy.ISS_PARAMETER: RefusalReason.ISS_PARAMETER,
    RefusedBy.SIGNATURE: RefusalReason.SIGNATURE,
    RefusedBy.DISCOVERY: RefusalReason.TOKEN_REQUEST,
}


class OrganizationProviderClient(Protocol):
    """An organization's provider, reached through the bounded fetcher under its own breaker (ADR 0049 decisions 2,
    7, 12). Metadata and the key set validator are kept per provider and settings, so the key set is fetched at
    most once a minute per provider (EP-28)."""

    async def prepare(self, provider_id: uuid.UUID, settings: ProviderSettings) -> None:
        """Read the discovery document and the key set (network, outside any unit); raises ``ProviderStepFailed``
        at ``discovery`` or ``keys``."""
        ...

    def authorization_url(
        self,
        provider_id: uuid.UUID,
        settings: ProviderSettings,
        *,
        redirect_uri: str,
        state: str,
        nonce: str,
        code_challenge: str,
        login_hint: str | None = None,
        fresh: bool = False,
    ) -> str | None:
        """The authorization request from prepared metadata, without a network call; None when the provider was not
        prepared (or its metadata aged out), so the caller prepares it first."""
        ...

    async def sign_in(
        self,
        provider_id: uuid.UUID,
        settings: ProviderSettings,
        *,
        client_secret: str,
        code: str,
        code_verifier: str,
        redirect_uri: str,
        iss: str | None,
    ) -> Mapping[str, Any]:
        """RFC 9207 ``iss`` (required when the provider advertises it, compared exactly when sent), the code
        exchange (never retried) and the ID token's signature, ``iss``, ``aud`` and ``exp`` with this provider's own
        key set; answers the claims for ``check_sign_in``. Raises ``ProviderStepFailed`` otherwise."""
        ...


class SecretSealer(Protocol):
    """The secret store of provider client secrets (``adapters.secrets``): AES-256-GCM, bound to the row and field."""

    def seal(
        self,
        plaintext: str,
        *,
        org_id: uuid.UUID,
        provider_id: uuid.UUID,
        field: SecretField,
        ends_on: dt.date | None,
        now: dt.datetime,
    ) -> SealedSecret: ...

    def open(self, sealed: SealedSecret, *, org_id: uuid.UUID, provider_id: uuid.UUID) -> str: ...

    def reseal(
        self,
        sealed: SealedSecret,
        *,
        org_id: uuid.UUID,
        provider_id: uuid.UUID,
        to_field: SecretField | None = None,
    ) -> SealedSecret: ...

    @property
    def active_key(self) -> str | None:
        """The key new secrets are sealed under; None without a key ring."""
        ...

    def needs_rotation(self, sealed: SealedSecret) -> bool:
        """The secret names a key other than the active one, so ``reseal`` would seal it again."""
        ...


class TxtLookup(Protocol):
    async def txt(self, name: str) -> tuple[str, ...] | None:
        """The TXT strings published at ``name`` (empty when none); None when no resolver answered."""
        ...


class DomainNames(Protocol):
    """The form verified domains are kept and compared in, and their TXT challenge (``identity.adapters.dns``)."""

    def claimable(self, typed: str) -> str:
        """The kept form of a domain an admin claims (NFC, then a lowercase IDNA A-label): ``ValidationFailed`` at
        ``/domain`` when it is no domain name, or a public suffix itself rather than a name registrable under one."""
        ...

    def new_challenge(self) -> str:
        """A fresh challenge token, about 256 random bits."""
        ...

    def record(self, domain: str, challenge: str) -> tuple[str, str]:
        """The TXT record to publish: its name and its value."""
        ...

    def found(self, records: tuple[str, ...], challenge: str) -> bool:
        """Whether one of the TXT strings looked up is exactly the challenge's value."""
        ...
