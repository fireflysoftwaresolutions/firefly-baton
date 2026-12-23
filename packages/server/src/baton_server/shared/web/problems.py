"""RFC 9457 problems for every error (ADR 0014, ADR 0028, C-BE-24): one ``@controller_advice`` renders each
exception a controller raises as the contract's problem, and the filters use the same renderer for what they refuse.

The ``type`` is ``https://baton.firefly.dev/problems/<slug>`` with the slug from the exception's ``code``
(``pyfly.kernel`` exceptions and baton's ``shared.kernel.errors`` alike), ``instance`` is the request id, and the
exception's ``context`` gives the extension members. pyfly's own problem mode stays off: it writes
``type: about:blank``. The CQRS buses wrap a handler's error in ``CommandProcessingException`` or
``QueryProcessingException``; the advice renders the error inside. Never a stack trace, SQL or another
organization's ids: an unexpected error answers 500 with the request id only, and its details go to the log.

A client that leaves before its request body has arrived (Starlette's ``ClientDisconnect``, which a forced stop of the
server raises in every request still reading its body) is no server error: it is logged at info without a trace and
answers 499, so the access log and the HTTP server metrics count it as the client's and never as a 500.
"""

from __future__ import annotations

import datetime as dt
import enum
import traceback
import uuid
from collections.abc import Mapping, Sequence
from http import HTTPStatus
from typing import Any, cast

from pyfly.container import controller_advice
from pyfly.context.request_context import RequestContext
from pyfly.cqrs.exceptions import CommandProcessingException, QueryProcessingException
from pyfly.kernel import (
    BadGatewayException,
    BulkheadException,
    CircuitBreakerException,
    ConflictException,
    ForbiddenException,
    GatewayTimeoutException,
    InfrastructureException,
    InvalidRequestException,
    MethodNotAllowedException,
    OperationTimeoutException,
    PayloadTooLargeException,
    PreconditionFailedException,
    PyFlyException,
    RateLimitException,
    ResourceNotFoundException,
    SecurityException,
    ServiceUnavailableException,
    UnauthorizedException,
    UnsupportedMediaTypeException,
    ValidationException,
)
from pyfly.logging import get_logger
from pyfly.web import exception_handler
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse

from baton_protocol.canonical import format_time
from baton_protocol.problems import ProblemType, problem_type_uri
from baton_server.shared.kernel.errors import DomainError

PROBLEM_JSON = "application/problem+json"
REQUEST_ID_ATTRIBUTE = "baton.request_id"
# Characters of a logged trace; the end is kept, where the error was raised.
TRACE_LIMIT = 8_000
ELLIPSIS = "…"
CLIENT_CLOSED_REQUEST = 499
"""The status of a request whose client closed the connection first (nginx's): never delivered, it counts the request
as a client error in the access log and the HTTP server metrics."""

log = get_logger(__name__)

_SLUGS = frozenset(item.value for item in ProblemType)

# Statuses the contract gives a slug where pyfly's class would answer another one.
_STATUS_OF_SLUG: Mapping[str, int] = {
    ProblemType.PRECONDITION_REQUIRED.value: 428,
    ProblemType.IDEMPOTENCY_KEY_REUSE.value: 422,
    ProblemType.VALIDATION.value: 422,
    ProblemType.INVALID_PATH.value: 422,
    ProblemType.INVALID_PATTERN.value: 422,
    ProblemType.TOO_MANY_PATTERNS.value: 422,
    ProblemType.TOO_MANY_PATHS.value: 422,
}

# pyfly's exception classes in its own order (most specific first), with the status and the generic slug baton
# answers when an exception carries no slug of the contract.
_BY_CLASS: Sequence[tuple[type[PyFlyException], int, ProblemType]] = (
    (ValidationException, 422, ProblemType.VALIDATION),
    (ResourceNotFoundException, 404, ProblemType.NOT_FOUND),
    (ConflictException, 409, ProblemType.BAD_REQUEST),
    (PreconditionFailedException, 412, ProblemType.STALE_VERSION),
    (InvalidRequestException, 400, ProblemType.BAD_REQUEST),
    (MethodNotAllowedException, 405, ProblemType.BAD_REQUEST),
    (UnsupportedMediaTypeException, 415, ProblemType.BAD_REQUEST),
    (PayloadTooLargeException, 413, ProblemType.BAD_REQUEST),
    (UnauthorizedException, 401, ProblemType.UNAUTHORIZED),
    (ForbiddenException, 403, ProblemType.FORBIDDEN),
    (SecurityException, 403, ProblemType.FORBIDDEN),
    (RateLimitException, 429, ProblemType.RATE_LIMITED),
    (CircuitBreakerException, 503, ProblemType.UNAVAILABLE),
    (BulkheadException, 503, ProblemType.UNAVAILABLE),
    (ServiceUnavailableException, 503, ProblemType.UNAVAILABLE),
    (OperationTimeoutException, 503, ProblemType.UNAVAILABLE),
    (BadGatewayException, 503, ProblemType.UNAVAILABLE),
    (GatewayTimeoutException, 503, ProblemType.UNAVAILABLE),
    # Any other server-side fault (a bean the context lacks, an exhausted retry): never the caller's error.
    (InfrastructureException, 503, ProblemType.UNAVAILABLE),
)

# pyfly's request binding errors (a missing or unconvertible header, query parameter or path variable).
_BINDING_CODES = frozenset({"MISSING_PARAMETER", "TYPE_CONVERSION_ERROR"})


def request_id() -> str:
    """The checked id of the current request, set by the authentication filter; pyfly's own id otherwise."""
    context = RequestContext.current()
    if context is None:
        return "req-none"
    checked = context.get(REQUEST_ID_ATTRIBUTE)
    return checked if isinstance(checked, str) else context.request_id


def trace_of(error: BaseException) -> str:
    """The standard library's text of ``error`` and its chain, without locals, at most ``TRACE_LIMIT`` characters.

    Logged as a field instead of ``exc_info``: a renderer given ``exc_info`` may format the traceback with every
    local of every frame (structlog's default console renderer does, through rich, whenever pyfly has not configured
    logging, as in test slices), which expands a nested document held by a frame exponentially and writes request
    values to the log. As a field, the trace also passes through the log redaction like every other value.
    """
    text = "".join(traceback.format_exception(error))
    return text if len(text) <= TRACE_LIMIT else ELLIPSIS + text[len(text) - TRACE_LIMIT + len(ELLIPSIS) :]


def problem_body(
    slug: ProblemType | str,
    title: str,
    status: int,
    detail: str,
    instance: str,
    extensions: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "type": problem_type_uri(str(slug)),
        "title": title,
        "status": status,
        "detail": detail,
        "instance": instance,
        "slug": str(slug),
    }
    for key, value in (extensions or {}).items():
        if value is not None and key not in body:
            body[key] = value
    return body


def unwrap(error: BaseException) -> BaseException:
    """The error a CQRS bus wrapped, however deep."""
    seen: set[int] = set()
    while isinstance(error, CommandProcessingException | QueryProcessingException) and id(error) not in seen:
        seen.add(id(error))
        inner = error.cause or error.__cause__
        if inner is None:
            break
        error = inner
    return error


def problem_response(error: BaseException) -> JSONResponse:
    error = unwrap(error)
    if isinstance(error, ClientDisconnect):
        log.info("client_disconnected", request_id=request_id())
        body = problem_body(
            ProblemType.BAD_REQUEST,
            "Client Closed Request",
            CLIENT_CLOSED_REQUEST,
            "The client closed the connection before the request arrived whole.",
            request_id(),
        )
        return _respond(body)
    if not isinstance(error, PyFlyException):
        log.error("unhandled_error", request_id=request_id(), error_type=type(error).__name__, trace=trace_of(error))
        body = problem_body(
            ProblemType.UNAVAILABLE,
            "Internal error",
            500,
            "Something failed on the server; the request id names it.",
            request_id(),
        )
        return _respond(body)
    slug, status, extensions = _classify(error)
    title = error.title if isinstance(error, DomainError) else _phrase(status)
    detail = str(error) if error.code in _SLUGS else _generic_detail(slug)
    return _respond(problem_body(slug, title, status, detail, request_id(), _jsonable(extensions)))


def _classify(error: PyFlyException) -> tuple[str, int, Mapping[str, Any]]:
    class_status, class_slug = next(
        ((status, slug) for kind, status, slug in _BY_CLASS if isinstance(error, kind)), (400, ProblemType.BAD_REQUEST)
    )
    if error.code in _SLUGS:
        code = cast("str", error.code)
        status = error.status if isinstance(error, DomainError) else _STATUS_OF_SLUG.get(code, class_status)
        return code, status, error.context
    if isinstance(error, ValidationException):
        return ProblemType.VALIDATION.value, 422, {"errors": _pointers(error.context.get("errors"))}
    if isinstance(error, InvalidRequestException) and error.code in _BINDING_CODES:
        location = str(error.context.get("location", "request"))
        name = str(error.context.get("parameter", ""))
        message = "required" if error.code == "MISSING_PARAMETER" else "has the wrong type"
        return ProblemType.VALIDATION.value, 422, {"errors": [{"pointer": f"/{location}/{name}", "message": message}]}
    if class_status >= 500:
        log.error(
            "infrastructure_error", request_id=request_id(), error_type=type(error).__name__, trace=trace_of(error)
        )
        return ProblemType.UNAVAILABLE.value, 503, {"retry_after": error.context.get("retry_after", 1)}
    log.warning("problem_without_slug", request_id=request_id(), error_type=type(error).__name__, code=error.code)
    return class_slug.value, class_status, {}


def _pointers(errors: object) -> list[dict[str, str]]:
    pointers: list[dict[str, str]] = []
    if isinstance(errors, list):
        for item in cast("list[object]", errors)[:50]:
            if isinstance(item, Mapping):
                entry = cast("Mapping[str, object]", item)
                location = entry.get("loc", ())
                parts = cast("Sequence[object]", location) if isinstance(location, list | tuple) else ()
                pointer = "/" + "/".join(str(part) for part in parts)
                pointers.append({"pointer": pointer, "message": str(entry.get("msg", "invalid"))[:200]})
    return pointers


def _generic_detail(slug: str) -> str:
    if slug == ProblemType.VALIDATION.value:
        return "The request does not match the contract."
    if slug == ProblemType.UNAVAILABLE.value:
        return "The service is busy; retry shortly."
    return "The request was refused."


def _phrase(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return "Error"


def _respond(body: dict[str, Any]) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    retry_after = body.get("retry_after")
    if isinstance(retry_after, int):
        headers["Retry-After"] = str(retry_after)
    if body["status"] == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(body, status_code=int(body["status"]), media_type=PROBLEM_JSON, headers=headers)


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in cast("Mapping[object, object]", value).items()}
    if isinstance(value, list | tuple | frozenset | set):
        items = cast("list[object]", list(value))
        return [_jsonable(item) for item in items]
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dt.datetime):
        return format_time(value)
    if isinstance(value, enum.Enum):
        return value.value
    return value


@controller_advice
class ProblemAdvice:
    """Every exception a controller method raises (its handler's refusals included) answers as a problem."""

    @exception_handler(Exception)
    async def problem(self, error: Exception) -> JSONResponse:
        return problem_response(error)
