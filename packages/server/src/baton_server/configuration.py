"""The baton server's typed properties: the ``baton.*`` keys of ``pyfly.yaml`` and its profiles, bound by pyfly
(``@config_properties``), with every key also read from the environment as ``PYFLY_<KEY>`` (12-factor:
``baton.public-url`` from ``PYFLY_BATON_PUBLIC_URL``).

Profiles: ``dev`` and ``test`` allow a plain-HTTP loopback origin, where the console cookies drop the ``__Host-``
prefix and ``Secure`` (browsers refuse them without TLS); ``prod`` requires HTTPS, always uses them, and needs the
identity provider. A value the server cannot run with stops it at startup, naming the key.
"""

from __future__ import annotations

import ipaddress
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pyfly.container import component
from pyfly.core import config_properties

_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
# The repository's contracts/ folder, for development and tests (packages/server/src/baton_server/configuration.py).
REPOSITORY_CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"
# The documents the server reads at run time: files, then folders.
CONTRACT_FILES = ("openapi.yaml", "mcp-tools.json", "events.md")
CONTRACT_FOLDERS = ("schemas", "playbooks")
# What `ng build console` writes in the repository's console/ workspace, which the dev profile serves when unset.
REPOSITORY_CONSOLE = Path(__file__).resolve().parents[4] / "console" / "dist" / "console" / "browser"


class OidcProperties(BaseModel):
    """``baton.oidc.*``: the console's OpenID Connect client at the identity provider (D37)."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    issuer: str | None = None
    client_id: str | None = None
    client_secret: SecretStr | None = None
    provider_name: str | None = None
    """What the console's sign-in button names (``Meta.auth.identity_provider_name``), such as "Acme sign-in"."""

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
    def trusted_proxy_addresses(self) -> frozenset[str]:
        return frozenset(str(ipaddress.ip_address(entry)) for entry in self.trusted_proxies.split(",") if entry)
