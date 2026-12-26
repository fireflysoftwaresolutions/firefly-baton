"""Cursor pages: ``limit`` 50 by default, 500 at most; an opaque cursor of the last row's sort keys and id (ADR 0014).

A list sorts on the keys its operation declares in ``x-baton-sort``, with the id last (R50.3); the cursor carries
every one of them, so the next page starts exactly after the last row. A list keyed without an id (policy versions,
plan revisions) carries no id.
"""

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


type SortKey = str | int | None


def _sort_key(value: object) -> SortKey:
    if value is None or (isinstance(value, (str, int)) and not isinstance(value, bool)):
        return value
    raise TypeError("a sort key is a string, an integer or null")


@dataclass(frozen=True, slots=True, init=False)
class Cursor:
    """The position after the last row of a page: its sort keys in the list's order (strings, integers or nulls)
    and its id. ``Cursor(key, id)`` with one key (not a tuple) is the cursor of a one-key sort."""

    keys: tuple[SortKey, ...]
    id: uuid.UUID | None

    def __init__(self, keys: tuple[SortKey, ...] | SortKey, id: uuid.UUID | None) -> None:
        object.__setattr__(self, "keys", keys if isinstance(keys, tuple) else (keys,))
        object.__setattr__(self, "id", id)

    @property
    def sort_key(self) -> SortKey:
        """The first sort key."""
        return self.keys[0] if self.keys else None

    def encode(self) -> str:
        value = [list(self.keys), str(self.id) if self.id is not None else None]
        raw = json.dumps(value, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    @classmethod
    def decode(cls, text: str) -> Cursor:
        try:
            padded = text + "=" * (-len(text) % 4)
            value = cast("Any", json.loads(base64.urlsafe_b64decode(padded.encode("ascii"))))
            keys, row_id = value
            # A one-key cursor of an earlier page is a bare key; a multi-key cursor is the list of keys.
            parsed = tuple(_sort_key(key) for key in keys) if isinstance(keys, list) else (_sort_key(keys),)
            if not parsed:
                raise ValueError("a cursor has at least one key")
            return cls(parsed, uuid.UUID(str(row_id)) if row_id is not None else None)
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
