"""What every context's repositories share when they write a record: the texts a record references, and the
version check of a versioned write.

A record never stores free text: it stores the id of a ``texts`` row, which the journal writes (``Journal.store_text``
sets ``TextField.text_id`` before the record is written, so the record and its journal entry reference one row).
:func:`text_id` takes that id from a ``TextField`` and refuses one that is not stored (``UnstoredTextError``, naming the
table and column); :func:`text_fields` reads them back, read-only, through a table
clause (the journal's ``TextRepository`` is the one writer of ``texts``). An erased text reads as an empty one there;
:func:`unerased_text_fields` leaves it out, for records whose port answers an erased text as None.

:func:`write_versioned` is the guarded atomic update of a versioned row: one ``UPDATE … WHERE version = :based_on``;
when no row matched, the row's current version is read and ``StaleVersion`` (412) raised with it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import column, select, table, update
from sqlalchemy.ext.asyncio import AsyncSession

from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import TextField

_texts = table(
    "texts",
    column("org_id"),
    column("id"),
    column("field"),
    column("body"),
    column("author_member_id"),
    column("commitment"),
    column("erased_at"),
    schema="baton",
)


class UnstoredTextError(ValueError):
    """A record was about to reference a text that is not stored, or to leave a required text out."""

    def __init__(self, column: str, message: str) -> None:
        super().__init__(f"{column}: {message}")
        self.column = column


def text_id(field: TextField | None, column: str) -> uuid.UUID | None:
    """The id of the stored text ``field`` holds, for the reference ``column`` (``table.column``), or None when the
    record has no such text. A text that is not stored yet is refused with ``UnstoredTextError`` naming the column:
    never a row whose reference is silently NULL."""
    if field is None:
        return None
    if field.text_id is None:
        raise UnstoredTextError(column, "the text is not stored; store it (Journal.store_text) before the record")
    return field.text_id


def required_text_id(field: TextField | None, column: str) -> uuid.UUID:
    """As :func:`text_id`, for a column every row has: a missing text is refused too."""
    stored = text_id(field, column)
    if stored is None:
        raise UnstoredTextError(column, "the text is required")
    return stored


async def _texts_of(
    session: AsyncSession, org_id: uuid.UUID, ids: Iterable[uuid.UUID | None], *, erased: bool
) -> dict[uuid.UUID, TextField]:
    wanted = [value for value in dict.fromkeys(ids) if value is not None]
    if not wanted:
        return {}
    criteria = [_texts.c.org_id == org_id, _texts.c.id.in_(wanted)]
    if not erased:
        criteria.append(_texts.c.erased_at.is_(None))
    rows = await session.execute(
        select(_texts.c.id, _texts.c.field, _texts.c.body, _texts.c.author_member_id, _texts.c.commitment).where(
            *criteria
        )
    )
    return {
        row.id: TextField(
            row.field,
            row.body or "",
            row.author_member_id,
            text_id=row.id,
            commitment=bytes(row.commitment) if row.commitment is not None else None,
        )
        for row in rows
    }


async def text_fields(
    session: AsyncSession, org_id: uuid.UUID, ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, TextField]:
    """The texts of ``ids`` (None skipped) as ``TextField`` values with their id and commitment."""
    return await _texts_of(session, org_id, ids, erased=True)


async def unerased_text_fields(
    session: AsyncSession, org_id: uuid.UUID, ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, TextField]:
    """As :func:`text_fields`, without the texts that were erased: their ids are absent from the answer."""
    return await _texts_of(session, org_id, ids, erased=False)


async def write_versioned(
    session: AsyncSession,
    model: type[Any],
    key: Mapping[str, Any],
    values: Mapping[str, Any],
    *,
    based_on: int,
    version_column: str = "version",
) -> None:
    """``UPDATE model SET values WHERE key AND version = based_on``; ``StaleVersion`` with the current version when
    the row moved (or ``LookupError`` when it is gone)."""
    criteria = [getattr(model, name) == value for name, value in key.items()]
    version = getattr(model, version_column)
    result = await session.execute(
        update(model)
        .where(*criteria, version == based_on)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount == 1:  # type: ignore[attr-defined]
        return
    current = await session.scalar(select(version).where(*criteria))
    if current is None:
        raise LookupError(f"{model.__tablename__} {dict(key)} does not exist")
    raise StaleVersion(int(current))
