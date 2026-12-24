"""Fixtures of organization sign-in: the emulation realms, a DNS server for domain records, and a deployment per
scenario.

The realms of ADR 0049 decision 15 are imported into the suite's Keycloak (``keycloak_server`` of e2e/conftest.py), one
session fixture per realm. Each scenario runs on a deployment of its own: a baton server on a clone of one migrated
template database, whose deployment provider is the ``operator`` realm, with the test profile's emulation settings
(the Entra ID authority and the Google issuer map to the stand-in realms, their loopback host is allowed as an issuer,
and domain lookups go to the DNS server here). A domain belongs to one organization of a deployment (R61.5), and a
person of several organizations needs the chooser (D160), so one deployment per scenario keeps every scenario from
meeting another's people, providers and domains.

``broker_deployment`` adds the chat connectors (ADR 0049 decision 13): the federated ``baton`` realm imported for its
server, whose one identity provider is that server's broker. Keycloak calls the broker's token and key endpoints from
its container, at the realm's back channel (``BATON_BACK_CHANNEL_URL``: the host as the container reaches it); the
browser and the ID token's issuer keep the public URL.
"""

from __future__ import annotations

import base64
import secrets
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from e2e.harness.keycloak import DOCKER_HOST_NAME, Keycloak
from e2e.harness.postgres import BatonDatabase, Database, PostgresEndpoint
from e2e.harness.processes import free_port
from e2e.harness.server import BatonServer, ServerSettings, base_environment
from e2e.org_sign_in.realms import (
    TENANT_ACME,
    TENANT_OTHER,
    EmulationRealm,
    EmulationValues,
    delete_realm,
    import_realm,
)
from e2e.org_sign_in.txt_dns import TxtServer, txt_server
from e2e.org_sign_in.world import Invitee, Organization, build_organization


@pytest.fixture(scope="session")
def emulation_values() -> EmulationValues:
    """The sign-in server's origin (its port chosen now, so the realms register its callback; every scenario's server
    listens there in turn) and the accounts' password and OTP secret."""
    return EmulationValues(public_url=f"http://127.0.0.1:{free_port()}")


def _realm(keycloak: Keycloak, name: str, values: EmulationValues) -> Iterator[EmulationRealm]:
    realm = import_realm(keycloak, name, values)
    yield realm
    delete_realm(realm)


@pytest.fixture(scope="session")
def operator_realm(keycloak_server: Keycloak, emulation_values: EmulationValues) -> Iterator[EmulationRealm]:
    yield from _realm(keycloak_server, "operator", emulation_values)


@pytest.fixture(scope="session")
def entra_acme_realm(keycloak_server: Keycloak, emulation_values: EmulationValues) -> Iterator[EmulationRealm]:
    yield from _realm(keycloak_server, TENANT_ACME, emulation_values)


@pytest.fixture(scope="session")
def entra_other_realm(keycloak_server: Keycloak, emulation_values: EmulationValues) -> Iterator[EmulationRealm]:
    yield from _realm(keycloak_server, TENANT_OTHER, emulation_values)


@pytest.fixture(scope="session")
def google_realm(keycloak_server: Keycloak, emulation_values: EmulationValues) -> Iterator[EmulationRealm]:
    yield from _realm(keycloak_server, "google", emulation_values)


@pytest.fixture(scope="session")
def acme_oidc_realm(keycloak_server: Keycloak, emulation_values: EmulationValues) -> Iterator[EmulationRealm]:
    yield from _realm(keycloak_server, "acme-oidc", emulation_values)


@pytest.fixture(scope="session")
def dns() -> Iterator[TxtServer]:
    with txt_server() as server:
        yield server


@pytest.fixture(scope="session")
def sign_in_template(postgres: PostgresEndpoint, artifacts: Path) -> Iterator[BatonDatabase]:
    """Installed and migrated once; never served, so each scenario clones it (``CREATE DATABASE … TEMPLATE``)."""
    database = BatonDatabase.prepare(postgres, environment=base_environment(), log=artifacts / "sign-in-migrations.log")
    yield database
    database.drop()


@dataclass(frozen=True)
class Deployment:
    settings: ServerSettings
    database: BatonDatabase
    server: BatonServer


def _clone(postgres: PostgresEndpoint, template: BatonDatabase) -> BatonDatabase:
    name = f"baton_e2e_sign_in_{secrets.token_hex(6)}"
    admin = Database(postgres, postgres.admin_database)
    # A clone named from secrets.token_hex and the harness's own template; an identifier cannot be a bound parameter.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    admin.execute(  # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query
        f'CREATE DATABASE "{name}" TEMPLATE "{template.name}"'
    )
    return BatonDatabase(postgres, name)


def secrets_key_ring() -> dict[str, str]:
    """A key ring for the secret store, drawn per run (ADR 0049 decision 8): one key ``k1`` of 32 random bytes in
    unpadded base64url (43 characters), active. Without it createIdentityProvider answers 503: no key ring."""
    key = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    return {"PYFLY_BATON_SECRETS_KEYS": f"k1={key}", "PYFLY_BATON_SECRETS_ACTIVE_KEY": "k1"}


@pytest.fixture(scope="session")
def key_ring() -> dict[str, str]:
    return secrets_key_ring()


@pytest.fixture
def deployment(
    request: pytest.FixtureRequest,
    postgres: PostgresEndpoint,
    sign_in_template: BatonDatabase,
    keycloak_server: Keycloak,
    operator_realm: EmulationRealm,
    emulation_values: EmulationValues,
    dns: TxtServer,
    key_ring: dict[str, str],
    artifacts: Path,
) -> Iterator[Deployment]:
    """The scenario's deployment, which trusts ``X-Forwarded-For`` from loopback: each person's browser names its own
    address there (``own_browser``), as on their own machines."""
    yield from _deployment(
        request, postgres, sign_in_template, keycloak_server, operator_realm, emulation_values, dns, key_ring, artifacts
    )


PROXY_ADDRESS = "10.255.255.1"
"""The one trusted proxy of ``deployment_behind_a_proxy``: an address no request of the suite comes from."""


@pytest.fixture
def deployment_behind_a_proxy(
    request: pytest.FixtureRequest,
    postgres: PostgresEndpoint,
    sign_in_template: BatonDatabase,
    keycloak_server: Keycloak,
    operator_realm: EmulationRealm,
    emulation_values: EmulationValues,
    dns: TxtServer,
    key_ring: dict[str, str],
    artifacts: Path,
) -> Iterator[Deployment]:
    """The scenario's deployment behind a load balancer at ``PROXY_ADDRESS``, its only trusted proxy: a request from
    loopback (another process on the replica's host) is its own client, whatever ``X-Forwarded-For`` it names."""
    yield from _deployment(
        request,
        postgres,
        sign_in_template,
        keycloak_server,
        operator_realm,
        emulation_values,
        dns,
        key_ring,
        artifacts,
        trusted_proxies=PROXY_ADDRESS,
    )


def _deployment(
    request: pytest.FixtureRequest,
    postgres: PostgresEndpoint,
    sign_in_template: BatonDatabase,
    keycloak_server: Keycloak,
    operator_realm: EmulationRealm,
    emulation_values: EmulationValues,
    dns: TxtServer,
    key_ring: dict[str, str],
    artifacts: Path,
    *,
    trusted_proxies: str = "127.0.0.1",
) -> Iterator[Deployment]:
    database = _clone(postgres, sign_in_template)
    keycloak_host = urlsplit(keycloak_server.base_url).hostname or "127.0.0.1"
    settings = ServerSettings(
        database_url=database.app_url,
        port=urlsplit(emulation_values.public_url).port or 0,
        oidc_issuer=operator_realm.issuer,
        oidc_client_id=operator_realm.client_id,
        oidc_client_secret=operator_realm.client_secret,
        trusted_proxies=trusted_proxies,
        checkpoint_sink=artifacts / f"sign-in-checkpoints-{database.name}",
        extra={
            # ADR 0049 decision 15: the kinds' issuers, in the test profile only.
            "PYFLY_BATON_IDENTITY_EMULATION_ENTRA_AUTHORITY": f"{keycloak_server.base_url}/realms",
            "PYFLY_BATON_IDENTITY_EMULATION_GOOGLE_ISSUER": keycloak_server.issuer("google"),
            # The stand-ins answer over plain http on loopback: allowed as issuers and as private hosts in tests only.
            "PYFLY_BATON_IDENTITY_EMULATION_INSECURE_ISSUERS": keycloak_host,
            "PYFLY_BATON_IDENTITY_PRIVATE_ISSUERS": keycloak_host,
            # Domain records come from the scenario's DNS server (ADR 0049 decision 14).
            "PYFLY_BATON_IDENTITY_DNS_NAMESERVERS": dns.address,
            # Client secrets are sealed under this run's key ring.
            **key_ring,
        },
    )
    try:
        with BatonServer(settings, log=artifacts / f"sign-in-server-{request.node.name}.log") as server:
            yield Deployment(settings, database, server)
    finally:
        database.drop()
        dns.clear()  # the records of this scenario's organizations end with it


ACME_PEOPLE = (
    Invitee("lea", "lea", "member", "Payments", "lead"),
    Invitee("ana", "ana", "member", "Payments", "member"),
    Invitee("ben", "ben", "member", "Payments", "member"),
)


@pytest.fixture
def acme_org(deployment: Deployment, operator_realm: EmulationRealm) -> Organization:
    """Acme: Omar Haddad its admin; Payments led by Lea Park with Ana Ruiz and Ben Okafor; Ledger empty. Everyone
    signed in once through the deployment provider."""
    return build_organization(
        deployment.settings,
        operator_realm,
        name="Acme",
        admin=("omar", "omar"),
        teams=("Payments", "Ledger"),
        invitees=ACME_PEOPLE,
    )


@pytest.fixture
def lumen_org(deployment: Deployment, operator_realm: EmulationRealm) -> Organization:
    """Lumen Research, a research agency: Priya Shah its admin, through the deployment provider."""
    return build_organization(
        deployment.settings,
        operator_realm,
        name="Lumen Research",
        admin=("priya", "priya"),
        teams=("Research",),
        invitees=(),
    )


@dataclass(frozen=True)
class BrokerDeployment:
    settings: ServerSettings
    database: BatonDatabase
    server: BatonServer
    keycloak: Keycloak
    realm: str

    @property
    def server_url(self) -> str:
        return self.settings.public_url

    @property
    def realm_issuer(self) -> str:
        return self.keycloak.issuer(self.realm)


def _broker_key() -> str:
    """A P-256 private key in unpadded base64url PKCS#8 DER, as ``baton.broker.signing-keys`` takes it."""
    # The broker's signing keys are P-256 by contract (ES256, ADR 0053).
    # nosemgrep: python.cryptography.security.insufficient-ec-key-size.insufficient-ec-key-size
    der = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return base64.urlsafe_b64encode(der).rstrip(b"=").decode("ascii")


@pytest.fixture
def broker_deployment(
    request: pytest.FixtureRequest,
    postgres: PostgresEndpoint,
    sign_in_template: BatonDatabase,
    keycloak_server: Keycloak,
    operator_realm: EmulationRealm,
    emulation_values: EmulationValues,
    key_ring: dict[str, str],
    artifacts: Path,
) -> Iterator[BrokerDeployment]:
    """A deployment whose MCP authorization server is the federated baton realm: the realm of
    deploy/keycloak/realm-baton.json imported for this server (its back channel the host as Keycloak's container
    reaches it), and the server's broker, connectors and Keycloak admin client set to match."""
    database = _clone(postgres, sign_in_template)
    port = urlsplit(emulation_values.public_url).port or 0
    values = {
        "BATON_BACK_CHANNEL_URL": f"http://{DOCKER_HOST_NAME}:{port}",
        "BATON_BROKER_CLIENT_SECRET": secrets.token_urlsafe(32),
        "BATON_RESOURCE_CLIENT_SECRET": secrets.token_urlsafe(32),
    }
    realm = keycloak_server.import_baton_realm(
        emulation_values.public_url, name=f"baton-{secrets.token_hex(3)}", values=values
    )
    issuer = keycloak_server.issuer(realm)
    # Docker Desktop and Colima forward host.docker.internal to the host's loopback; a Linux engine reaches the host
    # through its bridge, so the server listens there too.
    host = {} if sys.platform == "darwin" else {"PYFLY_SERVER_HOST": "0.0.0.0"}  # noqa: S104
    settings = ServerSettings(
        database_url=database.app_url,
        port=port,
        oidc_issuer=operator_realm.issuer,
        oidc_client_id=operator_realm.client_id,
        oidc_client_secret=operator_realm.client_secret,
        checkpoint_sink=artifacts / f"broker-checkpoints-{database.name}",
        extra={
            **host,
            "PYFLY_BATON_BROKER_CLIENT_SECRET": values["BATON_BROKER_CLIENT_SECRET"],
            "PYFLY_BATON_BROKER_REDIRECT_URI": f"{issuer}/broker/baton/endpoint",
            "PYFLY_BATON_BROKER_SIGNING_KEYS": f"e2e={_broker_key()}",
            "PYFLY_BATON_BROKER_ACTIVE_SIGNING_KEY": "e2e",
            "PYFLY_BATON_MCP_OAUTH_ENABLED": "true",
            "PYFLY_BATON_MCP_OAUTH_ISSUER": issuer,
            "PYFLY_BATON_KEYCLOAK_BASE_URL": keycloak_server.base_url,
            "PYFLY_BATON_KEYCLOAK_REALM": realm,
            "PYFLY_BATON_KEYCLOAK_CLIENT_ID": "baton-resource",
            "PYFLY_BATON_KEYCLOAK_CLIENT_SECRET": values["BATON_RESOURCE_CLIENT_SECRET"],
            **key_ring,
        },
    )
    try:
        with BatonServer(settings, log=artifacts / f"broker-server-{request.node.name}.log") as server:
            yield BrokerDeployment(settings, database, server, keycloak_server, realm)
    finally:
        database.drop()
        keycloak_server.delete_realm(realm)


@pytest.fixture
def broker_acme(broker_deployment: BrokerDeployment, operator_realm: EmulationRealm) -> Organization:
    """Acme on the broker's deployment: Omar its admin, Ana and Ben in Payments, each signed in once."""
    return build_organization(
        broker_deployment.settings,
        operator_realm,
        name="Acme",
        admin=("omar", "omar"),
        teams=("Payments",),
        invitees=ACME_PEOPLE[1:],
    )
