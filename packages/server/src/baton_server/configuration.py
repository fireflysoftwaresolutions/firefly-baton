"""Typed settings of the baton server, read from pyfly's ``Config`` (12-factor: every key binds from the
environment as ``PYFLY_<KEY>``, for example ``baton.public-url`` from ``PYFLY_BATON_PUBLIC_URL``).

Profiles: ``dev`` and ``test`` allow a plain-HTTP loopback origin, where the console cookie drops the ``__Host-``
prefix and ``Secure`` (browsers refuse them without TLS); ``prod`` requires HTTPS and always uses them.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

PROFILES = ("dev", "test", "prod")
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


class ConfigurationError(ValueError):
    """A setting the server refuses to start with."""


class ConfigSource(Protocol):
    def get(self, key: str, default: object = None) -> object: ...


@dataclass(frozen=True, slots=True)
class OidcSettings:
    issuer: str
    client_id: str
    client_secret: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class BatonSettings:
    profile: str
    public_url: str
    oidc: OidcSettings | None
    trusted_proxies: frozenset[str]
    checkpoint_directory: Path | None
    country_header: str | None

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
    def mcp_resource(self) -> str:
        return self.public_url.rstrip("/") + "/mcp"

    @property
    def device_verification_uri(self) -> str:
        return self.public_url.rstrip("/") + "/device"

    @property
    def callback_uri(self) -> str:
        return self.public_url.rstrip("/") + "/auth/callback"


def _text(config: ConfigSource, key: str) -> str | None:
    value = config.get(key)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def load_settings(config: ConfigSource) -> BatonSettings:
    """Read and validate; raise ``ConfigurationError`` naming the key for anything unusable."""
    profile = (_text(config, "pyfly.profiles.active") or "prod").split(",")[0].strip()
    if profile not in PROFILES:
        raise ConfigurationError(f"pyfly.profiles.active is one of {', '.join(PROFILES)}")
    public_url = _text(config, "baton.public-url")
    if public_url is None:
        raise ConfigurationError(
            "baton.public-url (PYFLY_BATON_PUBLIC_URL) is required: the origin people and agents use"
        )
    parts = urlsplit(public_url)
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.path not in ("", "/") or parts.query:
        raise ConfigurationError("baton.public-url is an origin such as https://baton.example.org")
    if parts.scheme == "http" and (profile == "prod" or parts.hostname not in _LOOPBACK_HOSTS):
        raise ConfigurationError(
            "baton.public-url uses HTTPS except for a loopback origin in the dev and test profiles"
        )
    issuer, client_id, secret = (
        _text(config, "baton.oidc.issuer"),
        _text(config, "baton.oidc.client-id"),
        _text(config, "baton.oidc.client-secret"),
    )
    if any((issuer, client_id, secret)) and not all((issuer, client_id, secret)):
        raise ConfigurationError("baton.oidc needs issuer, client-id and client-secret together")
    oidc = OidcSettings(issuer, client_id, secret) if issuer and client_id and secret else None
    if profile == "prod" and oidc is None:
        raise ConfigurationError("the prod profile needs baton.oidc.issuer, client-id and client-secret")
    proxies: set[str] = set()
    for entry in (_text(config, "baton.trusted-proxies") or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        try:
            proxies.add(str(ipaddress.ip_address(entry)))
        except ValueError as error:
            raise ConfigurationError(f"baton.trusted-proxies holds {entry!r}, which is not an IP address") from error
    sink = _text(config, "baton.checkpoint-sink.directory")
    return BatonSettings(
        profile=profile,
        public_url=public_url.rstrip("/"),
        oidc=oidc,
        trusted_proxies=frozenset(proxies),
        checkpoint_directory=Path(sink) if sink else None,
        country_header=_text(config, "baton.geo.country-header"),
    )


class MappingConfig:
    """A ``ConfigSource`` over a plain mapping of dotted keys (tests, the bootstrap command)."""

    def __init__(self, values: Mapping[str, object]) -> None:
        self._values = dict(values)

    def get(self, key: str, default: object = None) -> object:
        return self._values.get(key, default)
