"""The baton server's typed properties: the ``baton.*`` keys of ``pyfly.yaml`` and its profiles, bound by pyfly
(``@config_properties``), with every key also read from the environment as ``PYFLY_<KEY>`` (12-factor:
``baton.public-url`` from ``PYFLY_BATON_PUBLIC_URL``).

Profiles: ``dev`` and ``test`` allow a plain-HTTP loopback origin, where the console cookies drop the ``__Host-``
prefix and ``Secure`` (browsers refuse them without TLS); ``prod`` requires HTTPS, always uses them, and needs the
identity provider and the secret store's key ring; it refuses the identity provider emulation (ADR 0049 decision 15,
D307). A value the server cannot run with stops it at startup, naming the key.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import re
from pathlib import Path
from typing import Literal, Self, cast
from urllib.parse import urlsplit

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pyfly.container import component
from pyfly.core import config_properties

_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
# The repository's contracts/ folder, for development and tests (packages/server/src/baton_server/configuration.py).
REPOSITORY_CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"
# The documents the server reads at run time: files, then folders.
CONTRACT_FILES = ("openapi.yaml", "mcp-tools.json", "events.md")
CONTRACT_FOLDERS = ("schemas", "playbooks")
_HOST = re.compile(r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")
_KEY_ID = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
_BASE64URL = re.compile(r"^[A-Za-z0-9_-]+$")
_EMULATION_SPLITS = {
    "entra": ("authority", "entra_authority"),
    "google": ("issuer", "google_issuer"),
    "insecure": ("issuers", "insecure_issuers"),
}
SECRET_KEY_BYTES = 32
# What `ng build console` writes in the repository's console/ workspace, which the dev profile serves when unset.
REPOSITORY_CONSOLE = Path(__file__).resolve().parents[4] / "console" / "dist" / "console" / "browser"


_METHOD = re.compile(r"^[A-Za-z0-9_.:/-]{1,200}$")


class SecondFactorProperties(BaseModel):
    """``baton.oidc.second-factor.*``: what shows a second factor in the deployment provider's ID token, for a
    break-glass sign-in (ADR 0049 decision 9, RFC 8176). ``acr`` values are also sent as ``acr_values``."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    amr: tuple[str, ...] = ("mfa", "otp", "hwk", "swk")
    acr: tuple[str, ...] = ()

    @field_validator("amr", "acr", mode="before")
    @classmethod
    def _listed(cls, value: object) -> object:
        """A comma-separated environment value or a list; every entry a method or level name, none empty."""
        if isinstance(value, str):
            value = [part.strip() for part in value.split(",") if part.strip()]
        return value

    @model_validator(mode="after")
    def _names(self) -> Self:
        for name in (*self.amr, *self.acr):
            if not _METHOD.fullmatch(name):
                raise ValueError("baton.oidc.second-factor values are method or level names")
        if not self.amr and not self.acr:
            raise ValueError("baton.oidc.second-factor needs at least one amr or acr value")
        return self


class OidcProperties(BaseModel):
    """``baton.oidc.*``: the console's OpenID Connect client at the identity provider (D37)."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    issuer: str | None = None
    client_id: str | None = None
    client_secret: SecretStr | None = None
    provider_name: str | None = None
    """What the console's sign-in button names (``Meta.auth.identity_provider_name``), such as "Acme sign-in"."""
    second_factor: SecondFactorProperties = Field(default_factory=SecondFactorProperties)

    @field_validator("issuer", "client_id", "client_secret", "provider_name", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _all_or_none(self) -> Self:
        given = (self.issuer, self.client_id, self.client_secret)
        if any(value is not None for value in given) and not all(value is not None for value in given):
            raise ValueError("baton.oidc needs issuer, client-id and client-secret together")
        return self

    @property
    def configured(self) -> bool:
        return self.issuer is not None


class CheckpointSinkProperties(BaseModel):
    """``baton.checkpoint-sink.*``: where journal checkpoints are archived outside the database (R9.12)."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    kind: Literal["none", "directory"] = "none"
    directory: str | None = None

    @model_validator(mode="after")
    def _directory_needs_a_path(self) -> Self:
        if self.kind == "directory" and not (self.directory or "").strip():
            raise ValueError("baton.checkpoint-sink.directory is required when kind is directory")
        return self


class GeoProperties(BaseModel):
    """``baton.geo.*``: the proxy header that carries the caller's country, when one is trusted."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    country_header: str | None = None

    @field_validator("country_header", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value


class ContractsProperties(BaseModel):
    """``baton.contracts.*``: the folder of the contract documents the server reads (the MCP catalog, the registry's
    built-in documents). An image copies them read-only to ``/app/contracts`` and sets ``BATON_CONTRACTS_DIR``;
    unset, the repository's ``contracts/`` folder is used (D108)."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    dir: str | None = None

    @field_validator("dir", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _every_document_is_there(self) -> Self:
        folder = self.folder
        if not folder.is_dir():
            raise ValueError(f"baton.contracts.dir {folder} is not a folder")
        for name in CONTRACT_FILES:
            if not (folder / name).is_file():
                raise ValueError(f"baton.contracts.dir {folder} has no {name}")
        for name in CONTRACT_FOLDERS:
            if not (folder / name).is_dir():
                raise ValueError(f"baton.contracts.dir {folder} has no {name} folder")
        return self

    @property
    def folder(self) -> Path:
        return Path(self.dir.strip()) if self.dir is not None else REPOSITORY_CONTRACTS


class ConsoleProperties(BaseModel):
    """``baton.console.*``: the folder of the built console the server serves under ``/`` (ADR 0018), the output of
    ``ng build console``. An image copies the build read-only to ``/app/console`` and sets
    ``PYFLY_BATON_CONSOLE_DIR``; blank turns the console off. Unset, the dev profile serves the repository's
    ``console/dist/console/browser`` once it is built, and the other profiles serve no console."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    dir: str | None = None

    @model_validator(mode="after")
    def _a_built_console(self) -> Self:
        if self.dir is not None and self.dir.strip():
            folder = Path(self.dir.strip())
            if not (folder / "index.html").is_file():
                raise ValueError(f"baton.console.dir {folder} has no index.html: point it at the built console")
        return self


def _entries(value: object) -> tuple[str, ...]:
    """A list from YAML, or a comma-separated string from the environment."""
    items = value if isinstance(value, list | tuple) else str(value or "").split(",")
    return tuple(str(item).strip() for item in items if str(item).strip())


def _hosts(value: object, key: str) -> tuple[str, ...]:
    hosts: list[str] = []
    for entry in _entries(value):
        host = entry.lower().strip("[]")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if not _HOST.fullmatch(host):
                raise ValueError(f"{key} holds {entry!r}, which is not a host name or an IP address") from None
        hosts.append(host)
    return tuple(hosts)


def _origin_url(value: str, key: str) -> str:
    parts = urlsplit(value.strip())
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.query or parts.fragment:
        raise ValueError(f"{key} is an absolute URL such as http://127.0.0.1:8080/realms")
    return value.strip().rstrip("/")


class EmulationProperties(BaseModel):
    """``baton.identity.emulation.*``: Keycloak realms standing in for Entra ID and Google Workspace in the dev and
    test profiles (ADR 0049 decision 15). The prod profile refuses every one of them."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    """A misspelled ``baton.identity.emulation.*`` key is refused instead of ignored, so the prod profile's refusal
    of every emulation setting cannot be slipped past with a typo."""

    entra_authority: str | None = None
    """``http://127.0.0.1:8080/realms``: a tenant's issuer is ``<authority>/<tenant id>``."""
    google_issuer: str | None = None
    insecure_issuers: tuple[str, ...] = ()
    """Hosts whose issuers may use plain HTTP (the Keycloak of the dev stack and the end-to-end suite)."""

    @model_validator(mode="before")
    @classmethod
    def _environment_splits(cls, data: object) -> object:
        """An environment variable such as ``BATON_IDENTITY_EMULATION_ENTRA_AUTHORITY`` also reaches the model split
        at every underscore (``entra: {authority: …}``); that echo of a known key is folded into it, so only a key
        no setting names is refused."""
        if not isinstance(data, dict):
            return data
        folded = dict(cast("dict[str, object]", data))
        for head, (tail, name) in _EMULATION_SPLITS.items():
            part = folded.get(head)
            if isinstance(part, dict) and set(cast("dict[str, object]", part)) == {tail}:
                folded.pop(head)
                folded.setdefault(name, cast("dict[str, object]", part)[tail])
        return folded

    @field_validator("entra_authority", "google_issuer", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("entra_authority", mode="after")
    @classmethod
    def _authority(cls, value: str | None) -> str | None:
        return _origin_url(value, "baton.identity.emulation.entra-authority") if value is not None else None

    @field_validator("google_issuer", mode="after")
    @classmethod
    def _google(cls, value: str | None) -> str | None:
        return _origin_url(value, "baton.identity.emulation.google-issuer") if value is not None else None

    @field_validator("insecure_issuers", mode="before")
    @classmethod
    def _insecure(cls, value: object) -> tuple[str, ...]:
        return _hosts(value, "baton.identity.emulation.insecure-issuers")

    @property
    def configured(self) -> bool:
        return self.entra_authority is not None or self.google_issuer is not None or bool(self.insecure_issuers)


class DnsProperties(BaseModel):
    """``baton.identity.dns.*``: the resolvers ``verifyDomain`` asks for TXT records (``host`` or ``host:port``,
    ``[v6]:port``); empty, the system's ``/etc/resolv.conf``."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    nameservers: tuple[tuple[str, int], ...] = ()

    @field_validator("nameservers", mode="before")
    @classmethod
    def _servers(cls, value: object) -> tuple[tuple[str, int], ...]:
        servers: list[tuple[str, int]] = []
        for entry in _entries(value):
            host, port = entry, 53
            if entry.startswith("["):
                host, _, rest = entry[1:].partition("]")
                if rest:
                    port = int(rest.removeprefix(":")) if rest.removeprefix(":").isdigit() else -1
            elif entry.count(":") == 1:
                host, _, text = entry.partition(":")
                port = int(text) if text.isdigit() else -1
            try:
                address = str(ipaddress.ip_address(host))
            except ValueError:
                raise ValueError(
                    f"baton.identity.dns.nameservers holds {entry!r}, which is not an IP address"
                ) from None
            if not 1 <= port <= 65535:
                raise ValueError(f"baton.identity.dns.nameservers holds {entry!r}, whose port is not 1 to 65535")
            servers.append((address, port))
        return tuple(servers)


class IdentityProperties(BaseModel):
    """``baton.identity.*``: organization sign-in (ADR 0049)."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    private_issuers: tuple[str, ...] = ()
    """Hosts of organization issuers that may resolve to private, unique local or loopback addresses (an operator's
    choice for a provider on its own network); metadata and link-local addresses stay refused."""
    emulation: EmulationProperties = Field(default_factory=EmulationProperties)
    dns: DnsProperties = Field(default_factory=DnsProperties)

    @field_validator("private_issuers", mode="before")
    @classmethod
    def _private(cls, value: object) -> tuple[str, ...]:
        return _hosts(value, "baton.identity.private-issuers")


def _secret_key(kid: str, value: str) -> bytes:
    """A key of the ring: strict base64url (an invalid character is refused, never dropped), 32 bytes."""
    text = value.strip().rstrip("=")
    if not _BASE64URL.fullmatch(text):
        raise ValueError(f"baton.secrets.keys: the key {kid} is not base64url")
    try:
        key = base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(f"baton.secrets.keys: the key {kid} is not base64url") from None
    if len(key) != SECRET_KEY_BYTES:
        raise ValueError(f"baton.secrets.keys: the key {kid} is not 32 bytes")
    return key


class SecretsProperties(BaseModel):
    """``baton.secrets.*``: the key ring of the secret store (ADR 0049 decision 8, D292): ``keys`` names each key id
    with 32 random bytes in base64url (``k2026=<43 characters>,k2027=…`` from the environment), and
    ``active-key`` the id new secrets are sealed with. The keys never reach ``repr`` or a log."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    keys: dict[str, SecretStr] = Field(default_factory=dict, repr=False)
    active_key: str | None = None

    @field_validator("keys", mode="before")
    @classmethod
    def _ring(cls, value: object) -> object:
        if isinstance(value, str):
            ring: dict[str, str] = {}
            for entry in _entries(value):
                kid, separator, key = entry.partition("=")
                if not separator:
                    raise ValueError("baton.secrets.keys is key-id=base64url pairs separated by commas")
                if kid.strip() in ring:
                    raise ValueError(f"baton.secrets.keys names the key id {kid.strip()} twice")
                ring[kid.strip()] = key.strip()
            return ring
        return value if value is not None else {}

    @field_validator("active_key", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _a_usable_ring(self) -> Self:
        for kid, key in self.keys.items():
            if not _KEY_ID.fullmatch(kid):
                raise ValueError("baton.secrets.keys: a key id is 1 to 40 letters, digits, dots, dashes or underscores")
            _secret_key(kid, key.get_secret_value())
        if (self.active_key is None) != (not self.keys):
            raise ValueError("baton.secrets needs keys and active-key together")
        if self.active_key is not None and self.active_key not in self.keys:
            raise ValueError("baton.secrets.active-key names no key of baton.secrets.keys")
        return self

    @property
    def configured(self) -> bool:
        return self.active_key is not None

    def key_ring(self) -> dict[str, bytes]:
        """The keys by id, decoded (for the secret store only)."""
        return {kid: _secret_key(kid, key.get_secret_value()) for kid, key in self.keys.items()}


BROKER_SECRET_MIN = 32


def _broker_key(kid: str, value: str) -> ec.EllipticCurvePrivateKey:
    """A key of the broker's ring: strict base64url of a PKCS#8 DER private key on P-256 (ES256 only)."""
    text = value.strip().rstrip("=")
    if not _BASE64URL.fullmatch(text):
        raise ValueError(f"baton.broker.signing-keys: the key {kid} is not base64url")
    try:
        der = base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
        key = serialization.load_der_private_key(der, password=None)
    except (binascii.Error, ValueError, TypeError, UnsupportedAlgorithm):
        raise ValueError(f"baton.broker.signing-keys: the key {kid} is not a PKCS#8 private key") from None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError(f"baton.broker.signing-keys: the key {kid} is not a P-256 key (ES256)")
    return key


class BrokerProperties(BaseModel):
    """``baton.broker.*``: baton's broker for the MCP authorization server (ADR 0049 decision 13). It signs people in
    for exactly one confidential client, Keycloak's ``baton-broker``: ``client-secret`` is the secret the realm holds
    too (at least 32 characters), ``redirect-uri`` the realm's broker endpoint
    (``https://<keycloak>/realms/<realm>/broker/baton/endpoint``), exactly. ``signing-keys`` is the ID tokens' key
    ring, ``kid=<base64url PKCS#8 DER of a P-256 key>`` pairs separated by commas, and ``active-signing-key`` the id
    that signs; every key of the ring is published, so a new key is added at least 10 minutes before it becomes active
    and a retired key stays at least 15 minutes after it last signed (deploy/keycloak/README.md). Every value is set
    together or none is; the keys and the secret never reach ``repr`` or a log."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    client_secret: SecretStr | None = Field(default=None, repr=False)
    redirect_uri: str | None = None
    signing_keys: dict[str, SecretStr] = Field(default_factory=dict, repr=False)
    active_signing_key: str | None = None

    @field_validator("client_secret", "redirect_uri", "active_signing_key", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("redirect_uri", mode="after")
    @classmethod
    def _an_endpoint(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value.strip())
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.query or parts.fragment:
            raise ValueError("baton.broker.redirect-uri is the realm's broker endpoint, an absolute URL")
        if parts.scheme == "http" and parts.hostname not in _LOOPBACK_HOSTS:
            raise ValueError("baton.broker.redirect-uri uses HTTPS except for a loopback host")
        return value.strip()

    @field_validator("signing_keys", mode="before")
    @classmethod
    def _ring(cls, value: object) -> object:
        if isinstance(value, str):
            ring: dict[str, str] = {}
            for entry in _entries(value):
                kid, separator, key = entry.partition("=")
                if not separator:
                    raise ValueError("baton.broker.signing-keys is key-id=base64url pairs separated by commas")
                if kid.strip() in ring:
                    raise ValueError(f"baton.broker.signing-keys names the key id {kid.strip()} twice")
                ring[kid.strip()] = key.strip()
            return ring
        return value if value is not None else {}

    @model_validator(mode="after")
    def _all_or_none(self) -> Self:
        for kid, key in self.signing_keys.items():
            if not _KEY_ID.fullmatch(kid):
                raise ValueError(
                    "baton.broker.signing-keys: a key id is 1 to 40 letters, digits, dots, dashes or underscores"
                )
            _broker_key(kid, key.get_secret_value())
        given = (self.client_secret, self.redirect_uri, self.active_signing_key, self.signing_keys or None)
        if any(value is not None for value in given) and not all(value is not None for value in given):
            raise ValueError(
                "baton.broker needs client-secret, redirect-uri, signing-keys and active-signing-key together"
            )
        if self.client_secret is not None and len(self.client_secret.get_secret_value()) < BROKER_SECRET_MIN:
            raise ValueError(f"baton.broker.client-secret has at least {BROKER_SECRET_MIN} characters")
        if self.active_signing_key is not None and self.active_signing_key not in self.signing_keys:
            raise ValueError("baton.broker.active-signing-key names no key of baton.broker.signing-keys")
        return self

    @property
    def configured(self) -> bool:
        return self.active_signing_key is not None

    def key_ring(self) -> dict[str, ec.EllipticCurvePrivateKey]:
        """The signing keys by id, loaded (for the broker's signer only)."""
        return {kid: _broker_key(kid, key.get_secret_value()) for kid, key in self.signing_keys.items()}


@component
@config_properties("baton")
class BatonProperties(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    profile: Literal["dev", "test", "prod"] = "prod"
    public_url: str
    oidc: OidcProperties = Field(default_factory=OidcProperties)
    trusted_proxies: str = ""
    checkpoint_sink: CheckpointSinkProperties = Field(default_factory=CheckpointSinkProperties)
    geo: GeoProperties = Field(default_factory=GeoProperties)
    contracts: ContractsProperties = Field(default_factory=ContractsProperties)
    console: ConsoleProperties = Field(default_factory=ConsoleProperties)
    identity: IdentityProperties = Field(default_factory=IdentityProperties)
    secrets: SecretsProperties = Field(default_factory=SecretsProperties)
    broker: BrokerProperties = Field(default_factory=BrokerProperties)

    @field_validator("public_url", mode="after")
    @classmethod
    def _an_origin(cls, value: str) -> str:
        value = value.strip()
        parts = urlsplit(value)
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.path not in ("", "/") or parts.query:
            raise ValueError("baton.public-url is an origin such as https://baton.example.org")
        return value.rstrip("/")

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def _proxies(cls, value: object) -> str:
        entries = value if isinstance(value, list) else str(value or "").split(",")
        for entry in (str(item).strip() for item in entries):
            if entry:
                try:
                    ipaddress.ip_address(entry)
                except ValueError as error:
                    raise ValueError(f"baton.trusted-proxies holds {entry!r}, which is not an IP address") from error
        return ",".join(str(item).strip() for item in entries if str(item).strip())

    @model_validator(mode="after")
    def _fits_the_profile(self) -> Self:
        parts = urlsplit(self.public_url)
        if parts.scheme == "http" and (self.profile == "prod" or parts.hostname not in _LOOPBACK_HOSTS):
            raise ValueError("baton.public-url uses HTTPS except for a loopback origin in the dev and test profiles")
        if self.profile == "prod" and not self.oidc.configured:
            raise ValueError("the prod profile needs baton.oidc.issuer, client-id and client-secret")
        if self.profile == "prod" and self.identity.emulation.configured:
            raise ValueError("the prod profile refuses baton.identity.emulation: no stand-in may speak for a provider")
        if self.profile == "prod" and not self.secrets.configured:
            raise ValueError("the prod profile needs the secret store's key ring: baton.secrets.keys and active-key")
        return self

    @property
    def secure_origin(self) -> bool:
        return urlsplit(self.public_url).scheme == "https"

    @property
    def cookie_name(self) -> str:
        return "__Host-baton_session" if self.secure_origin else "baton_session"

    @property
    def csrf_cookie_name(self) -> str:
        return "__Host-baton_csrf" if self.secure_origin else "baton_csrf"

    @property
    def contracts_dir(self) -> Path:
        """The folder of the contract documents (``mcp-tools.json``, ``openapi.yaml``, ``schemas/``, ``playbooks/``)."""
        return self.contracts.folder

    @property
    def console_dir(self) -> Path | None:
        """The folder of the built console to serve under ``/``, or ``None`` when the server serves no console."""
        configured = self.console.dir
        if configured is None:
            built = self.profile == "dev" and (REPOSITORY_CONSOLE / "index.html").is_file()
            return REPOSITORY_CONSOLE if built else None
        return Path(configured.strip()) if configured.strip() else None

    @property
    def mcp_resource(self) -> str:
        return self.public_url + "/mcp"

    @property
    def device_verification_uri(self) -> str:
        return self.public_url + "/device"

    @property
    def callback_uri(self) -> str:
        return self.public_url + "/auth/callback"

    @property
    def broker_issuer(self) -> str:
        """The issuer of the broker's ID tokens (ADR 0049 decision 13)."""
        return self.public_url + "/auth/broker"

    @property
    def trusted_proxy_addresses(self) -> frozenset[str]:
        return frozenset(str(ipaddress.ip_address(entry)) for entry in self.trusted_proxies.split(",") if entry)
