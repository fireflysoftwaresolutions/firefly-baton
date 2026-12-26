"""The Keycloak realm's admin API as baton uses it (contracts/mcp-auth.md "Client registration per host" and
"Revocation watermark"; C-SE-01, C-SE-04, C-SE-06).

baton calls Keycloak's admin API with its own confidential client ``baton-resource`` (client credentials). Its service
account holds three ``realm-management`` roles of the baton realm only, mapped into its token by scope mappings
(the client has Full Scope Disabled), and the ``kc-admin-api`` scope gives the token the admin API's audience:

- ``view-clients``: a dynamically registered client's redirect URIs, read once when the member's connector device is
  created (its id says nothing; the redirect hosts say which vendor it is), and the session counts of a client;
- ``manage-users``: finding the realm user the broker made for a member (its username is the member's ``mbr_`` id)
  and revoking its consent and sessions for one client when the member's connector is revoked;
- ``manage-clients``: the cleanup marks a registered client unused and deletes it after 24 hours unused.

``baton.keycloak.*``: ``base-url`` (Keycloak's internal address, where the admin API answers), ``realm``,
``client-id`` and ``client-secret``, plus ``max-clients``, the realm's Max Clients registration limit, which the
cleanup's notice at 80 percent compares with. Unset, no admin client is configured: every dynamically registered
client is unknown and refused, the pre-registered clients still work, nothing is revoked at Keycloak (the watermark
still refuses a revoked connector) and the cleanup does nothing. Every call is bounded (HTTPS, or HTTP to a loopback
host; no redirects; no proxy from the environment; ``httpx.Timeout(5.0, connect=2.0)``; 64 KiB, 512 KiB for a page of
clients) and goes through the ``keycloak-admin`` outbound wrapper (a breaker, a bulkhead, at most 3 retries of a read,
never of a write or the token request); a client's redirect URIs are cached: an hour for a found client, a minute for
none.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json as jsonlib
import re
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping
from typing import Any, Self, cast
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pyfly.container import component
from pyfly.core import config_properties

from baton_server.identity.adapters.oidc.fetcher import Fetched, FetchRefused, direct_request
from baton_server.identity.adapters.oidc.outbound import Dependency, Outbound, OutboundCalls
from baton_server.identity.adapters.oidc.provider import checked_endpoint
from baton_server.identity.application.outbound import (
    AuthorizationServerRefusal,
    ConnectorClientDirectory,
    ConnectorSessionRevoker,
    RealmClients,
    RegisteredClient,
    RegisteredClients,
    RevocationOutcome,
)
from baton_server.identity.domain.broker import broker_subject
from baton_server.shared.kernel.errors import Unavailable

TIMEOUT_SECONDS = 5.0
MAX_BYTES = 64 * 1024
PAGE_MAX_BYTES = 512 * 1024
FOUND_SECONDS = 3600.0
MISSING_SECONDS = 60.0
MAX_CLIENTS = 5000
MAX_REDIRECT_URIS = 20
CLIENT_PAGE = 50
MAX_CLIENT_PAGES = 400
DEFAULT_MAX_CLIENTS = 1000
# The client attribute the cleanup keeps on a registered client: the epoch second it was first found unused.
UNUSED_SINCE = "baton.unused-since"
# Every connector client of the realm has the MCP audience scope by default (deploy/keycloak/realm-baton.json).
MCP_SCOPE = "baton-mcp"
# The realm user's attribute that the broker's ID token sets to the member's ``mbr_`` id at every sign-in.
MEMBER_ATTRIBUTE = "baton_member"
# A client id goes into an admin path as one segment; httpx removes the dot segments "." and "..", so neither is one.
_CLIENT_ID = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._:-]{1,200}$")
_KEY = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_REALM = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_RETRYABLE = frozenset({408, 425, 429, 500, 502, 503, 504})


@component
@config_properties("baton.keycloak")
class KeycloakProperties(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    base_url: str | None = None
    realm: str | None = None
    client_id: str | None = None
    client_secret: SecretStr | None = None
    max_clients: int = Field(default=DEFAULT_MAX_CLIENTS, ge=1, le=1_000_000)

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


def _realm_user_id(key: object) -> bool:
    """Whether ``key`` is a realm user's id as Keycloak makes it: a UUID in its canonical form (lowercase, with
    hyphens). Only such an id goes into an admin path, so no answer can turn the path into another resource's."""
    if not isinstance(key, str):
        return False
    try:
        return str(uuid.UUID(key)) == key
    except ValueError:
        return False


def registered_by_a_connector(entry: Mapping[str, Any]) -> bool:
    """Whether a client representation is a connector's anonymous dynamic registration: Keycloak gives such a client
    its own random id as its client id, and the registration policies make it public, consent-required, and give it
    the MCP audience scope. Clients an administrator creates have a chosen client id, so they never match."""
    key = entry.get("id")
    default_scopes = entry.get("defaultClientScopes")
    return (
        isinstance(key, str)
        and entry.get("clientId") == key
        and entry.get("publicClient") is True
        and entry.get("consentRequired") is True
        and entry.get("bearerOnly") is not True
        and isinstance(default_scopes, list)
        and MCP_SCOPE in cast("list[object]", default_scopes)
    )


def _unused_since(attributes: object) -> dt.datetime | None:
    if not isinstance(attributes, dict):
        return None
    value = cast("dict[str, object]", attributes).get(UNUSED_SINCE)
    if not isinstance(value, str) or not value.isdigit() or len(value) > 12:
        return None
    return dt.datetime.fromtimestamp(int(value), tz=dt.UTC)


def _redirect_uris(entry: Mapping[str, Any]) -> tuple[str, ...]:
    uris = entry.get("redirectUris")
    if not isinstance(uris, list):
        return ()
    return tuple(str(uri) for uri in cast("list[object]", uris)[:MAX_REDIRECT_URIS] if isinstance(uri, str))


@component
class KeycloakClientDirectory(ConnectorClientDirectory, ConnectorSessionRevoker, RegisteredClients):
    def __init__(
        self,
        properties: KeycloakProperties,
        monotonic: Callable[[], float] = time.monotonic,
        outbound: OutboundCalls | None = None,
    ) -> None:
        self._properties = properties
        self._monotonic = monotonic
        self._outbound: Outbound = (
            outbound.keycloak_admin if outbound is not None else Outbound(Dependency.KEYCLOAK_ADMIN)
        )
        self._known: OrderedDict[str, tuple[tuple[str, ...] | None, float]] = OrderedDict()
        self._token: tuple[str, float] | None = None
        self._lock = asyncio.Lock()

    # -- the vendor of a registered client (view-clients) ------------------------------------------------------------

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

    async def _look_up(self, client_id: str) -> tuple[str, ...] | None:
        answer = self._json(await self._send("GET", "/clients", params={"clientId": client_id, "search": "false"}))
        if not isinstance(answer, list):
            raise Unavailable("The identity provider answered unexpectedly.")
        for entry in cast("list[Any]", answer):
            if isinstance(entry, dict) and cast("dict[str, Any]", entry).get("clientId") == client_id:
                return _redirect_uris(cast("dict[str, Any]", entry))
        return None

    # -- revoking a member's sessions for one client (manage-users) --------------------------------------------------

    async def revoke_offline_sessions(self, member_id: uuid.UUID, client_id: str) -> RevocationOutcome:
        if not self._properties.configured:
            return RevocationOutcome.NOT_CONFIGURED
        if not _CLIENT_ID.fullmatch(client_id):
            raise AuthorizationServerRefusal("The client id is not one the identity provider takes.")
        user = await self._realm_user(broker_subject(member_id))
        if user is None:
            return RevocationOutcome.NO_ACCOUNT
        response = await self._send("DELETE", f"/users/{quote(user, safe='')}/consents/{quote(client_id, safe='')}")
        if response.status == 204:
            return RevocationOutcome.REVOKED
        if response.status == 404:
            return RevocationOutcome.NOTHING_TO_REVOKE
        raise self._failure(response)

    async def _realm_user(self, member: str) -> str | None:
        """Keycloak's id of the realm user the broker made for ``member`` (an ``mbr_`` id): the user whose username
        is exactly ``member`` and whose ``baton_member`` attribute, when the answer carries it, names that member
        too; None when the realm holds no such user."""
        response = await self._send(
            "GET", "/users", params={"username": member, "exact": "true", "briefRepresentation": "false"}
        )
        if response.status != 200:
            raise self._failure(response)
        answer = self._json(response)
        if not isinstance(answer, list):
            raise Unavailable("The identity provider answered unexpectedly.")
        for entry in cast("list[Any]", answer):
            if not isinstance(entry, dict):
                continue
            user = cast("dict[str, Any]", entry)
            key = user.get("id")
            if user.get("username") != member or not _realm_user_id(key):
                continue
            attributes = user.get("attributes")
            named = cast("dict[str, Any]", attributes).get(MEMBER_ATTRIBUTE) if isinstance(attributes, dict) else None
            if named is not None and named != [member]:
                continue
            return key
        return None

    # -- the registered clients and their cleanup (view-clients, manage-clients) -------------------------------------

    async def inventory(self) -> RealmClients | None:
        if not self._properties.configured:
            return None
        total = 0
        registered: list[RegisteredClient] = []
        for page in range(MAX_CLIENT_PAGES):
            answer = self._json(
                await self._send(
                    "GET",
                    "/clients",
                    params={"first": str(page * CLIENT_PAGE), "max": str(CLIENT_PAGE), "briefRepresentation": "true"},
                ),
                max_bytes=PAGE_MAX_BYTES,
            )
            if not isinstance(answer, list):
                raise Unavailable("The identity provider answered unexpectedly.")
            entries = [cast("dict[str, Any]", entry) for entry in cast("list[Any]", answer) if isinstance(entry, dict)]
            total += len(entries)
            registered += [
                RegisteredClient(
                    key=str(entry["id"]),
                    client_id=str(entry["clientId"]),
                    redirect_uris=_redirect_uris(entry),
                    unused_since=_unused_since(entry.get("attributes")),
                )
                for entry in entries
                if registered_by_a_connector(entry) and _KEY.fullmatch(str(entry["id"]))
            ]
            if len(entries) < CLIENT_PAGE:
                return RealmClients(total=total, cap=self._properties.max_clients, registered=tuple(registered))
        raise Unavailable("The identity provider holds more clients than baton reads.")

    async def has_sessions(self, client: RegisteredClient) -> bool:
        key = self._key(client)
        for count in ("session-count", "offline-session-count"):
            answer = self._json(await self._send("GET", f"/clients/{key}/{count}"))
            found = answer.get("count") if isinstance(answer, dict) else None
            if not isinstance(found, int):
                raise Unavailable("The identity provider answered unexpectedly.")
            if found > 0:
                return True
        return False

    async def mark_unused(self, client: RegisteredClient, since: dt.datetime) -> None:
        await self._set_unused_since(client, str(int(since.timestamp())))

    async def mark_used(self, client: RegisteredClient) -> None:
        await self._set_unused_since(client, "")

    async def _set_unused_since(self, client: RegisteredClient, value: str) -> None:
        """Only this attribute changes: Keycloak's client update leaves every field the representation omits as it
        is, and an empty value removes the attribute."""
        response = await self._send("PUT", f"/clients/{self._key(client)}", json={"attributes": {UNUSED_SINCE: value}})
        if response.status not in (204, 404):
            raise self._failure(response)

    async def delete(self, client: RegisteredClient) -> None:
        response = await self._send("DELETE", f"/clients/{self._key(client)}")
        if response.status not in (204, 404):
            raise self._failure(response)

    @staticmethod
    def _key(client: RegisteredClient) -> str:
        if not _KEY.fullmatch(client.key):
            raise AuthorizationServerRefusal("The client's id is not one the identity provider takes.")
        return client.key

    # -- transport ---------------------------------------------------------------------------------------------------

    def _base(self) -> str:
        return cast("str", self._properties.base_url).rstrip("/")

    async def _send(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json: object | None = None,
        max_bytes: int = PAGE_MAX_BYTES,
    ) -> Fetched:
        """One admin API call of the realm with the admin client's token, through the ``keycloak-admin`` wrapper (a
        read is retried, a write is not); a 401 drops the token so the next call fetches a new one."""
        token = await self._access_token()
        realm = quote(cast("str", self._properties.realm), safe="")
        url = httpx.URL(f"{self._base()}/admin/realms/{realm}{path}", params=params)
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        content: bytes | None = None
        if json is not None:
            headers["Content-Type"] = "application/json"
            content = jsonlib.dumps(json).encode("utf-8")

        async def call() -> Fetched:
            return await direct_request(method, str(url), headers=headers, content=content, max_bytes=max_bytes)

        try:
            response = await self._outbound.fetch(call, idempotent=method == "GET")
        except FetchRefused:
            raise Unavailable("The identity provider is unreachable.") from None
        if response.status == 401:
            self._token = None
        return response

    async def _access_token(self) -> str:
        """The admin client's access token (client credentials), reused until 30 seconds before it ends."""
        async with self._lock:
            if self._token is not None and self._monotonic() < self._token[1]:
                return self._token[0]
            realm = quote(cast("str", self._properties.realm), safe="")
            secret = cast("SecretStr", self._properties.client_secret).get_secret_value()
            try:
                response = await self._outbound.fetch(
                    lambda: direct_request(
                        "POST",
                        f"{self._base()}/realms/{realm}/protocol/openid-connect/token",
                        data={"grant_type": "client_credentials"},
                        auth=(cast("str", self._properties.client_id), secret),
                        headers={"Accept": "application/json"},
                    ),
                    idempotent=False,
                )
            except FetchRefused:
                raise Unavailable("The identity provider is unreachable.") from None
            document = self._json(response)
            token = document.get("access_token") if isinstance(document, dict) else None
            lifetime = document.get("expires_in") if isinstance(document, dict) else None
            if not isinstance(token, str) or not isinstance(lifetime, int):
                raise Unavailable("The identity provider answered unexpectedly.")
            self._token = (token, self._monotonic() + max(0, lifetime - 30))
            return token

    @staticmethod
    def _failure(response: Fetched) -> Exception:
        """A 401 (the token just ended), a timeout, a rate limit or a server error may pass; anything else will not."""
        if response.status == 401 or response.status in _RETRYABLE:
            return Unavailable("The identity provider did not answer.")
        return AuthorizationServerRefusal(f"The identity provider refused the request ({response.status}).")

    @staticmethod
    def _json(response: Fetched, *, max_bytes: int = MAX_BYTES) -> Any:
        if response.status != 200 or len(response.content) > max_bytes:
            raise Unavailable("The identity provider answered unexpectedly.")
        try:
            return jsonlib.loads(response.content)
        except ValueError:
            raise Unavailable("The identity provider answered unexpectedly.") from None
