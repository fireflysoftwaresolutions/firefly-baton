"""What a controller reads from the request: the authenticated principal, the request id, the client network."""

from __future__ import annotations

import ipaddress
import re
import secrets

from starlette.requests import Request

from baton_server.shared.kernel.errors import Unauthorized
from baton_server.shared.kernel.principal import Principal

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def request_id(request: Request) -> str:
    """The id of this request: a valid ``X-Request-Id`` from the caller, else one made here (kept on the request)."""
    known = getattr(request.state, "request_id", None)
    if isinstance(known, str):
        return known
    given = request.headers.get("x-request-id", "")
    value = given if _REQUEST_ID.match(given) else f"req-{secrets.token_hex(8)}"
    request.state.request_id = value
    return value


def current_principal(request: Request) -> Principal:
    principal = getattr(request.state, "principal", None)
    if not isinstance(principal, Principal):
        raise Unauthorized
    return principal


def optional_principal(request: Request) -> Principal | None:
    principal = getattr(request.state, "principal", None)
    return principal if isinstance(principal, Principal) else None


def client_address(request: Request, trusted_proxies: frozenset[str] = frozenset()) -> str | None:
    """The caller's address; ``X-Forwarded-For`` counts only when the direct peer is a trusted proxy."""
    peer = request.client.host if request.client else None
    if peer is not None and peer in trusted_proxies:
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        try:
            return str(ipaddress.ip_address(forwarded))
        except ValueError:
            return peer
    return peer


def network_of(address: str | None) -> str | None:
    """The /24 of an IPv4 address or the /48 of an IPv6 address (C-BE-06)."""
    if address is None:
        return None
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    prefix = 24 if ip.version == 4 else 48
    return str(ipaddress.ip_network(f"{ip}/{prefix}", strict=False))
