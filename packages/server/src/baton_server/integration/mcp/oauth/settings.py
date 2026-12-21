"""``baton.mcp.oauth.*``: the authorization server of ``/mcp`` (contracts/mcp-auth.md "Roles").

``enabled`` turns the access tokens of the authorization server on at ``/mcp``; off, ``/mcp`` accepts baton tokens
only and answers every JWT with the challenge. ``issuer`` is the Keycloak realm (``https://<keycloak>/realms/<realm>``);
unset, it is the console's ``baton.oidc.issuer``, because the connectors and the console live in the same realm.
``jwks-uri`` is read from the issuer's discovery document unless it is set. Enabled without an issuer, or without
baton's admin client of the realm (``baton.keycloak.*``), the server refuses to start. Every URL is HTTPS, or plain
HTTP on a loopback host for development.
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

    @field_validator("issuer", "jwks_uri", mode="after")
    @classmethod
    def _secure(cls, value: str | None) -> str | None:
        return checked_endpoint(value.strip(), "baton.mcp.oauth") if value is not None else None

    def issuer_of(self, properties: BatonProperties) -> str | None:
        """The authorization server whose tokens ``/mcp`` accepts; None while access tokens are switched off."""
        return (self.issuer or properties.oidc.issuer) if self.enabled else None

    def require_complete(self, properties: BatonProperties, *, directory_configured: bool) -> None:
        """Stop the server when access tokens are on but it could not check them or tell their vendors apart."""
        if not self.enabled:
            return
        missing = []
        if self.issuer_of(properties) is None:
            missing.append("baton.mcp.oauth.issuer (or baton.oidc.issuer)")
        if not directory_configured:
            missing.append("baton.keycloak.base-url, realm, client-id and client-secret")
        if missing:
            raise ValueError("baton.mcp.oauth.enabled is true but " + " and ".join(missing) + " are not set")

    def documentation_of(self, properties: BatonProperties) -> str:
        return self.documentation_url or properties.public_url + "/docs/connectors"
