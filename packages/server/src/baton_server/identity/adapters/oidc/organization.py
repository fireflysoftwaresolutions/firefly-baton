"""The client of organizations' own providers (ADR 0049 decisions 2, 7, 11 and 12; EP-28, TM-30).

Every call reaches the provider through ``BoundedFetcher`` (the SSRF rules, the profile's insecure and private
hosts) under that provider's own breaker and bulkhead. What discovery read is kept per provider id and settings:

- the metadata for 10 minutes, so an authorization request is built without a network call;
- one key set validator per provider id and settings, so pyfly's ``jwks_min_refresh_seconds`` (60) holds across
  sign-ins: the key set of one provider is fetched at most once a minute however many people sign in.

Changed settings (a staged change, another issuer) are another entry, so a test of staged settings never verifies
with the live settings' keys. At most ``MAX_ENTRIES`` entries are kept, the least recently used dropped first.
"""

from __future__ import annotations

import json
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pyfly.container import component
from pyfly.security.oauth2 import JWKSTokenValidator

from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.oidc.discovery import (
    MAX_BYTES,
    MAX_KEYS,
    TIMEOUT_SECONDS,
    DiscoveryRefusal,
    ProviderMetadata,
    authorization_url,
    discover,
    exchange,
    provider_validator,
    verified_claims,
)
from baton_server.identity.adapters.oidc.discovery import ProviderStep as AdapterStep
from baton_server.identity.adapters.oidc.fetcher import BoundedFetcher, FetchRefused
from baton_server.identity.adapters.oidc.outbound import OutboundCalls
from baton_server.identity.application.outbound import (
    OrganizationProviderClient,
    ProviderStep,
    ProviderStepFailed,
    RefusedBy,
)
from baton_server.identity.domain.providers import ProviderSettings

METADATA_SECONDS = 600.0
MAX_ENTRIES = 1000
_STEPS = {
    AdapterStep.DISCOVERY: (ProviderStep.DISCOVERY, RefusedBy.DISCOVERY),
    AdapterStep.KEYS: (ProviderStep.KEYS, RefusedBy.SIGNATURE),
    AdapterStep.TOKEN: (ProviderStep.TOKEN, RefusedBy.TOKEN_REQUEST),
}


def _failed(refusal: DiscoveryRefusal) -> ProviderStepFailed:
    step, refused_by = _STEPS[refusal.step]
    return ProviderStepFailed(
        step,
        refusal.message,
        refused_by=refused_by,
        setting=refusal.setting,
        provider_code=refusal.provider_code,
        reason=refusal.reason,
    )


@dataclass(slots=True)
class _Entry:
    metadata: ProviderMetadata
    validator: JWKSTokenValidator
    read_at: float


class OrganizationProviders(OrganizationProviderClient):
    def __init__(
        self,
        fetcher: BoundedFetcher,
        outbound: OutboundCalls,
        *,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetcher = fetcher
        self._outbound = outbound
        self._monotonic = monotonic
        self._entries: OrderedDict[tuple[uuid.UUID, ProviderSettings], _Entry] = OrderedDict()

    def _fresh(self, key: tuple[uuid.UUID, ProviderSettings]) -> _Entry | None:
        entry = self._entries.get(key)
        if entry is None or self._monotonic() - entry.read_at > METADATA_SECONDS:
            return None
        self._entries.move_to_end(key)
        return entry

    def _keep(self, key: tuple[uuid.UUID, ProviderSettings], entry: _Entry) -> None:
        self._entries[key] = entry
        self._entries.move_to_end(key)
        while len(self._entries) > MAX_ENTRIES:
            self._entries.popitem(last=False)

    async def _entry(self, provider_id: uuid.UUID, settings: ProviderSettings) -> _Entry:
        key = (provider_id, settings)
        found = self._fresh(key)
        if found is not None:
            return found
        outbound = self._outbound.for_provider(provider_id)
        try:
            metadata = await discover(settings, fetcher=self._fetcher, outbound=outbound)
        except DiscoveryRefusal as refusal:
            raise _failed(refusal) from None
        previous = self._entries.get(key)
        validator = (
            previous.validator
            if previous is not None and previous.metadata == metadata
            else provider_validator(metadata, settings, fetcher=self._fetcher, outbound=outbound)
        )
        entry = _Entry(metadata, validator, self._monotonic())
        self._keep(key, entry)
        return entry

    async def prepare(self, provider_id: uuid.UUID, settings: ProviderSettings) -> None:
        """Discovery, then one read of the key set: a JSON object with 1 to 20 keys (the validator reads it again
        when it first verifies a token, at most once a minute)."""
        entry = await self._entry(provider_id, settings)
        refusal = ProviderStepFailed(
            ProviderStep.KEYS,
            f"baton could not read {settings.kind.label}'s key set.",
            refused_by=RefusedBy.DISCOVERY,
            setting="issuer",
        )
        uri = entry.metadata.jwks_uri
        try:
            raw = await self._outbound.for_provider(provider_id).call(
                lambda: self._fetcher.get_bytes(uri, timeout=TIMEOUT_SECONDS, max_bytes=MAX_BYTES), idempotent=True
            )
            document = json.loads(raw)
        except (FetchRefused, ValueError, UnicodeDecodeError):
            raise refusal from None
        keys = document.get("keys") if isinstance(document, dict) else None
        if not isinstance(keys, list) or not 1 <= len(keys) <= MAX_KEYS:
            raise refusal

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
        entry = self._fresh((provider_id, settings))
        if entry is None:
            return None
        return authorization_url(
            entry.metadata,
            settings,
            redirect_uri=redirect_uri,
            state=state,
            nonce=nonce,
            code_challenge=code_challenge,
            login_hint=login_hint,
            fresh=fresh,
        )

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
        entry = await self._entry(provider_id, settings)
        metadata = entry.metadata
        if (iss is not None and iss != metadata.issuer) or (iss is None and metadata.iss_parameter):
            raise ProviderStepFailed(
                ProviderStep.SIGN_IN,
                f"{settings.kind.label}'s answer names another issuer, or none where it promises one.",
                refused_by=RefusedBy.ISS_PARAMETER,
                setting="issuer",
            )
        try:
            id_token = await exchange(
                metadata,
                settings,
                client_secret=client_secret,
                code=code,
                code_verifier=code_verifier,
                redirect_uri=redirect_uri,
                fetcher=self._fetcher,
                outbound=self._outbound.for_provider(provider_id),
            )
            return await verified_claims(entry.validator, id_token, settings=settings)
        except DiscoveryRefusal as refusal:
            raise _failed(refusal) from None


@component
class ConfiguredOrganizationProviders(OrganizationProviders):
    """The client with the profile's private and insecure issuer hosts."""

    def __init__(self, properties: BatonProperties, outbound: OutboundCalls) -> None:
        identity = properties.identity
        super().__init__(
            BoundedFetcher(private_hosts=identity.private_issuers, insecure_hosts=identity.emulation.insecure_issuers),
            outbound,
        )
