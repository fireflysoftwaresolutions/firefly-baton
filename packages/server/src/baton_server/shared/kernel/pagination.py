"""Cursor pages: ``limit`` 50 by default, 500 at most; an opaque cursor of the last sort key and id (ADR 0014)."""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, cast

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import ValidationFailed

DEFAULT_LIMIT = 50
MAX_LIMIT = 500


@dataclass(frozen=True, slots=True)
class Cursor:
    """The position after the last row of a page: its sort key (a string, integer or null) and its id."""

    sort_key: str | int | None
    id: uuid.UUID

    def encode(self) -> str:
        raw = json.dumps([self.sort_key, str(self.id)], separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    @classmethod
    def decode(cls, text: str) -> Cursor:
        try:
            padded = text + "=" * (-len(text) % 4)
            value = cast("Any", json.loads(base64.urlsafe_b64decode(padded.encode("ascii"))))
            sort_key, row_id = value
            if not (sort_key is None or isinstance(sort_key, (str, int))) or isinstance(sort_key, bool):
                raise TypeError("sort key")
            return cls(sort_key, uuid.UUID(str(row_id)))
        except (ValueError, TypeError, binascii.Error, UnicodeError) as error:
            raise ValidationFailed(
                "The cursor is not one this API returned.", errors=[("/cursor", "invalid cursor")]
            ) from error


@dataclass(frozen=True, slots=True)
class PageRequest:
    limit: int = DEFAULT_LIMIT
    after: Cursor | None = None

    @classmethod
    def of(cls, limit: int | None, cursor: str | None) -> PageRequest:
        size = DEFAULT_LIMIT if limit is None else limit
        if not 1 <= size <= MAX_LIMIT:
            raise ValidationFailed(
                f"limit is 1 to {MAX_LIMIT}.", errors=[("/limit", "out of range")], slug=ProblemType.VALIDATION
            )
        return cls(size, Cursor.decode(cursor) if cursor else None)


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: Sequence[T]
    next_cursor: str | None


def page_of[T](rows: Sequence[T], request: PageRequest, cursor_of: Callable[[T], Cursor]) -> Page[T]:
    """Build a page from up to ``limit + 1`` rows read in sort order; ``cursor_of(row)`` gives the row's cursor."""
    if len(rows) > request.limit:
        kept = rows[: request.limit]
        return Page(kept, cursor_of(kept[-1]).encode())
    return Page(rows, None)
