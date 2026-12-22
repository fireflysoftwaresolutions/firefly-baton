"""Edge helpers every controller shares (ADR 0014, ADR 0020): ids, versions, pages, times and authored text.

- **Ids.** The API names platform records by TypeID (``prj_…``) and the records hold UUIDs. A path id of another
  kind, or one that is not a TypeID, answers 404 like an unknown record (``baton_protocol.ids``); a query or body id
  that is not one answers 422 ``validation`` with the parameter's pointer.
- **Versions.** A versioned write is based on the version in ``If-Match`` (``"3"``, ``W/"3"`` or ``3``) or, when
  the header is absent, ``base_version`` in the body; with neither the handler answers 428. An ``If-Match`` that
  names no version is refused with 422.
- **Answers.** ``json_answer`` writes a JSON body with the record's ``ETag``; ``page_body`` the contract's
  ``{items, next_cursor}``; ``time_or_none`` RFC 3339 in UTC; ``authored_text`` the contract's ``AuthoredText``
  with the frame agents receive (``shared.kernel.text.frame``).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from baton_protocol.canonical import format_time
from baton_protocol.ids import InvalidTypeIdError, decode, encode
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.text import frame
from baton_server.shared.kernel.versions import etag, parse_if_match


def typeid(prefix: str, value: uuid.UUID) -> str:
    return encode(prefix, value)


def typeid_or_none(prefix: str, value: uuid.UUID | None) -> str | None:
    return encode(prefix, value) if value is not None else None


def path_id(value: str, prefix: str, kind: str) -> uuid.UUID:
    """The record a path names; another kind of id, or no id at all, is an unknown ``kind`` (404)."""
    try:
        return decode(value, prefix)
    except InvalidTypeIdError:
        raise NotFound(kind) from None


def _id(value: str, prefix: str, pointer: str) -> uuid.UUID:
    try:
        return decode(value, prefix)
    except InvalidTypeIdError:
        raise ValidationFailed(
            f"{pointer.rsplit('/', 1)[-1]} is not a {prefix}_ id.", errors=[(pointer, f"not a {prefix}_ id")]
        ) from None


def query_id(value: str | None, prefix: str, name: str) -> uuid.UUID | None:
    """A query parameter's id, or None when it is absent."""
    return _id(value, prefix, f"/query/{name}") if value is not None else None


def query_bool(value: str | None, name: str) -> bool | None:
    """A boolean query parameter as the contract writes it (``true`` or ``false``); pyfly's own conversion would
    read ``false`` as true, so controllers take booleans as text and convert them here."""
    if value is None:
        return None
    if value in ("true", "false"):
        return value == "true"
    raise ValidationFailed(f"{name} is true or false.", errors=[(f"/query/{name}", "true or false")])


def query_time(value: str | None, name: str) -> dt.datetime | None:
    """An RFC 3339 time with its offset (``2026-12-21T17:00:00Z``), or None when absent."""
    if value is None:
        return None
    try:
        moment = dt.datetime.fromisoformat(value) if "T" in value else None
    except ValueError:
        moment = None
    if moment is None or moment.tzinfo is None:
        raise ValidationFailed(f"{name} is an RFC 3339 time.", errors=[(f"/query/{name}", "an RFC 3339 time")])
    return moment


def body_id(value: str | None, prefix: str, pointer: str) -> uuid.UUID | None:
    """A body field's id, or None when it is absent; ``pointer`` is the field's JSON pointer (``/project``)."""
    return _id(value, prefix, pointer) if value is not None else None


def body_ids(values: Iterable[str], prefix: str, pointer: str) -> tuple[uuid.UUID, ...]:
    """The ids of a body array, in order; a bad one names its index (``/evidence/2``)."""
    return tuple(_id(value, prefix, f"{pointer}/{index}") for index, value in enumerate(values))


def based_on(if_match: str | None, base_version: int | None = None) -> int | None:
    """The version a write is based on: ``If-Match`` first, else the body's ``base_version``."""
    if if_match is None:
        return base_version
    version = parse_if_match(if_match)
    if version is None:
        raise ValidationFailed(
            "If-Match names the version you read, as its ETag gave it.",
            errors=[("/header/If-Match", "not a version")],
        )
    return version


def time_or_none(moment: dt.datetime | None) -> str | None:
    return format_time(moment) if moment is not None else None


def authored_text(text: str, author: Mapping[str, Any] | None, *, limit: int) -> dict[str, Any]:
    """The contract's ``AuthoredText``: the text as written, its author's ``MemberRef``, and the frame agents read."""
    name = str(author["display_name"]) if author is not None and "display_name" in author else "unknown"
    return {
        "text": text,
        "author": dict(author) if author is not None else None,
        "framed": frame(text, name, None, limit),
    }


def page_body[T](page: Page[T], render: Callable[[T], Any]) -> dict[str, Any]:
    return {"items": [render(item) for item in page.items], "next_cursor": page.next_cursor}


def json_answer(body: Any, *, status: int = 200, version: int | None = None) -> JSONResponse:
    """A JSON answer; a versioned record's carries ``ETag: "<version>"``."""
    headers = {"ETag": etag(version)} if version is not None else None
    return JSONResponse(body, status_code=status, headers=headers)


async def optional_body[B: BaseModel](request: Request, model: type[B]) -> B:
    """A JSON body the contract makes optional: none reads as the model's defaults; a malformed one is 422."""
    raw = await request.body()
    try:
        return model.model_validate_json(raw) if raw.strip() else model()
    except PydanticValidationError as invalid:
        errors = [("/" + "/".join(str(part) for part in error["loc"]), error["msg"]) for error in invalid.errors()]
        raise ValidationFailed("The body does not match the operation.", errors=errors) from None
