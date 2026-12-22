"""baton's filters on pyfly's filter chain (ADR 0028; C-BE-01, C-BE-20, C-BE-23).

pyfly's own filters come first in the chain (request context, correlation, tracing, transaction id, request
logging, security headers, metrics). Then, at fixed orders:

1. ``ResponsePolicyFilter`` sets ``Referrer-Policy: no-referrer`` on every answer and ``Cache-Control: no-store``
   on authenticated ones; pyfly's security headers filter adds HSTS and ``nosniff`` and never overwrites these.
2. ``ConsoleCsrfFilter`` refuses a mutating call with the console cookie unless ``X-Baton-CSRF`` echoes the CSRF
   cookie (double submit; the authenticator also checks it against the session).
3. ``BatonAuthenticationFilter`` publishes the checked request id, resolves ``Authorization: Bearer btn_…`` or the
   console cookie into the caller and runs the rest of the chain inside its security context. Only the contract's
   public operations pass without credentials; ``/mcp`` has its own OAuth filter and ``/actuator`` its own port.
4. ``RateLimitFilter`` applies the per-replica token buckets of C-BE-20 with pyfly's ``RateLimiter``.

Every refusal is the contract's problem, rendered by the same function as the problem advice.
"""

from __future__ import annotations

import hmac
import ipaddress
import math
import re
import secrets
from collections import OrderedDict
from dataclasses import dataclass
from typing import cast

from pyfly.container import component
from pyfly.container.ordering import HIGHEST_PRECEDENCE, order
from pyfly.context.request_context import RequestContext
from pyfly.kernel import RateLimitException
from pyfly.resilience import RateLimiter
from pyfly.security import SecurityContextHolder
from pyfly.web import OncePerRequestFilter
from pyfly.web.ports.filter import CallNext
from starlette.requests import Request
from starlette.responses import Response

from baton_server.configuration import BatonProperties
from baton_server.shared.kernel.errors import Forbidden, RateLimited, Unauthorized
from baton_server.shared.kernel.principal import (
    CallerAuthenticator,
    Principal,
    RefusedCallRecorder,
    refused_caller_of,
)
from baton_server.shared.web.principal import BatonSecurityContext, security_context_for
from baton_server.shared.web.problems import REQUEST_ID_ATTRIBUTE, problem_response

RESPONSE_POLICY_ORDER = HIGHEST_PRECEDENCE + 400
CSRF_ORDER = HIGHEST_PRECEDENCE + 450
AUTHENTICATION_ORDER = HIGHEST_PRECEDENCE + 500
RATE_LIMIT_ORDER = HIGHEST_PRECEDENCE + 550

MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Operations whose refusal at sign-in is journaled when the refused credential still names its device: a lost
# device's replay of its outage buffer (EC-15, AB-09).
JOURNALED_REFUSALS: dict[tuple[str, str], str] = {("POST", "/v1/replay"): "replaySession"}

# The contract's operations with roles "public", as the contract writes their paths; the contract test keeps this
# list equal to them. They pass without a baton token or a console session: the two sign-in choice operations check
# the pending sign-in cookie themselves (D160).
PUBLIC_OPERATIONS: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/v1/meta"),
        ("GET", "/auth/login"),
        ("GET", "/auth/callback"),
        ("GET", "/auth/organizations"),
        ("POST", "/auth/organizations/{slug}:choose"),
        ("POST", "/v1/auth/device/code"),
        ("POST", "/v1/auth/device/token"),
        ("POST", "/v1/auth/token"),
        ("GET", "/.well-known/oauth-protected-resource"),
        ("GET", "/.well-known/oauth-protected-resource/mcp"),
        ("GET", "/.well-known/oauth-protected-resource/mcp/all"),
    }
)


def _path_pattern(template: str) -> re.Pattern[str]:
    """A contract path as a pattern: each ``{parameter}`` matches one segment's text up to a ``/`` or ``:``."""
    return re.compile("^" + "[^/:]+".join(re.escape(part) for part in re.split(r"\{[^}]+\}", template)) + "$")


_PUBLIC_PATTERNS = tuple((method, _path_pattern(path)) for method, path in sorted(PUBLIC_OPERATIONS))


def is_public(method: str, path: str) -> bool:
    """Whether ``method path`` is one of the contract's public operations."""
    return any(method == public and pattern.match(path) is not None for public, pattern in _PUBLIC_PATTERNS)


# Authenticated elsewhere: the actuator on its own port, and /mcp by its OAuth resource server filter
# (integration/mcp/oauth), which runs before this one and accepts Keycloak access tokens and baton tokens.
OWN_AUTHENTICATION_PREFIXES = ("/actuator", "/mcp")

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def checked_request_id(request: Request) -> str:
    """The caller's ``X-Request-Id`` when it is 1 to 64 safe characters, else a new one; kept on the request."""
    context = RequestContext.current()
    known = context.get(REQUEST_ID_ATTRIBUTE) if context is not None else None
    if isinstance(known, str):
        return known
    given = request.headers.get("x-request-id", "")
    value = given if _REQUEST_ID.match(given) else f"req-{secrets.token_hex(8)}"
    if context is not None:
        context.set(REQUEST_ID_ATTRIBUTE, value)
    return value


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


def _principal_of(request: Request) -> Principal | None:
    context = getattr(request.state, "security_context", None)
    return context.principal if isinstance(context, BatonSecurityContext) else None


@component
@order(RESPONSE_POLICY_ORDER)
class ResponsePolicyFilter(OncePerRequestFilter):
    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        response = cast("Response", await call_next(request))
        response.headers["Referrer-Policy"] = "no-referrer"
        if _principal_of(request) is not None and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        return response


@component
@order(CSRF_ORDER)
class ConsoleCsrfFilter(OncePerRequestFilter):
    """The console's double submit: the contract names ``X-Baton-CSRF`` and the ``__Host-baton_csrf`` cookie, which
    pyfly's ``CsrfFilter`` cannot (its names are fixed). A bearer token is not a cookie session: no check."""

    def __init__(self, properties: BatonProperties) -> None:
        self._session_cookie = properties.cookie_name
        self._csrf_cookie = properties.csrf_cookie_name

    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        if (
            request.method in MUTATING
            and "authorization" not in request.headers
            and self._session_cookie in request.cookies
        ):
            header = request.headers.get("x-baton-csrf", "")
            cookie = request.cookies.get(self._csrf_cookie, "")
            if not header or not cookie or not hmac.compare_digest(header.encode(), cookie.encode()):
                checked_request_id(request)
                return problem_response(Forbidden("The X-Baton-CSRF header is missing or wrong."))
        return cast("Response", await call_next(request))


@component
@order(AUTHENTICATION_ORDER)
class BatonAuthenticationFilter(OncePerRequestFilter):
    """Resolves the caller before any controller runs and sets pyfly's security context for the rest of the chain."""

    def __init__(
        self,
        authenticator: CallerAuthenticator,
        properties: BatonProperties,
        refusals: RefusedCallRecorder | None = None,
    ) -> None:
        self._authenticator = authenticator
        self._cookie = properties.cookie_name
        self._refusals = refusals

    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        request_id = checked_request_id(request)
        if request.url.path.startswith(OWN_AUTHENTICATION_PREFIXES):
            return cast("Response", await call_next(request))
        try:
            principal = await self._authenticate(request, request_id)
        except (Unauthorized, Forbidden) as refused:
            await self._journal_refusal(request, refused, request_id)
            return problem_response(refused)
        context = security_context_for(principal) if principal is not None else BatonSecurityContext()
        request.state.security_context = context
        request_context = RequestContext.current()
        if request_context is not None:
            request_context.security_context = context
        with SecurityContextHolder.using(context):
            return cast("Response", await call_next(request))

    async def _journal_refusal(self, request: Request, refused: Unauthorized | Forbidden, request_id: str) -> None:
        """``access.refused`` for an operation whose refusal the journal must show, when the refused credential
        still names its caller; the refusal answers either way."""
        operation = JOURNALED_REFUSALS.get((request.method, request.url.path))
        caller = refused_caller_of(refused)
        if operation is None or caller is None or self._refusals is None:
            return
        await self._refusals.refused(caller, operation, str(refused.code), request_id)

    async def _authenticate(self, request: Request, request_id: str) -> Principal | None:
        authorization = request.headers.get("authorization")
        if authorization is not None:
            scheme, _, value = authorization.partition(" ")
            if scheme.lower() != "bearer" or not value.strip():
                raise Unauthorized("Send the token as Authorization: Bearer btn_….")
            return await self._authenticator.authenticate_bearer(value.strip(), request_id)
        cookie = request.cookies.get(self._cookie)
        if cookie is not None:
            return await self._authenticator.authenticate_console_cookie(
                cookie,
                csrf=request.headers.get("x-baton-csrf"),
                mutating=request.method in MUTATING,
                request_id=request_id,
            )
        if is_public(request.method, request.url.path):
            return None
        raise Unauthorized


@dataclass(frozen=True, slots=True)
class Limit:
    """``tokens`` requests per ``seconds``, per key."""

    tokens: int
    seconds: float

    @property
    def rate(self) -> float:
        return self.tokens / self.seconds


MUTATIONS = Limit(50, 1)
CLAIMS_AND_CHECKS = Limit(20, 1)
DEVICE_CODES = Limit(10, 600)
CODE_ENTRY = Limit(5, 600)
DISCOVERY = Limit(60, 60)


class BucketMap:
    """One pyfly ``RateLimiter`` per key, at most ``capacity`` keys (the least recently used go first)."""

    def __init__(self, capacity: int = 50_000) -> None:
        self._capacity = capacity
        self._buckets: OrderedDict[str, RateLimiter] = OrderedDict()

    async def take(self, key: str, limit: Limit) -> int | None:
        """Take one token; ``None`` when allowed, else the seconds until one is available."""
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = RateLimiter(max_tokens=limit.tokens, refill_rate=limit.rate)
            self._buckets[key] = bucket
            if len(self._buckets) > self._capacity:
                self._buckets.popitem(last=False)
        else:
            self._buckets.move_to_end(key)
        try:
            await bucket.acquire()
        except RateLimitException:
            return max(1, math.ceil((1.0 - bucket.available_tokens) / limit.rate))
        return None


@component
class RateLimitBuckets(BucketMap):
    """The replica's buckets as a bean, shared by the REST filter and the MCP tools (one budget per caller)."""


@component
@order(RATE_LIMIT_ORDER)
class RateLimitFilter(OncePerRequestFilter):
    """The REST limits; ``/mcp`` takes its tokens per tool call in the MCP dispatcher, from the same buckets (every
    MCP message is a POST, and only a tool call knows whether it reads, writes or claims)."""

    def __init__(self, properties: BatonProperties, buckets: RateLimitBuckets | None = None) -> None:
        self.exclude_patterns = ["/actuator/*", "/mcp"]
        self._trusted = properties.trusted_proxy_addresses
        self._buckets = buckets if buckets is not None else RateLimitBuckets()

    def keys(self, request: Request) -> list[tuple[str, Limit]]:
        method, path = request.method, request.url.path
        principal = _principal_of(request)
        address = client_address(request, self._trusted) or "unknown"
        keys: list[tuple[str, Limit]] = []
        if method == "GET" and (path == "/v1/meta" or path.startswith("/.well-known/")):
            keys.append((f"discovery:{address}", DISCOVERY))
        if method == "POST" and path == "/v1/auth/device/code":
            keys.append((f"device-code:{address}", DEVICE_CODES))
        if principal is None:
            return keys
        actor = principal.token_id or principal.console_session_id or principal.member_id or principal.org_id
        if method == "POST" and path == "/v1/auth/device/approve" and principal.console_session_id is not None:
            keys.append((f"code-entry:{principal.org_id}:{principal.console_session_id}", CODE_ENTRY))
        if method == "POST" and path in ("/v1/claims", "/v1/checks"):
            session = principal.session_id or actor
            keys.append((f"claims:{principal.org_id}:{session}", CLAIMS_AND_CHECKS))
        if method in MUTATING:
            keys.append((f"mutations:{principal.org_id}:{actor}", MUTATIONS))
        return keys

    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        for key, limit in self.keys(request):
            wait = await self._buckets.take(key, limit)
            if wait is not None:
                return problem_response(RateLimited(wait))
        return cast("Response", await call_next(request))
