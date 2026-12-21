"""RFC 9457 problem details for every error (ADR 0014, C-BE-24): a stable ``type`` per problem, the request id as
``instance``, extension members per type; never a stack trace, SQL, or another organization's ids."""

from __future__ import annotations

import logging
from typing import Any, cast

from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from baton_protocol.problems import ProblemType, problem_type_uri
from baton_server.shared.kernel.errors import DomainError
from baton_server.shared.web.context import request_id

log = logging.getLogger(__name__)
PROBLEM_JSON = "application/problem+json"


def problem_body(
    slug: ProblemType | str,
    title: str,
    status: int,
    detail: str,
    instance: str,
    extensions: dict[str, Any] | None = None,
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


def problem_response(error: DomainError, request: Request) -> JSONResponse:
    headers: dict[str, str] = {"Cache-Control": "no-store"}
    retry_after = error.extensions.get("retry_after")
    if isinstance(retry_after, int):
        headers["Retry-After"] = str(retry_after)
    body = problem_body(
        error.slug, error.title, error.status, error.detail, request_id(request), _jsonable(error.extensions)
    )
    return JSONResponse(body, status_code=error.status, media_type=PROBLEM_JSON, headers=headers)


def _jsonable(value: Any) -> Any:
    import datetime as dt
    import enum
    import uuid

    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in cast("dict[object, object]", value).items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in cast("list[object]", value)]
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dt.datetime):
        from baton_protocol.canonical import format_time

        return format_time(value)
    if isinstance(value, enum.Enum):
        return value.value
    return value


async def domain_error_handler(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, DomainError)  # noqa: S101 - registered for DomainError only
    return problem_response(error, request)


async def validation_error_handler(request: Request, error: Exception) -> JSONResponse:
    """Request models refuse unknown fields (``extra = "forbid"``) and wrong types: 422 with JSON pointers."""
    errors: list[dict[str, str]] = []
    if isinstance(error, ValidationError):
        for item in error.errors()[:50]:
            pointer = "/" + "/".join(str(part) for part in item.get("loc", ()))
            errors.append({"pointer": pointer, "message": str(item.get("msg", "invalid"))[:200]})
    body = problem_body(
        ProblemType.VALIDATION,
        "Validation failed",
        422,
        "The request does not match the contract.",
        request_id(request),
        {"errors": errors},
    )
    return JSONResponse(body, status_code=422, media_type=PROBLEM_JSON, headers={"Cache-Control": "no-store"})


async def internal_error_handler(request: Request, error: Exception) -> JSONResponse:
    """An unexpected error answers 500 with the request id only; the details go to the log, without secrets."""
    log.exception("unhandled error", extra={"request_id": request_id(request)})
    body = problem_body(
        ProblemType.UNAVAILABLE,
        "Internal error",
        500,
        "Something failed on the server; the request id names it.",
        request_id(request),
    )
    return JSONResponse(body, status_code=500, media_type=PROBLEM_JSON, headers={"Cache-Control": "no-store"})
