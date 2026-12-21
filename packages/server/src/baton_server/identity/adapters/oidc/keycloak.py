"""The Keycloak realm's client directory: the redirect URIs of a dynamically registered connector client (contracts/
mcp-auth.md "Client registration per host"; C-SE-01).

A client that claude.ai or ChatGPT registered through anonymous dynamic registration has a random id; its redirect
URIs, which the Trusted Hosts policy limited to the vendor's hosts, say which vendor it is. baton reads them once per
client, when the member's connector device is created, through Keycloak's admin API with its own confidential client
``baton-resource``, whose service account holds only the realm-management role ``view-clients``.

``baton.keycloak.*``: ``base-url`` (Keycloak's internal address, where the admin API answers), ``realm``,
``client-id`` and ``client-secret``. Unset, no directory is configured: every dynamically registered client is
unknown and refused, and the pre-registered clients still work. Every call is bounded (HTTPS, or HTTP to a loopback
host; no redirects; 5 seconds; 64 KiB) and its answer cached: an hour for a found client, a minute for none.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, Self, cast
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr, field_validator, model_validator
from pyfly.container import component
from pyfly.core import config_properties

from baton_server.identity.adapters.oidc.provider import checked_endpoint
from baton_server.identity.application.outbound import ConnectorClientDirectory
from baton_server.shared.kernel.errors import Unavailable

TIMEOUT_SECONDS = 5.0
MAX_BYTES = 64 * 1024
FOUND_SECONDS = 3600.0
MISSING_SECONDS = 60.0
MAX_CLIENTS = 5000
MAX_REDIRECT_URIS = 20
_CLIENT_ID = re.compile(r"^[A-Za-z0-9._:-]{1,200}$")
_REALM = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


@component
@config_properties("baton.keycloak")
class KeycloakProperties(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    base_url: str | None = None
    realm: str | None = None
    client_id: str | None = None
    client_secret: SecretStr | None = None

    @field_validator("base_url", "realm", "client_id", "client_secret", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _all_or_none(self) -> Self:
        given = (self.base_url, self.realm, self.client_id, self.client_secret)
        if any(value is not None for value in given) and not all(value is not None for value in given):
            raise ValueError("baton.keycloak needs base-url, realm, client-id and client-secret together")
        if self.base_url is not None:
            checked_endpoint(self.base_url, "baton.keycloak.base-url")
        if self.realm is not None and not _REALM.fullmatch(self.realm):
            raise ValueError("baton.keycloak.realm is a realm name")
        return self

    @property
    def configured(self) -> bool:
        return self.base_url is not None


@component
class KeycloakClientDirectory(ConnectorClientDirectory):
    def __init__(self, properties: KeycloakProperties, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._properties = properties
        self._monotonic = monotonic
        self._known: OrderedDict[str, tuple[tuple[str, ...] | None, float]] = OrderedDict()
        self._token: tuple[str, float] | None = None
        self._lock = asyncio.Lock()

    async def redirect_uris(self, client_id: str) -> tuple[str, ...] | None:
        if not self._properties.configured or not _CLIENT_ID.fullmatch(client_id):
            return None
        cached = self._known.get(client_id)
        if cached is not None and self._monotonic() < cached[1]:
            return cached[0]
        found = await self._look_up(client_id)
        lifetime = FOUND_SECONDS if found is not None else MISSING_SECONDS
        self._known[client_id] = (found, self._monotonic() + lifetime)
        self._known.move_to_end(client_id)
        while len(self._known) > MAX_CLIENTS:
            self._known.popitem(last=False)
        return found

    def _base(self) -> str:
        return cast("str", self._properties.base_url).rstrip("/")

    async def _look_up(self, client_id: str) -> tuple[str, ...] | None:
        realm = quote(cast("str", self._properties.realm), safe="")
        url = f"{self._base()}/admin/realms/{realm}/clients"
        answer = await self._get(url, {"clientId": client_id, "search": "false"})
        if not isinstance(answer, list):
            raise Unavailable("The identity provider answered unexpectedly.")
        for entry in cast("list[Any]", answer):
            if isinstance(entry, dict) and cast("dict[str, Any]", entry).get("clientId") == client_id:
                uris = cast("dict[str, Any]", entry).get("redirectUris")
                if not isinstance(uris, list):
                    return ()
                return tuple(str(uri) for uri in cast("list[object]", uris)[:MAX_REDIRECT_URIS] if isinstance(uri, str))
        return None

    async def _get(self, url: str, params: dict[str, str]) -> Any:
        token = await self._access_token()
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
                response = await client.get(
                    url, params=params, headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}
                )
        except httpx.HTTPError:
            raise Unavailable("The identity provider is unreachable.") from None
        if response.status_code == 401:
            self._token = None
        return self._json(response)

    async def _access_token(self) -> str:
        """The admin client's access token (client credentials), reused until 30 seconds before it ends."""
        async with self._lock:
            if self._token is not None and self._monotonic() < self._token[1]:
                return self._token[0]
            realm = quote(cast("str", self._properties.realm), safe="")
            secret = cast("SecretStr", self._properties.client_secret).get_secret_value()
            try:
                async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
                    response = await client.post(
                        f"{self._base()}/realms/{realm}/protocol/openid-connect/token",
                        data={"grant_type": "client_credentials"},
                        auth=(cast("str", self._properties.client_id), secret),
                        headers={"Accept": "application/json"},
                    )
            except httpx.HTTPError:
                raise Unavailable("The identity provider is unreachable.") from None
            document = self._json(response)
            token = document.get("access_token") if isinstance(document, dict) else None
            lifetime = document.get("expires_in") if isinstance(document, dict) else None
            if not isinstance(token, str) or not isinstance(lifetime, int):
                raise Unavailable("The identity provider answered unexpectedly.")
            self._token = (token, self._monotonic() + max(0, lifetime - 30))
            return token

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        if response.status_code != 200 or len(response.content) > MAX_BYTES:
            raise Unavailable("The identity provider answered unexpectedly.")
        try:
            return response.json()
        except ValueError:
            raise Unavailable("The identity provider answered unexpectedly.") from None
