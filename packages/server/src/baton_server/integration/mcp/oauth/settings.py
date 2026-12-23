"""``baton.mcp.oauth.*``: the authorization server of ``/mcp`` (contracts/mcp-auth.md "Roles").

``enabled`` turns the access tokens of the authorization server on at ``/mcp``; off, ``/mcp`` accepts baton tokens
only and answers every JWT with the challenge. ``issuer`` is the Keycloak realm (``https://<keycloak>/realms/<realm>``),
always named: the realm holds no people and federates to baton's broker, so the console signs in elsewhere and its
``baton.oidc.issuer`` is never the connectors' (ADR 0049 decision 13). ``jwks-uri`` is read from the issuer's
discovery document unless it is set. Enabled without an issuer, without baton's admin client of the realm
(``baton.keycloak.*``) or without the broker (``baton.broker.*``), the server refuses to start. Every URL is HTTPS, or
plain HTTP on a loopback host for development. ``documentation-url`` is the page about connecting a chat host that the
protected resource metadata names; unset, the metadata names none.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, field_validator
from pyfly.container import component
from pyfly.core import config_properties

from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.oidc.provider import checked_endpoint


@component
@config_properties("baton.mcp.oauth")
class McpOAuthProperties(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    enabled: bool = False
    issuer: str | None = None
    jwks_uri: str | None = None
    documentation_url: str | None = None

    @field_validator("issuer", "jwks_uri", "documentation_url", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("issuer", "jwks_uri", "documentation_url", mode="after")
    @classmethod
    def _secure(cls, value: str | None) -> str | None:
        return checked_endpoint(value.strip(), "baton.mcp.oauth") if value is not None else None

    def issuer_of(self, properties: BatonProperties) -> str | None:
        """The authorization server whose tokens ``/mcp`` accepts; None while access tokens are switched off."""
        del properties  # the realm is always named: the console's provider is never the connectors' issuer
        return self.issuer if self.enabled else None

    def require_complete(self, properties: BatonProperties, *, directory_configured: bool) -> None:
        """Stop the server when access tokens are on but it could not check them or tell their vendors apart."""
        if not self.enabled:
            return
        missing = []
        if self.issuer_of(properties) is None:
            missing.append("baton.mcp.oauth.issuer")
        if not directory_configured:
            missing.append("baton.keycloak.base-url, realm, client-id and client-secret")
        if not properties.broker.configured:
            missing.append("baton.broker.client-secret, redirect-uri, signing-keys and active-signing-key")
        if missing:
            raise ValueError("baton.mcp.oauth.enabled is true but " + " and ".join(missing) + " are not set")

    def documentation_of(self) -> str | None:
        """The page about connecting a chat host that the metadata names, as configured; None while it is unset,
        so the metadata never names a page the server does not serve (RFC 9728 makes it optional)."""
        return self.documentation_url.strip() if self.documentation_url is not None else None
