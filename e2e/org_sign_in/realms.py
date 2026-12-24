"""The Keycloak realms that stand in for each organization provider kind (ADR 0049, decision 15).

Each realm file under ``deploy/keycloak/`` is imported as it is, with its placeholders filled the way ``kc.sh import``
fills them from the environment: ``${BATON_PUBLIC_URL}``, one password for every account
(``${BATON_EMULATION_PASSWORD}``), the operator's OTP secret (``${BATON_EMULATION_OTP_SECRET}``) and one client secret
per realm (``${BATON_…_CLIENT_SECRET}``). The values are kept here, so a scenario signs in as anyone in the file and
configures baton with the realm's client.

Sign-ins go through Keycloak's real login form (and its OTP form), so every ID token a scenario sees was issued by a
real authorization code flow with PKCE.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import re
import secrets
import struct
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from uuid import uuid4

import httpx

from e2e.harness.errors import FeatureMissingError
from e2e.harness.keycloak import (
    Keycloak,
    Person,
    browser,
    decode_jwt_claims,
    fill_realm,
    follow_until,
    pkce_pair,
    placeholder_names,
)
from e2e.harness.paths import REPO_ROOT

REALMS = REPO_ROOT / "deploy" / "keycloak"

TENANT_ACME = "0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f"
TENANT_OTHER = "7d2e9b40-1c55-4f0a-8b6e-2f9d1e3c4a7b"
# One multi-tenant app registration: the same application (client) id in both tenants.
ENTRA_APPLICATION = "5e8f2a1c-7b3d-4c9e-a0f6-1d2b3c4e5f60"
# Entra sends group object ids; the people of the requirements call them by their display names.
SG_PAYMENTS = "2b0d4f6e-8a1c-4e3b-9d5f-7c6a8b9e0f12"
SG_LEDGER = "4c3e5a7b-9d1f-4a2c-8e6b-0f1a2b3c4d5e"
GOOGLE_CLIENT = "204816537312-baton.apps.googleusercontent.com"

REALM_FILES = {
    "operator": "realm-operator.json",
    TENANT_ACME: f"realm-entra-{TENANT_ACME}.json",
    TENANT_OTHER: f"realm-entra-{TENANT_OTHER}.json",
    "google": "realm-google.json",
    "acme-oidc": "realm-acme-oidc.json",
}

# Keycloak 26.8's login and OTP pages (keycloak.v2 theme): the form id comes before its action.
_FORM = re.compile(r'<form[^>]*\bid="(kc-form-login|kc-otp-login-form)"[^>]*\baction="([^"]+)"', re.I | re.S)
OTP_PERIOD_SECONDS = 30


def totp(secret: str, at: float) -> str:
    """The six-digit TOTP code (RFC 6238, HMAC-SHA1, 30 s) for Keycloak's raw secret, as an authenticator shows it."""
    counter = struct.pack(">Q", int(at) // OTP_PERIOD_SECONDS)
    digest = hmac.new(secret.encode("utf-8"), counter, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def fill_placeholders(document: Any, values: Mapping[str, str]) -> Any:
    """``document`` with every placeholder in every string replaced by the value in ``values`` of its first name that
    has one (``${NAME}``, or ``${FIRST,FALLBACK}`` as Keycloak reads it); a placeholder with no value is an error,
    because Keycloak would keep it literally (a password or a redirect that is the placeholder itself)."""
    return fill_realm(document, values.get)


def placeholders(document: Any) -> set[str]:
    """Every name the realm's placeholders read, each name of a composite placeholder included."""
    return placeholder_names(document)


@dataclass(frozen=True)
class Arrival:
    """Where the provider sent the browser back: the callback URL with its query (``code``, ``state``, ``iss``)."""

    url: str

    @property
    def query(self) -> dict[str, str]:
        return {key: values[0] for key, values in parse_qs(urlsplit(self.url).query).items()}


def provider_sign_in(
    client: httpx.Client,
    authorize_url: str,
    person: Person,
    *,
    stop_at: str,
    otp_secret: str | None = None,
) -> Arrival:
    """Follow ``authorize_url`` in ``client`` as ``person``: the login form, the OTP form when the realm asks for it
    (with a code from ``otp_secret``), until the redirect to ``stop_at``, which is returned without being followed.

    A browser that is still signed in at the realm passes no form, as a real one does. An OTP form without
    ``otp_secret`` means the person cannot pass the second factor: that is an error here, never a silent skip.
    """
    response = client.get(authorize_url)
    for _ in range(3):
        if response.status_code in {301, 302, 303, 307, 308}:
            break
        form = _form(response)
        if form is None:
            raise AssertionError(
                f"no Keycloak form at {response.url} (status {response.status_code}): {response.text[:300]}"
            )
        kind, action = form
        if kind == "kc-form-login":
            data = {"username": person.username, "password": person.password, "credentialId": ""}
        elif otp_secret is None:
            raise AssertionError(f"{response.url} asks {person.username} for an OTP code and none was given")
        else:
            data = {"otp": totp(otp_secret, time.time())}
        response = client.post(action, data=data)
    arrival = follow_until(client, response, stop_at=stop_at)
    location = arrival.headers.get("location", "")
    target = urljoin(str(arrival.url), location)
    if not target.startswith(stop_at):
        raise AssertionError(
            f"the provider did not send {person.username} back to {stop_at}: "
            f"{arrival.status_code} {target or arrival.text[:300]}"
        )
    return Arrival(target)


def _form(page: httpx.Response) -> tuple[str, str] | None:
    found = _FORM.search(page.text)
    if found is None:
        return None
    return found.group(1).lower(), urljoin(str(page.url), html.unescape(found.group(2)))


@dataclass
class EmulationRealm:
    """One imported realm: its issuer, its one client (baton's registration there) and the people of its file."""

    keycloak: Keycloak
    name: str
    document: dict[str, Any]
    client_id: str
    client_secret: str
    password: str
    otp_secret: str
    redirect_uri: str
    _subjects: dict[str, str] = field(default_factory=dict[str, str])

    @property
    def issuer(self) -> str:
        return self.keycloak.issuer(self.name)

    @property
    def usernames(self) -> list[str]:
        return [str(user["username"]) for user in self.document["users"]]

    def account(self, username: str) -> dict[str, Any]:
        for user in self.document["users"]:
            if user["username"] == username:
                found: dict[str, Any] = user
                return found
        raise KeyError(f"realm {self.name} has no account {username}")

    def person(self, username: str) -> Person:
        """Someone of the realm file, with the filled password and Keycloak's subject (``sub``) of their account."""
        account = self.account(username)
        if username not in self._subjects:
            subject = self.keycloak.find_person(self.name, username)
            if subject is None:
                raise AssertionError(f"realm {self.name} was imported without {username}")
            self._subjects[username] = subject
        return Person(
            username=username,
            display_name=f"{account['firstName']} {account['lastName']}",
            email=str(account["email"]),
            password=self.password,
            email_verified=bool(account["emailVerified"]),
            subject=self._subjects[username],
        )

    def attribute(self, username: str, name: str) -> list[str]:
        """An attribute of the account as the realm file sets it (``oid``, ``hd``, ``entra_groups``…)."""
        values: list[str] = self.account(username).get("attributes", {}).get(name, [])
        return values

    def id_token(self, username: str, *, nonce: str | None = None, otp: bool = False) -> dict[str, Any]:
        """The ID token's claims after a sign-in through the login form with this realm's client (PKCE S256, a nonce),
        read without verifying the signature: what a relying party receives before its own checks."""
        verifier, challenge = pkce_pair()
        query = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": "openid profile email",
            "state": secrets.token_urlsafe(16),
            "nonce": nonce or secrets.token_urlsafe(16),
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        with browser() as client:
            arrival = provider_sign_in(
                client,
                f"{self.issuer}/protocol/openid-connect/auth?{urlencode(query)}",
                self.person(username),
                stop_at=self.redirect_uri,
                otp_secret=self.otp_secret if otp else None,
            )
        if arrival.query.get("state") != query["state"] or "code" not in arrival.query:
            raise AssertionError(f"{self.name} came back without the state and a code: {arrival.url}")
        answer = httpx.post(
            f"{self.issuer}/protocol/openid-connect/token",
            data={
                "grant_type": "authorization_code",
                "code": arrival.query["code"],
                "redirect_uri": self.redirect_uri,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "code_verifier": verifier,
            },
            timeout=30,
        )
        answer.raise_for_status()
        return decode_jwt_claims(answer.json()["id_token"])

    # Changes a scenario makes to the provider, each undone when its block ends.

    def _admin(self) -> httpx.Client:
        return self.keycloak._admin_client()

    def _user_id(self, username: str) -> str:
        return self.person(username).subject

    def set_attribute(self, username: str, name: str, values: list[str] | None) -> None:
        """Set (or with ``None`` remove) an attribute of the account, as the provider's admin would."""
        with self._admin() as admin:
            current = admin.get(f"/{self.name}/users/{self._user_id(username)}").raise_for_status().json()
            attributes = dict(current.get("attributes") or {})
            if values is None:
                attributes.pop(name, None)
            else:
                attributes[name] = values
            current["attributes"] = attributes
            admin.put(f"/{self.name}/users/{self._user_id(username)}", json=current).raise_for_status()

    @contextmanager
    def attribute_changed(self, username: str, name: str, values: list[str] | None) -> Iterator[None]:
        before = self._live_attribute(username, name)
        self.set_attribute(username, name, values)
        try:
            yield
        finally:
            self.set_attribute(username, name, before)

    def _live_attribute(self, username: str, name: str) -> list[str] | None:
        with self._admin() as admin:
            current = admin.get(f"/{self.name}/users/{self._user_id(username)}").raise_for_status().json()
        found: list[str] | None = (current.get("attributes") or {}).get(name)
        return found

    def disable(self, username: str) -> None:
        """The person is removed at the provider: their account can no longer sign in."""
        with self._admin() as admin:
            current = admin.get(f"/{self.name}/users/{self._user_id(username)}").raise_for_status().json()
            admin.put(
                f"/{self.name}/users/{self._user_id(username)}", json={**current, "enabled": False}
            ).raise_for_status()

    def enable(self, username: str) -> None:
        with self._admin() as admin:
            current = admin.get(f"/{self.name}/users/{self._user_id(username)}").raise_for_status().json()
            admin.put(
                f"/{self.name}/users/{self._user_id(username)}", json={**current, "enabled": True}
            ).raise_for_status()

    @contextmanager
    def accounts_added(self, people: Mapping[str, tuple[str, str]]) -> Iterator[list[str]]:
        """While open, the realm holds more accounts, as the provider's admin would add them: ``people`` maps each
        username (an email of the realm's domain, the account's email too, verified) to its first and last name.
        Entra ID accounts get an ``oid`` of their own and ``xms_edov``, as the realm file's do. Yields the usernames;
        the accounts are deleted when the block ends, so the session's realm is as its file says again."""
        entra = self.name not in {"operator", "google", "acme-oidc"}
        added: list[str] = []
        try:
            with self._admin() as admin:
                for username, (first, last) in people.items():
                    attributes = {"oid": [str(uuid4())], "xms_edov": ["true"], "acct": ["0"]} if entra else {}
                    account = {
                        "username": username,
                        "enabled": True,
                        "email": username,
                        "emailVerified": True,
                        "firstName": first,
                        "lastName": last,
                        "credentials": [{"type": "password", "value": self.password, "temporary": False}],
                        "attributes": attributes,
                    }
                    admin.post(f"/{self.name}/users", json=account).raise_for_status()
                    self.document["users"].append(account)
                    added.append(username)
            yield list(added)
        finally:
            with self._admin() as admin:
                for username in added:
                    admin.delete(f"/{self.name}/users/{self._user_id(username)}").raise_for_status()
                    self._subjects.pop(username, None)
            self.document["users"] = [user for user in self.document["users"] if user["username"] not in added]

    @contextmanager
    def id_tokens_for_audience(self, audience: str) -> Iterator[None]:
        """While open, the client's ID tokens carry ``aud`` = ``audience``: a provider that answers for another app."""
        uuid = self.keycloak.client_uuid(self.name, self.client_id)
        mapper = {
            "name": "another audience",
            "protocol": "openid-connect",
            "protocolMapper": "oidc-hardcoded-claim-mapper",
            "config": {
                "claim.name": "aud",
                "claim.value": audience,
                "jsonType.label": "String",
                "id.token.claim": "true",
                "access.token.claim": "false",
                "userinfo.token.claim": "false",
            },
        }
        with self._admin() as admin:
            created = admin.post(f"/{self.name}/clients/{uuid}/protocol-mappers/models", json=mapper)
            created.raise_for_status()
            mapper_id = created.headers["location"].rsplit("/", 1)[1]
        try:
            yield
        finally:
            with self._admin() as admin:
                admin.delete(f"/{self.name}/clients/{uuid}/protocol-mappers/models/{mapper_id}").raise_for_status()

    @contextmanager
    def expired_id_tokens(self, seconds_ago: int = 120) -> Iterator[None]:
        """While open, the client's tokens expire ``seconds_ago`` before they are issued (a negative lifespan), past
        the 30 seconds of leeway every relying party allows."""
        uuid = self.keycloak.client_uuid(self.name, self.client_id)
        with self._admin() as admin:
            current = admin.get(f"/{self.name}/clients/{uuid}").raise_for_status().json()
        attributes = dict(current.get("attributes") or {})
        changed = {**attributes, "access.token.lifespan": str(-seconds_ago)}
        with self._admin() as admin:
            admin.put(f"/{self.name}/clients/{uuid}", json={**current, "attributes": changed}).raise_for_status()
        try:
            yield
        finally:
            with self._admin() as admin:
                fresh = admin.get(f"/{self.name}/clients/{uuid}").raise_for_status().json()
                restored = {**fresh, "attributes": {**attributes, "access.token.lifespan": ""}}
                admin.put(f"/{self.name}/clients/{uuid}", json=restored).raise_for_status()


@dataclass(frozen=True)
class EmulationValues:
    """The values filled into every realm: one public origin, one password, one OTP secret."""

    public_url: str
    password: str = field(default_factory=lambda: secrets.token_urlsafe(18))
    otp_secret: str = field(default_factory=lambda: secrets.token_urlsafe(20))


def import_realm(keycloak: Keycloak, name: str, values: EmulationValues) -> EmulationRealm:
    """Create realm ``name`` from its file with the placeholders filled; a realm of that name must not exist."""
    path: Path = REALMS / REALM_FILES[name]
    if not path.is_file():
        raise FeatureMissingError(f"{path.relative_to(REPO_ROOT)}: the emulation realm is not built yet")
    raw = json.loads(path.read_text(encoding="utf-8"))
    filled_values = {
        "BATON_PUBLIC_URL": values.public_url.rstrip("/"),
        "BATON_EMULATION_PASSWORD": values.password,
        "BATON_EMULATION_OTP_SECRET": values.otp_secret,
    }
    # Only client secrets are random per import: the OTP secret is the one ``values`` holds, so codes match.
    filled_values.update(
        {key: secrets.token_urlsafe(32) for key in placeholders(raw) if key.endswith("_CLIENT_SECRET")}
    )
    document: dict[str, Any] = fill_placeholders(raw, filled_values)
    if document["realm"] != name:
        raise AssertionError(f"{path.name} holds realm {document['realm']!r}, not {name!r}")
    with keycloak._admin_client() as admin:
        if admin.get(f"/{name}").status_code == 200:
            raise AssertionError(
                f"Keycloak at {keycloak.base_url} has a realm {name} already: the emulation imports "
                "its own, so use a Keycloak without the emulation realms"
            )
    keycloak.create_realm(document)
    (registered,) = document["clients"]
    return EmulationRealm(
        keycloak=keycloak,
        name=name,
        document=document,
        client_id=str(registered["clientId"]),
        client_secret=str(registered["secret"]),
        password=values.password,
        otp_secret=values.otp_secret,
        redirect_uri=f"{values.public_url.rstrip('/')}/auth/callback",
    )


def delete_realm(realm: EmulationRealm) -> None:
    with realm.keycloak._admin_client() as admin:
        admin.delete(f"/{realm.name}")
