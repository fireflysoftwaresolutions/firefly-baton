"""Keyset cursors behind the contract's lists (shared/persistence/pages.py): a list that declares nullable sort keys
(``x-baton-sort`` with ``nulls: last``, as ``listInbox``) hands out and reads cursors that carry nulls, while every
other list's cursor keeps its form and still refuses a null key."""

import datetime as dt
import uuid

import pytest
from pyfly.data import KeysetPosition, Window

from baton_server.inbox.adapters.persistence.models import InboxItemModel
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import Cursor, PageRequest
from baton_server.shared.persistence.pages import page_of, position

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ROW = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
CREATED = dt.datetime(2026, 12, 22, 9, 30, 0, 125_000, tzinfo=dt.UTC)
ENDS = dt.datetime(2026, 12, 23, 9, 0, tzinfo=dt.UTC)
ORDERED_BY = ["waiting_since", "ends_at", "created_at"]
NULLABLE = frozenset({"waiting_since", "ends_at"})


def window(**keys: object) -> Window[str]:
    return Window(["a row"], True, KeysetPosition({"org_id": ORG, "id": ROW, **keys}))


def test_a_cursor_with_null_keys_reads_back_as_the_position_after_its_row() -> None:
    page = page_of(
        window(waiting_since=None, ends_at=ENDS, created_at=CREATED),
        lambda row: row,
        sort_property=ORDERED_BY,
        nullable=NULLABLE,
    )
    assert page.next_cursor is not None
    assert Cursor.decode(page.next_cursor) == Cursor((None, "2026-12-23T09:00:00+00:00", CREATED.isoformat()), ROW)
    after = position(
        PageRequest.of(50, page.next_cursor), InboxItemModel, org_id=ORG, sort_property=ORDERED_BY, nullable=NULLABLE
    )
    assert after is not None
    assert after.keys == {"org_id": ORG, "id": ROW, "waiting_since": None, "ends_at": ENDS, "created_at": CREATED}


def test_a_list_without_nullable_keys_keeps_its_cursor_and_refuses_a_null_key() -> None:
    page = page_of(window(created_at=CREATED), lambda row: row, sort_property="created_at")
    assert page.next_cursor == Cursor((CREATED.isoformat(),), ROW).encode()
    forged = Cursor((None,), ROW).encode()
    with pytest.raises(ValidationFailed):
        position(PageRequest.of(50, forged), InboxItemModel, org_id=ORG, sort_property="created_at")
    null_created = Cursor((None, None, None), ROW).encode()
    with pytest.raises(ValidationFailed):  # only the keys the list declares nullable may be null
        position(
            PageRequest.of(50, null_created), InboxItemModel, org_id=ORG, sort_property=ORDERED_BY, nullable=NULLABLE
        )
    with pytest.raises(TypeError):  # nor does a row hand out a null key its list did not declare
        page_of(window(waiting_since=None, ends_at=ENDS, created_at=CREATED), lambda row: row, sort_property=ORDERED_BY)
