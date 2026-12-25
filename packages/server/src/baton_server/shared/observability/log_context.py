"""What every log line of a request carries besides pyfly's trace and span ids (R18.1, NFR-14): the request's
correlation id, and the ids of the member and the service account the caller acts as, never a name, an email or a
token (docs/security/controls.md, rule 4).

pyfly's ``CorrelationFilter`` takes the caller's ``X-Correlation-Id`` or makes a UUID, and its ``TracingFilter``
opens the request's server span; pyfly's structlog chain adds the active span's ``trace_id`` and ``span_id`` to each
line and merges structlog's context variables. Two filters bind those variables:

1. ``RequestLogContextFilter``, after pyfly's tracing filter and before its access log, binds ``correlation_id`` and
   sets it on the server span as ``baton.correlation_id``, and once the access log line is written resets what both
   filters bound. A correlation id other than 1 to 64 letters, digits, dots, underscores and hyphens (an email, a
   sentence) is the caller's own text and is bound nowhere.
2. ``CallerLogContextFilter``, right after the authentication filters, binds ``member_id`` (``mbr_…``) and, for a
   service account, ``service_account_id`` (``sva_…``) of the caller they resolved.

pyfly runs the whole filter chain in the request's task, so what the inner filter binds is still bound when the
access log line is written on the way out.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from contextvars import Token
from typing import Any, Final, cast

import structlog
from opentelemetry import trace
from pyfly.container import component
from pyfly.container.ordering import HIGHEST_PRECEDENCE, order
from pyfly.web import OncePerRequestFilter
from pyfly.web.ports.filter import CallNext
from starlette.requests import Request
from starlette.responses import Response

from baton_protocol.ids import encode
from baton_server.shared.web.principal import BatonSecurityContext
from baton_server.shared.web.security import AUTHENTICATION_ORDER

REQUEST_LOG_CONTEXT_ORDER: Final = HIGHEST_PRECEDENCE + 150
"""After pyfly's correlation (+50), tracing (+60) and transaction id (+100) filters, before its access log (+200)."""

CALLER_LOG_CONTEXT_ORDER: Final = AUTHENTICATION_ORDER + 10
"""After the MCP and REST authentication filters, before the rate limits."""

CORRELATION_ATTRIBUTE: Final = "baton.correlation_id"

_PLAIN_TOKEN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_CALLER_TOKENS = "baton_caller_log_tokens"


def plain_correlation_id(value: object) -> str | None:
    """``value`` when it is a plain token a log line and a span may carry, else ``None``."""
    return value if isinstance(value, str) and _PLAIN_TOKEN.match(value) else None


@component
@order(REQUEST_LOG_CONTEXT_ORDER)
class RequestLogContextFilter(OncePerRequestFilter):
    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        correlation_id = plain_correlation_id(getattr(request.state, "correlation_id", None))
        bound: Mapping[str, Token[Any]] = {}
        if correlation_id is not None:
            bound = structlog.contextvars.bind_contextvars(correlation_id=correlation_id)
            trace.get_current_span().set_attribute(CORRELATION_ATTRIBUTE, correlation_id)
        try:
            return cast("Response", await call_next(request))
        finally:
            structlog.contextvars.reset_contextvars(**getattr(request.state, _CALLER_TOKENS, {}))
            structlog.contextvars.reset_contextvars(**bound)


@component
@order(CALLER_LOG_CONTEXT_ORDER)
class CallerLogContextFilter(OncePerRequestFilter):
    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        context = getattr(request.state, "security_context", None)
        principal = context.principal if isinstance(context, BatonSecurityContext) else None
        ids: dict[str, str] = {}
        if principal is not None and principal.member_id is not None:
            ids["member_id"] = encode("mbr", principal.member_id)
        if principal is not None and principal.service_account_id is not None:
            ids["service_account_id"] = encode("sva", principal.service_account_id)
        if ids:
            setattr(request.state, _CALLER_TOKENS, structlog.contextvars.bind_contextvars(**ids))
        return cast("Response", await call_next(request))
