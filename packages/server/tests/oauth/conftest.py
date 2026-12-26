"""Keycloak and baton together for the OAuth suite: the digest-pinned Keycloak of deploy/compose/compose.yaml starts
in development mode with ``--import-realm`` and deploy/keycloak/realm-baton.json copied in, exactly as the compose
stack starts it, with the realm's placeholders filled from the environment; the whole baton server runs on a
database of its own (one organization, as a deployment has) with ``/mcp``'s authorization server set to that realm.

The baton realm holds no people: it sends every sign-in to baton's broker (ADR 0049 decision 13), which signs the
person in as the console does, at the deployment's provider. Here that provider is a realm of the same Keycloak built
from deploy/keycloak/realm-operator.json (``people``), where Ana has her account. Keycloak calls the broker's token
and key endpoints from its container, at the realm's back channel (``BATON_BACK_CHANNEL_URL``, the host as the
container reaches it).

``keycloak`` starts once per module. ``application`` is the server and ``context`` its beans; ``organization`` the
deployment's organization, whose member Ana is the provider's user ``ana``; ``ana_account`` is her account once the
server serves her. Sign-ins go through Keycloak's real forms (``e2e.harness.keycloak.sign_in``), so every token a test
holds was issued by a real authorization code flow with PKCE, through the broker.
"""

from __future__ import annotations

import asyncio
import base64
import itertools
import os
import secrets
import sys
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
import pytest_asyncio
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pyfly.context import ApplicationContext
from pyfly.core import PyFlyApplication

from baton_server.app import BatonApplication, configuration_path, create_application
from e2e.harness.keycloak import DOCKER_HOST_NAME, ConsoleRealm, Keycloak, Person
from e2e.harness.paths import compose_image
from e2e.harness.waiting import eventually
from packages.server.tests.integration.conftest import (  # noqa: F401 - fixtures of the integration suite
    BatonDatabase,
    Organization,
    cluster,
    create_organization,
    database_factory,
)
from packages.server.tests.mcp.support import free_port

REALM_FILE = Path(__file__).resolve().parents[4] / "deploy" / "keycloak" / "realm-baton.json"
IMPORTED_REALM = "/opt/keycloak/data/import/realm-baton.json"
REALM = "baton"
PEOPLE = "people"
STARTUP_SECONDS = 180.0
# The server limits sign-in starts per client address: each sign-in of the suite comes from a loopback address of its
# own, as separate browsers would, named by X-Forwarded-For (the server trusts the loopback proxy).
_addresses = itertools.count()


def sign_in_address() -> str:
    """The client address of the next sign-in."""
    return f"127.0.0.{2 + next(_addresses) % 253}"


async def link_deployment_identity(
    connection: Any, org_id: uuid.UUID, member_id: uuid.UUID, issuer: str, subject: str
) -> None:
    """Link the member to her account at the deployment's provider, as her first sign-in links it: the broker finds
    her through this identity when she signs in there."""
    await connection.execute(
        "INSERT INTO member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, linked_via) "
        "VALUES ($1, $2, $3, NULL, $4, $5, sha256(convert_to($4, 'UTF8') || '\\x00'::bytea || convert_to($5, 'UTF8')), "
        "'sign_in')",
        org_id,
        uuid.uuid4(),
        member_id,
        issuer,
        subject,
    )


@dataclass(frozen=True)
class RealmUnderTest:
    """The running Keycloak with the imported realm, and the values its placeholders were filled with."""

    server: Keycloak
    public_url: str
    broker_secret: str
    resource_secret: str
    container: Any
    people: ConsoleRealm

    @property
    def issuer(self) -> str:
        return self.server.issuer(REALM)

    @property
    def people_issuer(self) -> str:
        return self.server.issuer(self.people.name)

    @property
    def back_channel(self) -> str:
        return f"http://{DOCKER_HOST_NAME}:{urlsplit(self.public_url).port}"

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
    broker_secret, resource_secret = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    container = (
        DockerContainer(compose_image("keycloak"))
        .with_command("start-dev --import-realm")
        # Copied in before the start, not bind-mounted: a Docker host in a VM (Colima, Docker Desktop) shares only
        # some host folders, and a checkout outside them would mount an empty folder and import no realm.
        .with_copy_into_container(REALM_FILE, IMPORTED_REALM)
        .with_env("KC_BOOTSTRAP_ADMIN_USERNAME", "admin")
        .with_env("KC_BOOTSTRAP_ADMIN_PASSWORD", admin_password)
        .with_env("KC_HEALTH_ENABLED", "true")
        .with_env("BATON_PUBLIC_URL", public_url)
        .with_env("BATON_BACK_CHANNEL_URL", f"http://{DOCKER_HOST_NAME}:{port}")
        .with_env("BATON_BROKER_CLIENT_SECRET", broker_secret)
        .with_env("BATON_RESOURCE_CLIENT_SECRET", resource_secret)
        .with_exposed_ports(8080, 9000)
        # The server of this suite runs on the host; the realm's back channel names it as the container reaches it.
        .with_kwargs(extra_hosts={DOCKER_HOST_NAME: "host-gateway"})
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
        people = server.import_console_realm(PEOPLE, public_url)
        yield RealmUnderTest(server, public_url, broker_secret, resource_secret, container, people)


@pytest.fixture(scope="module")
def ana_person(keycloak: RealmUnderTest) -> Person:
    """Ana's account at the deployment's provider."""
    return keycloak.server.create_person(PEOPLE, Person("ana", "Ana Lima", "ana@acme.test"))


@pytest.fixture(scope="module")
def ana_account(ana_person: Person, organization: Organization) -> Person:
    """Ana, once the server serves her organization: every connector sign-in goes through the broker to it."""
    return ana_person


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
        "PYFLY_BATON_TRUSTED_PROXIES": "127.0.0.1",
        # The console signs people in at the deployment's provider, as the broker's sign-ins do.
        "PYFLY_BATON_OIDC_ISSUER": keycloak.people_issuer,
        "PYFLY_BATON_OIDC_CLIENT_ID": keycloak.people.client_id,
        "PYFLY_BATON_OIDC_CLIENT_SECRET": keycloak.people.client_secret,
        "PYFLY_BATON_MCP_OAUTH_ENABLED": "true",
        "PYFLY_BATON_MCP_OAUTH_ISSUER": keycloak.issuer,
        "PYFLY_BATON_KEYCLOAK_BASE_URL": keycloak.server.base_url,
        "PYFLY_BATON_KEYCLOAK_REALM": REALM,
        "PYFLY_BATON_KEYCLOAK_CLIENT_ID": "baton-resource",
        "PYFLY_BATON_KEYCLOAK_CLIENT_SECRET": keycloak.resource_secret,
        # Connectors need baton's broker before the server starts (ADR 0049 decision 13).
        "PYFLY_BATON_BROKER_CLIENT_SECRET": keycloak.broker_secret,
        "PYFLY_BATON_BROKER_REDIRECT_URI": f"{keycloak.issuer}/broker/baton/endpoint",
        "PYFLY_BATON_BROKER_SIGNING_KEYS": f"oauth-suite={_broker_key()}",
        "PYFLY_BATON_BROKER_ACTIVE_SIGNING_KEY": "oauth-suite",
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


def _broker_key() -> str:
    """A P-256 key for the broker's ring, drawn per module, as base64url PKCS#8 DER."""
    # The broker's signing keys are P-256 by contract (ES256).
    # nosemgrep: python.cryptography.security.insufficient-ec-key-size.insufficient-ec-key-size
    der = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return base64.urlsafe_b64encode(der).rstrip(b"=").decode("ascii")


@pytest.fixture(scope="module")
def pyfly_application(environment: None) -> PyFlyApplication:
    return PyFlyApplication(BatonApplication, config_path=configuration_path())


def listening_host(platform: str = sys.platform) -> str:
    """Where the suite's server listens. Keycloak's container calls the broker's token and key endpoints at
    ``host.docker.internal``: Docker Desktop and Colima forward that name to the host's loopback, while a Linux engine
    (the CI runner) maps it to the bridge gateway, which reaches a server listening on every address only."""
    return "127.0.0.1" if platform == "darwin" else "0.0.0.0"  # noqa: S104


@asynccontextmanager
async def serving(app: Any, port: int, host: str) -> AsyncIterator[str]:
    """``app`` on Uvicorn at ``host:port``, lifespan included, until the block ends; answers its loopback URL."""
    server = uvicorn.Server(
        uvicorn.Config(app, host=host, port=port, lifespan="on", log_level="warning", access_log=False)
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done():
                task.result()  # raises what stopped the server
                raise RuntimeError("Uvicorn stopped before it started")
            await asyncio.sleep(0.005)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def application(pyfly_application: PyFlyApplication, port: int) -> AsyncIterator[str]:
    async with serving(create_application(pyfly_application), port, listening_host()) as url:
        yield url


@pytest.fixture(scope="module")
def context(pyfly_application: PyFlyApplication, application: str) -> ApplicationContext:
    """The running server's beans, for driving a service the way its handler does."""
    return pyfly_application.context


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def organization(
    deployment: BatonDatabase, keycloak: RealmUnderTest, ana_person: Person, application: str
) -> Organization:
    """The deployment's one organization; its member Ana signs in as the provider's ``ana``; Claude connectors on."""
    org = await create_organization(deployment)
    async with deployment.transaction("baton_app", org.id) as connection:
        await link_deployment_identity(connection, org.id, org.member_id, keycloak.people_issuer, ana_person.subject)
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
