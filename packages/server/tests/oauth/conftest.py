"""Keycloak and baton together for the OAuth suite: the digest-pinned Keycloak of deploy/compose/compose.yaml starts
in development mode with ``--import-realm`` and deploy/keycloak/realm-baton.json mounted, exactly as the compose
stack starts it, with the realm's placeholders filled from the environment; the whole baton server runs on a
database of its own (one organization, as a deployment has) with ``/mcp``'s authorization server set to that realm.

``keycloak`` starts once per module. ``application`` is the server and ``context`` its beans; ``organization`` the
deployment's organization, whose member Ana is the realm's user ``ana``. Sign-ins go through Keycloak's real login
form (e2e/harness/keycloak.py), so every token a test holds was issued by a real authorization code flow with PKCE.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from pyfly.context import ApplicationContext
from pyfly.core import PyFlyApplication

from baton_server.app import BatonApplication, configuration_path, create_application
from e2e.harness.keycloak import Keycloak, Person
from e2e.harness.paths import compose_image
from e2e.harness.waiting import eventually
from packages.server.tests.integration.conftest import (  # noqa: F401 - fixtures of the integration suite
    BatonDatabase,
    Organization,
    cluster,
    create_organization,
    database_factory,
)
from packages.server.tests.mcp.support import free_port, serving

REALM_FILE = Path(__file__).resolve().parents[4] / "deploy" / "keycloak" / "realm-baton.json"
IMPORTED_REALM = "/opt/keycloak/data/import/realm-baton.json"
REALM = "baton"
STARTUP_SECONDS = 180.0


@dataclass(frozen=True)
class RealmUnderTest:
    """The running Keycloak with the imported realm, and the values its placeholders were filled with."""

    server: Keycloak
    public_url: str
    console_secret: str
    resource_secret: str
    container: Any

    @property
    def issuer(self) -> str:
        return self.server.issuer(REALM)

    @property
    def resource(self) -> str:
        return self.public_url + "/mcp"

    def sender_address(self) -> str:
        """The address Keycloak sees this test process connect from: its network's gateway."""
        attributes = self.container.get_wrapped_container().attrs
        networks = attributes["NetworkSettings"]["Networks"]
        return next(network["Gateway"] for network in networks.values() if network.get("Gateway"))

    def admin(self) -> httpx.Client:
        return self.server._admin_client()

    def trust_sender(self, trusted: bool) -> None:
        """Add this process's address to the Trusted Hosts policy (as a vendor's own servers are), or take it out."""
        with self.admin() as admin:
            policies = admin.get(
                f"/{REALM}/components",
                params={"type": "org.keycloak.services.clientregistration.policy.ClientRegistrationPolicy"},
            ).raise_for_status()
            policy = next(item for item in policies.json() if item["providerId"] == "trusted-hosts")
            hosts = [host for host in policy["config"]["trusted-hosts"] if host != self.sender_address()]
            policy["config"]["trusted-hosts"] = [*hosts, self.sender_address()] if trusted else hosts
            admin.put(f"/{REALM}/components/{policy['id']}", json=policy).raise_for_status()

    def register(self, metadata: dict[str, Any], *, flavor: str = "openid-connect") -> httpx.Response:
        """Anonymous dynamic client registration, as claude.ai and ChatGPT do it (RFC 7591)."""
        return httpx.post(f"{self.issuer}/clients-registrations/{flavor}", json=metadata, timeout=30)


@pytest.fixture(scope="module")
def port() -> int:
    return free_port()


@pytest.fixture(scope="module")
def keycloak(port: int) -> Iterator[RealmUnderTest]:
    from testcontainers.core.container import DockerContainer

    admin_password = secrets.token_urlsafe(18)
    public_url = f"http://127.0.0.1:{port}"
    console_secret, resource_secret = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    container = (
        DockerContainer(compose_image("keycloak"))
        .with_command("start-dev --import-realm")
        .with_volume_mapping(str(REALM_FILE), IMPORTED_REALM, "ro")
        .with_env("KC_BOOTSTRAP_ADMIN_USERNAME", "admin")
        .with_env("KC_BOOTSTRAP_ADMIN_PASSWORD", admin_password)
        .with_env("KC_HEALTH_ENABLED", "true")
        .with_env("BATON_PUBLIC_URL", public_url)
        .with_env("BATON_CONSOLE_CLIENT_SECRET", console_secret)
        .with_env("BATON_RESOURCE_CLIENT_SECRET", resource_secret)
        .with_exposed_ports(8080, 9000)
    )
    with container:
        host = container.get_container_host_ip()
        if host in ("localhost", "::1"):
            host = "127.0.0.1"
        management = f"http://{host}:{container.get_exposed_port(9000)}/health/ready"

        def ready() -> bool | None:
            try:
                answer = httpx.get(management, timeout=5)
            except httpx.HTTPError:
                return None
            return True if answer.status_code == 200 and answer.json().get("status") == "UP" else None

        eventually(ready, timeout=STARTUP_SECONDS, what="Keycloak readiness", interval=1.0)
        server = Keycloak(f"http://localhost:{container.get_exposed_port(8080)}", "admin", admin_password)
        yield RealmUnderTest(server, public_url, console_secret, resource_secret, container)


@pytest.fixture(scope="module")
def ana_account(keycloak: RealmUnderTest) -> Person:
    return keycloak.server.create_person(REALM, Person("ana", "Ana Lima", "ana@acme.test"))


@pytest.fixture(scope="module")
def deployment(database_factory: Callable[[str], BatonDatabase]) -> BatonDatabase:  # noqa: F811
    return database_factory("oauth")


@pytest.fixture(scope="module")
def environment(deployment: BatonDatabase, keycloak: RealmUnderTest, port: int) -> Iterator[None]:
    """The server's configuration as a deployment of this realm gives it."""
    values = {
        "PYFLY_PROFILES_ACTIVE": "test",
        "PYFLY_DATA_RELATIONAL_URL": deployment.url("baton_app", driver="asyncpg"),
        "PYFLY_BATON_PUBLIC_URL": keycloak.public_url,
        "PYFLY_BATON_MCP_OAUTH_ENABLED": "true",
        "PYFLY_BATON_MCP_OAUTH_ISSUER": keycloak.issuer,
        "PYFLY_BATON_KEYCLOAK_BASE_URL": keycloak.server.base_url,
        "PYFLY_BATON_KEYCLOAK_REALM": REALM,
        "PYFLY_BATON_KEYCLOAK_CLIENT_ID": "baton-resource",
        "PYFLY_BATON_KEYCLOAK_CLIENT_SECRET": keycloak.resource_secret,
    }
    saved = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@pytest.fixture(scope="module")
def pyfly_application(environment: None) -> PyFlyApplication:
    return PyFlyApplication(BatonApplication, config_path=configuration_path())


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def application(pyfly_application: PyFlyApplication, port: int) -> AsyncIterator[str]:
    async with serving(create_application(pyfly_application), port) as url:
        yield url


@pytest.fixture(scope="module")
def context(pyfly_application: PyFlyApplication, application: str) -> ApplicationContext:
    """The running server's beans, for driving a service the way its handler does."""
    return pyfly_application.context


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def organization(
    deployment: BatonDatabase, keycloak: RealmUnderTest, ana_account: Person, application: str
) -> Organization:
    """The deployment's one organization; its member Ana signs in as the realm's ``ana``; Claude connectors on."""
    org = await create_organization(deployment)
    async with deployment.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE members SET oidc_issuer = $3, oidc_subject = $4 WHERE org_id = $1 AND id = $2",
            org.id,
            org.member_id,
            keycloak.issuer,
            ana_account.subject,
        )
        await connection.execute("UPDATE organizations SET surface_claude_connectors = true WHERE id = $1", org.id)
    return org


def connector_devices(deployment: BatonDatabase, org: Organization) -> Callable[[], Any]:
    async def read() -> list[tuple[str, str, str]]:
        async with deployment.transaction("baton_app", org.id) as connection:
            rows = await connection.fetch(
                "SELECT mcp_client_id, connector_auth, connector_host FROM devices "
                "WHERE org_id = $1 AND kind = 'connector' ORDER BY created_at",
                org.id,
            )
        return [(row["mcp_client_id"], row["connector_auth"], row["connector_host"]) for row in rows]

    return read
