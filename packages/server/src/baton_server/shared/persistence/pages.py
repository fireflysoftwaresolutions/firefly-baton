"""Keyset pages behind the contract's cursors (ADR 0014): the ports take ``shared.kernel.pagination.PageRequest``
and return ``Page``; the repositories scroll with pyfly's ``Repository.scroll``, ``Sort`` and ``KeysetPosition``.

The contract's opaque cursor is the kernel's ``Cursor``: the last row's sort key and id. :func:`position` rebuilds
the pyfly position from it (the organization comes from the call, so a cursor never names one), and
:func:`page_of` turns a pyfly ``Window`` back into a page whose ``next_cursor`` is the window's ``next_position``.
Every scroll orders by its sort property in the contract's direction and then by the row id ascending
(``x-baton-sort``); the primary key's ``org_id`` is filtered by equality, so its place in the order changes nothing.

pyfly's keyset predicate is an ``OR`` of prefix equalities, which PostgreSQL does not turn into an index range on
its own: :func:`bound` adds the redundant ``<sort> <= :last`` (or ``>=``) that starts the index scan at the cursor,
so a deep page costs what the first one does.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from pyfly.data import KeysetPosition, Order, Sort, Window
from pyfly.data.relational.sqlalchemy import Specification
from sqlalchemy import Select

from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest

type SortKey = str | int | dt.date | dt.datetime | uuid.UUID | None


def sort_by(*orders: Order) -> Sort:
    """A multi-key order (``x-baton-sort`` with several keys), then the id ascending."""
    return Sort((*orders, Order.asc("id")))


def properties_of(order: Sort) -> list[str]:
    """The sort properties a cursor carries: every key but the trailing id."""
    return [item.property for item in order.orders if item.property != "id"]


def sort(property_name: str | None, *, descending: bool = True) -> Sort:
    """A list's order as the contract declares it (``x-baton-sort``): its key in the given direction, then the id
    ascending, which breaks ties; ``id`` alone when the list has no key of its own."""
    if property_name is None:
        return Sort((Order.asc("id"),))
    return Sort(((Order.desc if descending else Order.asc)(property_name), Order.asc("id")))


def _decode(model: type[Any], property_name: str, value: str | int | None) -> SortKey:
    column_type = getattr(model, property_name).type
    python_type = getattr(column_type, "python_type", None)
    try:
        if value is None:
            raise ValueError("a keyset sort key is never null")
        if python_type is dt.date:
            if not isinstance(value, str):
                raise TypeError("a date sort key is an ISO 8601 string")
            return dt.date.fromisoformat(value)
        if python_type is dt.datetime:
            if not isinstance(value, str):
                raise TypeError("a time sort key is an ISO 8601 string")
            decoded = dt.datetime.fromisoformat(value)
            if decoded.tzinfo is None:
                raise ValueError("a time sort key carries its offset")
            return decoded
        if python_type is uuid.UUID:
            return uuid.UUID(str(value))
        if python_type is int:
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError("an integer sort key")
            return value
        if not isinstance(value, str):
            raise TypeError("a text sort key")
        return value
    except (TypeError, ValueError) as error:
        raise _invalid() from error


def _encode(value: Any) -> str | int:
    if isinstance(value, dt.date):  # a datetime is a date too
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, int | str) and not isinstance(value, bool):
        return value
    raise TypeError(f"a keyset sort key of type {type(value).__name__} has no cursor form")


def _names(sort_property: str | Sequence[str] | None) -> list[str]:
    if sort_property is None:
        return []
    return [sort_property] if isinstance(sort_property, str) else list(sort_property)


def _invalid() -> ValidationFailed:
    return ValidationFailed("The cursor is not one this API returned.", errors=[("/cursor", "invalid cursor")])


def position(
    page: PageRequest, model: type[Any], *, org_id: uuid.UUID, sort_property: str | Sequence[str] | None
) -> KeysetPosition | None:
    """The pyfly position after the cursor's row, or None for the first page; ``sort_property`` names the keys
    the cursor carries, in order (one name, or several for a multi-key list)."""
    if page.after is None:
        return None
    names = _names(sort_property)
    if page.after.id is None or len(page.after.keys) != max(len(names), 1):
        raise _invalid()
    keys: dict[str, Any] = {"org_id": org_id, "id": page.after.id}
    for name, value in zip(names, page.after.keys, strict=False):
        keys[name] = _decode(model, name, value)
    return KeysetPosition(keys)


def page_of[M, T](window: Window[M], item: Callable[[M], T], *, sort_property: str | Sequence[str] | None) -> Page[T]:
    """The page of ``window``'s rows as ``item`` maps them; ``next_cursor`` when more rows follow."""
    items: Sequence[T] = [item(row) for row in window.items]
    if not window.has_next or window.next_position is None:
        return Page(items, None)
    keys = window.next_position.keys
    names = _names(sort_property)
    sort_keys = tuple(_encode(keys[name]) for name in names) if names else (None,)
    return Page(items, Cursor(sort_keys, keys["id"]).encode())


def cursor_of(sort_keys: Sequence[Any], row_id: uuid.UUID) -> str:
    """The cursor after a row whose sort keys are ``sort_keys`` (in the list's order) and whose id is ``row_id``: the
    form :func:`page_of` writes and :func:`position` reads, for a page built outside ``Repository.scroll``."""
    return Cursor(tuple(_encode(value) for value in sort_keys) if sort_keys else (None,), row_id).encode()


def bound[M](spec: Specification[M] | None, position_: KeysetPosition | None, sort_: Sort) -> Specification[M]:
    """``spec`` narrowed to the rows at or after ``position_`` on the first sort property, so the index range starts
    at the cursor (module documentation); pyfly's keyset predicate stays the exact one."""
    first = sort_.orders[0]
    value = position_.keys.get(first.property) if position_ is not None else None

    def narrow(root: Any, statement: Select[Any]) -> Select[Any]:
        narrowed = spec.to_predicate(root, statement) if spec is not None else statement
        if value is None:
            return narrowed
        column = getattr(root, first.property)
        return narrowed.where(column <= value if first.direction == "desc" else column >= value)

    return Specification(narrow)
