"""Keycloak for the OAuth flows: the console sign-in (ADR 0009) and the MCP connectors (contracts/mcp-auth.md).

The container runs the digest-pinned image of ``deploy/compose/compose.yaml`` in development mode and imports the
baton realm from ``deploy/keycloak/realm-baton.json`` when the scenario asks for it. People, groups and client
settings that depend on the test (the server's origin, a fresh client secret) are set through Keycloak's admin REST
API. Sign-ins go through Keycloak's real login form over HTTP, so every token the suite holds was issued by a real
authorization code flow.

On runners without Docker, ``BATON_E2E_KEYCLOAK_URL`` (with ``BATON_E2E_KEYCLOAK_ADMIN`` and
``BATON_E2E_KEYCLOAK_ADMIN_PASSWORD``) names a Keycloak the job started natively.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import secrets
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.cookiejar import Cookie, CookieJar, DefaultCookiePolicy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import Request

import httpx

from e2e.harness.errors import FeatureMissingError
from e2e.harness.paths import KEYCLOAK_REALM, compose_image
from e2e.harness.waiting import eventually

EXTERNAL_URL_VARIABLE = "BATON_E2E_KEYCLOAK_URL"
STARTUP_SECONDS = 180.0
_FORM = re.compile(r'<form[^>]*\bid="kc-form-login"[^>]*\baction="([^"]+)"', re.IGNORECASE | re.DOTALL)


@dataclass(frozen=True)
class Person:
    """Someone with a Keycloak account; ``subject`` is filled in when the account exists."""

    username: str
    display_name: str
    email: str
    password: str = field(default_factory=lambda: secrets.token_urlsafe(18))
    email_verified: bool = True
    subject: str = ""


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str | None
    id_token: str | None
    scope: str

    def claims(self) -> dict[str, Any]:
        """The access token's claims, read without verifying the signature (the server is the one that verifies)."""
        return decode_jwt_claims(self.access_token)


def decode_jwt_claims(token: str) -> dict[str, Any]:
    payload = token.split(".")[1]
    claims: dict[str, Any] = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    return claims


def pkce_pair() -> tuple[str, str]:
    """A PKCE verifier and its S256 challenge (RFC 7636)."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    return verifier, challenge


LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
# The origin an imported realm names until ``point_realm_at`` gives it the server's own.
PLACEHOLDER_ORIGIN = "http://127.0.0.1:9"
_PLACEHOLDER = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")


def realm_with_values(document: Any, public_url: str) -> Any:
    """``document`` with ``${BATON_PUBLIC_URL}`` replaced by ``public_url`` and each ``${NAME_SECRET}`` by one random
    secret per name, in every string; any other placeholder is an error (the realm would name it literally)."""
    secrets_by_name: dict[str, str] = {}

    def value(found: re.Match[str]) -> str:
        name = found.group(1)
        if name == "BATON_PUBLIC_URL":
            return public_url.rstrip("/")
        if name.endswith("_SECRET"):
            return secrets_by_name.setdefault(name, secrets.token_urlsafe(32))
        raise ValueError(f"realm-baton.json names ${{{name}}}, which the harness does not fill")

    def fill(node: Any) -> Any:
        if isinstance(node, str):
            return _PLACEHOLDER.sub(value, node)
        if isinstance(node, list):
            return [fill(item) for item in node]
        if isinstance(node, dict):
            return {key: fill(item) for key, item in node.items()}
        return node

    return fill(document)


class _LoopbackIsSecure(DefaultCookiePolicy):
    """Browsers treat loopback origins as secure contexts and send ``Secure`` cookies to them over plain http.

    Keycloak marks its login cookies ``Secure`` even in development mode, so a client without this rule loses the
    login session between the form and its POST ("Cookie not found").
    """

    def return_ok_secure(self, cookie: Cookie, request: Request) -> bool:
        if cookie.secure and (urlsplit(request.get_full_url()).hostname or "") in LOOPBACK_HOSTS:
            return True
        return super().return_ok_secure(cookie, request)


class _BrowserCookies(httpx.BaseTransport):
    """Keeps one cookie jar with the loopback rule and writes the ``Cookie`` header from it on every request.

    ``httpx.Client`` copies its cookies into a jar with the default policy for each request, which drops the rule;
    owning the jar in the transport keeps it.
    """

    def __init__(self) -> None:
        self.jar = CookieJar(policy=_LoopbackIsSecure())
        self._cookies = httpx.Cookies(self.jar)
        self._inner = httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.headers.pop("cookie", None)
        self._cookies.set_cookie_header(request)
        response = self._inner.handle_request(request)
        response.request = request
        self._cookies.extract_cookies(response)
        return response

    def close(self) -> None:
        self._inner.close()


def browser(**options: Any) -> httpx.Client:
    """An HTTP client that keeps cookies the way a browser does on a loopback origin, and follows no redirect."""
    transport = _BrowserCookies()
    client = httpx.Client(transport=transport, follow_redirects=False, timeout=30, **options)
    client.cookies = httpx.Cookies(transport.jar)
    return client


def submit_login_form(client: httpx.Client, page: httpx.Response, person: Person) -> httpx.Response:
    """Fill Keycloak's login form on ``page`` as ``person`` and return the answer to the POST (not followed)."""
    found = _FORM.search(page.text)
    if found is None:
        raise AssertionError(f"no Keycloak login form at {page.url} (status {page.status_code})")
    action = urljoin(str(page.url), html.unescape(found.group(1)))
    return client.post(action, data={"username": person.username, "password": person.password, "credentialId": ""})


def follow_until(client: httpx.Client, response: httpx.Response, *, stop_at: str) -> httpx.Response:
    """Follow redirects until one points at a URL starting with ``stop_at``; return that redirect, not followed."""
    for _ in range(10):
        location = response.headers.get("location")
        if response.status_code not in {301, 302, 303, 307, 308} or location is None:
            return response
        target = urljoin(str(response.url), location)
        if target.startswith(stop_at):
            return response
        response = client.get(target)
    raise AssertionError(f"more than 10 redirects before {stop_at}")


class Keycloak:
    """A running Keycloak and its admin API."""

    def __init__(self, base_url: str, admin: str, admin_password: str) -> None:
        self.base_url = base_url.rstrip("/")
        self._admin = admin
        self._admin_password = admin_password

    def issuer(self, realm: str) -> str:
        return f"{self.base_url}/realms/{realm}"

    def _admin_client(self) -> httpx.Client:
        answer = httpx.post(
            f"{self.base_url}/realms/master/protocol/openid-connect/token",
            data={
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": self._admin,
                "password": self._admin_password,
            },
            timeout=30,
        )
        answer.raise_for_status()
        token = answer.json()["access_token"]
        return httpx.Client(
            base_url=f"{self.base_url}/admin/realms", headers={"Authorization": f"Bearer {token}"}, timeout=30
        )

    def create_realm(self, representation: Mapping[str, Any]) -> str:
        with self._admin_client() as admin:
            admin.post("", json=dict(representation)).raise_for_status()
        return str(representation["realm"])

    def import_baton_realm(self, public_url: str = PLACEHOLDER_ORIGIN) -> str:
        """Create the realm of ``deploy/keycloak/realm-baton.json`` with its placeholders filled, as ``kc.sh import``
        fills them from the environment (the admin API takes the file literally): ``${BATON_PUBLIC_URL}`` is
        ``public_url`` and every ``${…_SECRET}`` a fresh random secret. Returns the realm's name."""
        if not KEYCLOAK_REALM.is_file():
            raise FeatureMissingError("deploy/keycloak/realm-baton.json: the baton realm is not built yet")
        return self.create_realm(realm_with_values(json.loads(KEYCLOAK_REALM.read_text(encoding="utf-8")), public_url))

    def point_realm_at(self, realm: str, public_url: str) -> None:
        """Make the realm serve the baton server at ``public_url``: the audience of the ``baton-mcp`` scope, and the
        console client's redirect and web origin."""
        with self._admin_client() as admin:
            scopes = admin.get(f"/{realm}/client-scopes").raise_for_status().json()
            scope = next(item for item in scopes if item["name"] == "baton-mcp")
            for mapper in scope.get("protocolMappers", []):
                if mapper["protocolMapper"] == "oidc-audience-mapper":
                    mapper["config"]["included.custom.audience"] = f"{public_url}/mcp"
                    admin.put(
                        f"/{realm}/client-scopes/{scope['id']}/protocol-mappers/models/{mapper['id']}", json=mapper
                    ).raise_for_status()
        self.update_client(
            realm, "baton-console", {"redirectUris": [f"{public_url}/auth/callback"], "webOrigins": [public_url]}
        )

    def create_client(self, realm: str, representation: Mapping[str, Any]) -> str:
        with self._admin_client() as admin:
            answer = admin.post(f"/{realm}/clients", json=dict(representation))
            answer.raise_for_status()
            return answer.headers["location"].rsplit("/", 1)[1]

    def client_uuid(self, realm: str, client_id: str) -> str:
        with self._admin_client() as admin:
            found = admin.get(f"/{realm}/clients", params={"clientId": client_id}).raise_for_status().json()
        if not found:
            raise AssertionError(f"realm {realm} has no client {client_id}")
        return str(found[0]["id"])

    def update_client(self, realm: str, client_id: str, changes: Mapping[str, Any]) -> None:
        uuid = self.client_uuid(realm, client_id)
        with self._admin_client() as admin:
            current = admin.get(f"/{realm}/clients/{uuid}").raise_for_status().json()
            admin.put(f"/{realm}/clients/{uuid}", json={**current, **changes}).raise_for_status()

    def regenerate_secret(self, realm: str, client_id: str) -> str:
        uuid = self.client_uuid(realm, client_id)
        with self._admin_client() as admin:
            answer = admin.post(f"/{realm}/clients/{uuid}/client-secret").raise_for_status()
        return str(answer.json()["value"])

    def create_person(self, realm: str, person: Person, *, groups: tuple[str, ...] = ()) -> Person:
        first, _, last = person.display_name.partition(" ")
        representation = {
            "username": person.username,
            "email": person.email,
            "emailVerified": person.email_verified,
            "enabled": True,
            "firstName": first,
            "lastName": last or first,
            "groups": list(groups),
            "credentials": [{"type": "password", "value": person.password, "temporary": False}],
        }
        with self._admin_client() as admin:
            answer = admin.post(f"/{realm}/users", json=representation)
            answer.raise_for_status()
            subject = answer.headers["location"].rsplit("/", 1)[1]
        return Person(
            username=person.username,
            display_name=person.display_name,
            email=person.email,
            password=person.password,
            email_verified=person.email_verified,
            subject=subject,
        )

    def find_person(self, realm: str, username: str) -> str | None:
        """The subject (Keycloak's user id) of the account with exactly this username, or ``None`` when none has it."""
        with self._admin_client() as admin:
            found = admin.get(f"/{realm}/users", params={"username": username, "exact": "true"}).raise_for_status()
        accounts: list[dict[str, Any]] = found.json()
        return next((str(account["id"]) for account in accounts if account.get("username") == username), None)

    def authorization_code(
        self,
        realm: str,
        *,
        client_id: str,
        redirect_uri: str,
        person: Person,
        scope: str = "openid",
        client_secret: str | None = None,
        extra: Mapping[str, str] | None = None,
    ) -> Tokens:
        """The authorization code flow with PKCE (S256) through the real login form, then the code exchange."""
        verifier, challenge = pkce_pair()
        state = secrets.token_urlsafe(16)
        query = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": scope,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            **(extra or {}),
        }
        endpoint = f"{self.issuer(realm)}/protocol/openid-connect"
        with browser() as client:
            page = client.get(f"{endpoint}/auth?{urlencode(query)}")
            arrival = follow_until(client, submit_login_form(client, page, person), stop_at=redirect_uri)
        location = arrival.headers.get("location", "")
        parameters = parse_qs(urlsplit(location).query)
        if parameters.get("state") != [state] or "code" not in parameters:
            raise AssertionError(f"the sign-in did not return to {redirect_uri} with a code and the state")
        form = {
            "grant_type": "authorization_code",
            "code": parameters["code"][0],
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
        }
        if client_secret is not None:
            form["client_secret"] = client_secret
        answer = httpx.post(f"{endpoint}/token", data=form, timeout=30)
        answer.raise_for_status()
        body = answer.json()
        return Tokens(body["access_token"], body.get("refresh_token"), body.get("id_token"), body.get("scope", ""))


@contextmanager
def keycloak(log_dir: Path) -> Iterator[Keycloak]:
    """A Keycloak ready to serve: the external one named by ``BATON_E2E_KEYCLOAK_URL``, else a container."""
    external = os.environ.get(EXTERNAL_URL_VARIABLE)
    if external:
        yield Keycloak(
            external,
            os.environ.get("BATON_E2E_KEYCLOAK_ADMIN", "admin"),
            os.environ["BATON_E2E_KEYCLOAK_ADMIN_PASSWORD"],
        )
        return

    from testcontainers.core.container import DockerContainer

    admin_password = secrets.token_urlsafe(18)
    container = (
        DockerContainer(compose_image("keycloak"))
        .with_command("start-dev")
        .with_env("KC_BOOTSTRAP_ADMIN_USERNAME", "admin")
        .with_env("KC_BOOTSTRAP_ADMIN_PASSWORD", admin_password)
        .with_env("KC_HEALTH_ENABLED", "true")
        .with_exposed_ports(8080, 9000)
    )
    with container:
        host = container.get_container_host_ip()
        management = f"http://{host}:{container.get_exposed_port(9000)}/health/ready"

        def ready() -> bool | None:
            answer = httpx.get(management, timeout=5)
            return True if answer.status_code == 200 and answer.json().get("status") == "UP" else None

        try:
            eventually(ready, timeout=STARTUP_SECONDS, what="Keycloak readiness", interval=1.0)
            yield Keycloak(f"http://{host}:{container.get_exposed_port(8080)}", "admin", admin_password)
        finally:
            # Kept for the log scan of abuse case AB-61 and for diagnosing a failed sign-in.
            stdout, stderr = container.get_logs()
            log_dir.mkdir(parents=True, exist_ok=True)
            (log_dir / "keycloak.log").write_bytes(stdout + stderr)
