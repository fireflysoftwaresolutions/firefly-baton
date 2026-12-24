"""The console's Content-Security-Policy violation reports (``reportCspViolation``, ``POST /v1/csp-reports``): what a
browser sends when the console's style trial (``Content-Security-Policy-Report-Only``, ADR 0018 as amended) would
block a style.

A browser posts a report with no token, CSRF header or ``Idempotency-Key``, so a filter in front of the CSRF check and
authentication answers it, as the ``/mcp`` filter answers its own requests; a cookie it sends is never read.

- ``application/csp-report`` (also taken as ``application/json``) of at most ``REPORT_LIMIT`` bytes: a larger
  declared length, or a body that grows past it while it is read, answers 413 ``bad-request`` and is read no
  further. Another media type, or a body that is not one object whose ``csp-report`` member is an object, answers
  400 ``bad-request``.
- At most ``PER_ADDRESS`` per client address (``baton.trusted-proxies``) and ``PER_REPLICA`` on this replica: past
  either, 429 ``rate-limited``, the report dropped and counted.
- Never stored and never journaled: one ``csp_violation`` log line of reduced fields (``reduced``) and the counts by
  directive and disposition in the metrics. ``script-sample``, ``original-policy``, ``referrer`` and any other member
  are dropped unread, so a crafted report cannot put a token, a query string or a sample in the logs.
"""

from __future__ import annotations

import json
from typing import Any, cast
from urllib.parse import urlsplit

from pyfly.container import component
from pyfly.container.ordering import order
from pyfly.logging import get_logger
from pyfly.web import OncePerRequestFilter
from pyfly.web.ports.filter import CallNext
from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response

from baton_server.configuration import BatonProperties
from baton_server.integration.console.site import REPORTS_PATH
from baton_server.shared.kernel.errors import BadRequest, RateLimited
from baton_server.shared.kernel.text import is_removed
from baton_server.shared.observability.metrics import BatonMetrics
from baton_server.shared.web.problems import problem_response
from baton_server.shared.web.security import CSRF_ORDER, BucketMap, Limit, checked_request_id, client_address

REPORTS_ORDER = CSRF_ORDER - 10
REPORT_LIMIT = 8192
PER_ADDRESS = Limit(30, 60)
"""30 at once, then one every 2 seconds, per client address."""
PER_REPLICA = Limit(600, 60)
FIELD_LIMIT = 200
MEDIA_TYPES = frozenset({"application/csp-report", "application/json"})
DISPOSITIONS = frozenset({"enforce", "report"})
DIRECTIVES = frozenset(
    {
        "default-src", "script-src", "script-src-elem", "script-src-attr", "style-src", "style-src-elem",
        "style-src-attr", "connect-src", "object-src", "base-uri", "form-action", "frame-ancestors", "img-src",
        "font-src", "media-src", "worker-src", "manifest-src", "frame-src", "child-src", "prefetch-src",
        "require-trusted-types-for", "trusted-types", "sandbox", "upgrade-insecure-requests", "report-uri",
        "report-to",
    }
)  # fmt: skip
"""The CSP directive names a report is counted and logged under; any other text reads "other"."""
KEYWORDS = frozenset({"inline", "eval", "data"})

_log = get_logger(__name__)


class ReportTooLargeError(BadRequest):
    status = 413
    title = "Payload too large"


def _text(value: object) -> str:
    """A report's string as it may be logged: removed code points and control characters gone, at most 200."""
    kept = "".join(c for c in str(value) if c.isprintable() and not is_removed(c))
    return kept[:FIELD_LIMIT]


def _origin(parts: Any) -> str:
    return f"{parts.scheme}://{parts.hostname}" + (f":{parts.port}" if parts.port else "")


class Reduction:
    """The fields of a report baton logs, reduced against the console's own origin."""

    def __init__(self, public_url: str) -> None:
        self._origin = _origin(urlsplit(public_url))

    def blocked(self, value: object) -> str:
        """``inline``, ``eval``, ``data``, ``self`` (the console's origin) or the scheme and host of another origin."""
        text = _text(value).strip().lower()
        if text in KEYWORDS:
            return text
        if text.startswith("data:"):
            return "data"
        parts = urlsplit(text)
        if not parts.scheme or not parts.hostname:
            return "other" if text else ""
        origin = _origin(parts)
        return "self" if origin == self._origin else origin

    def page(self, value: object) -> str:
        """A document or source address as its path on the console's origin, query and fragment dropped; another
        origin's address as that origin only."""
        parts = urlsplit(_text(value).strip())
        if not parts.scheme or not parts.hostname:
            return ""
        origin = _origin(parts)
        return _text(parts.path or "/") if origin == self._origin else origin

    def reduced(self, report: dict[str, Any]) -> dict[str, Any]:
        found = report.get("effective-directive") or str(report.get("violated-directive") or "").partition(" ")[0]
        directive = _text(found) if isinstance(found, str) and found in DIRECTIVES else "other"
        disposition = report.get("disposition")
        return {
            "effective_directive": directive,
            "disposition": disposition if isinstance(disposition, str) and disposition in DISPOSITIONS else "other",
            "blocked_uri": self.blocked(report.get("blocked-uri") or ""),
            "document_uri": self.page(report.get("document-uri") or ""),
            "source_file": self.page(report.get("source-file") or ""),
            "line_number": _number(report.get("line-number")),
            "column_number": _number(report.get("column-number")),
        }


def _number(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


async def capped(request: Request) -> bytes:
    """The body, read up to ``REPORT_LIMIT``; ``ReportTooLargeError`` as soon as it grows past it."""
    read = bytearray()
    async for chunk in request.stream():
        read.extend(chunk)
        if len(read) > REPORT_LIMIT:
            raise ReportTooLargeError("A report is at most 8 KiB.")
    return bytes(read)


def report_of(body: bytes) -> dict[str, Any]:
    """The ``csp-report`` member of one object; ``BadRequest`` for anything else."""
    try:
        parsed = json.loads(body)
    except ValueError:
        raise BadRequest("A report is one JSON object with a csp-report object.") from None
    member = cast("dict[str, Any]", parsed).get("csp-report") if isinstance(parsed, dict) else None
    if not isinstance(member, dict):
        raise BadRequest("A report is one JSON object with a csp-report object.")
    return cast("dict[str, Any]", member)


@component
@order(REPORTS_ORDER)
class CspReportFilter(OncePerRequestFilter):
    """Answers ``POST /v1/csp-reports``; every other request goes on down the chain unchanged."""

    def __init__(self, properties: BatonProperties, metrics: BatonMetrics | None = None) -> None:
        self._trusted = properties.trusted_proxy_addresses
        self._reduction = Reduction(properties.public_url)
        self._buckets = BucketMap(capacity=10_000)
        self._metrics = metrics

    def should_not_filter(self, request: Any) -> bool:
        return str(request.url.path) != REPORTS_PATH

    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        if request.method != "POST":
            return cast("Response", await call_next(request))
        checked_request_id(request)
        try:
            return await self._take(request)
        except (BadRequest, RateLimited) as refused:
            return problem_response(refused)
        except ClientDisconnect as gone:
            return problem_response(gone)

    async def _take(self, request: Request) -> Response:
        address = client_address(request, self._trusted) or "unknown"
        wait = await self._buckets.take(f"csp-reports:{address}", PER_ADDRESS)
        if wait is None:
            wait = await self._buckets.take("csp-reports:replica", PER_REPLICA)
        if wait is not None:
            if self._metrics is not None:
                self._metrics.csp_report_dropped()
            raise RateLimited(wait)
        media = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        if media not in MEDIA_TYPES:
            raise BadRequest("A report is application/csp-report.")
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > REPORT_LIMIT:
            raise ReportTooLargeError("A report is at most 8 KiB.")
        fields = self._reduction.reduced(report_of(await capped(request)))
        if self._metrics is not None:
            self._metrics.csp_report(fields["effective_directive"], fields["disposition"])
        _log.info("csp_violation", **fields)
        return Response(status_code=204)
