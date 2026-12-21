"""Authentication at the edge, response headers, rate limits and log redaction (C-BE-01, C-BE-20, C-BE-22, C-BE-23).

Baton tokens are accepted only in ``Authorization: Bearer``; the console cookie session needs ``X-Baton-CSRF`` on
every mutating call. Public routes (the contract's ``roles: public``) pass without a principal; every other route
needs one, and the operation's scopes are checked by the router before the controller runs.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field

from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from baton_server.shared.kernel.errors import DomainError, RateLimited, Unauthorized
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.web.context import request_id
from baton_server.shared.web.problems import problem_response

MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SECURITY_HEADERS = {
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

type BearerAuthenticator = Callable[[str, str], Awaitable[Principal]]
type CookieAuthenticator = Callable[[str, str | None, bool, str], Awaitable[Principal]]


@dataclass(frozen=True, slots=True)
class AuthenticationSettings:
    cookie_name: str = "__Host-baton_session"
    public_paths: Collection[str] = ()
    public_prefixes: Collection[str] = ("/auth/", "/.well-known/", "/device")


class AuthenticationMiddleware:
    """Resolves the caller into ``request.state.principal`` before any route runs."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        bearer: BearerAuthenticator,
        cookie: CookieAuthenticator,
        settings: AuthenticationSettings,
    ) -> None:
        self._app = app
        self._bearer = bearer
        self._cookie = cookie
        self._settings = settings

    def _public(self, path: str) -> bool:
        return path in self._settings.public_paths or path.startswith(tuple(self._settings.public_prefixes))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        request = Request(scope, receive)
        rid = request_id(request)
        try:
            principal = await self._authenticate(request, rid)
        except DomainError as error:
            response = problem_response(error, request)
            if isinstance(error, Unauthorized):
                response.headers["WWW-Authenticate"] = "Bearer"
            await response(scope, receive, send)
            return
        if principal is not None:
            scope.setdefault("state", {})["principal"] = principal
        await self._app(scope, receive, send)

    async def _authenticate(self, request: Request, rid: str) -> Principal | None:
        authorization = request.headers.get("authorization")
        if authorization is not None:
            scheme, _, value = authorization.partition(" ")
            if scheme.lower() != "bearer" or not value.strip():
                raise Unauthorized("Send the token as Authorization: Bearer btn_….")
            return await self._bearer(value.strip(), rid)
        cookie = request.cookies.get(self._settings.cookie_name)
        if cookie is not None:
            return await self._cookie(cookie, request.headers.get("x-baton-csrf"), request.method in MUTATING, rid)
        if self._public(request.url.path):
            return None
        raise Unauthorized


class SecurityHeadersMiddleware:
    """HSTS, nosniff, no referrer on every answer; ``Cache-Control: no-store`` on authenticated ones (C-BE-23)."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        authenticated = "principal" in scope.get("state", {})

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                for name, value in SECURITY_HEADERS.items():
                    if name.lower().encode() not in present:
                        headers.append((name.lower().encode(), value.encode()))
                if authenticated and b"cache-control" not in present:
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        await self._app(scope, receive, send_with_headers)


@dataclass(slots=True)
class _Bucket:
    tokens: float
    updated: float


@dataclass(slots=True)
class TokenBucketLimiter:
    """Per-replica token buckets (C-BE-20); keys start with what they limit (an address, a principal, a session)."""

    monotonic: Callable[[], float] = time.monotonic
    _buckets: dict[str, _Bucket] = field(default_factory=dict[str, _Bucket])

    async def allow(self, key: str, *, limit: int, per: object) -> int | None:
        import datetime as dt

        window = per.total_seconds() if isinstance(per, dt.timedelta) else float(str(per))
        rate = limit / window
        now = self.monotonic()
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = _Bucket(float(limit), now)
            self._buckets[key] = bucket
        bucket.tokens = min(float(limit), bucket.tokens + (now - bucket.updated) * rate)
        bucket.updated = now
        if bucket.tokens >= 1:
            bucket.tokens -= 1
            return None
        return max(1, int((1 - bucket.tokens) / rate))

    async def require(self, key: str, *, limit: int, per: object) -> None:
        retry = await self.allow(key, limit=limit, per=per)
        if retry is not None:
            raise RateLimited(retry)


_REDACTIONS = (
    (re.compile(r"btn_[a-z]{3}_[0-9A-Za-z]{43}_[0-9A-Za-z]{6}"), "btn_[redacted]"),
    (re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]+"), "[jwt redacted]"),
    (re.compile(r"(?i)(authorization|cookie)(\"?\s*[:=]\s*\"?)[^\s\"]+(\s+[^\s\"]+)?"), r"\1\2[redacted]"),
    (re.compile(r"(?i)\b(code|state|device_code|access_token|refresh_token|id_token)=([^&\s\"]+)"), r"\1=[redacted]"),
)


def redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


class RedactingFilter(logging.Filter):
    """On every logger: tokens, JWTs, Authorization and Cookie values and OAuth parameters never reach a log line."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(str(record.msg))
        if record.args:
            record.args = (
                tuple(redact(str(arg)) for arg in record.args) if isinstance(record.args, tuple) else record.args
            )
        return True


def install_redaction() -> None:
    redacting = RedactingFilter()
    root = logging.getLogger()
    root.addFilter(redacting)
    for handler in root.handlers:
        handler.addFilter(redacting)


async def unauthorized(request: Request) -> Response:
    return problem_response(Unauthorized(), request)
