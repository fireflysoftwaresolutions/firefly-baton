"""The contract's ``DataRequest``, ``DataRequestPage`` and ``DataRequestLink`` bodies, with the member as a
``MemberRef`` (names resolved when read)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from typing import Any

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.privacy.domain.requests import DataRequest
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.references import ReferenceBook, References

type Body = dict[str, Any]


def _time(moment: dt.datetime | None) -> str | None:
    return format_time(moment) if moment is not None else None


def artifact_url(request: DataRequest, reference: str) -> str:
    return f"/v1/data-requests/{encode('dsr', request.id)}/artifact?ref={reference}"


@service
class DataRequestBodies:
    def __init__(self, references: References) -> None:
        self._references = references

    async def request(self, request: DataRequest) -> Body:
        return (await self._render(request.org_id, [request]))[0]

    async def page(self, page: Page[DataRequest]) -> Body:
        items = await self._render(page.items[0].org_id, page.items) if page.items else []
        return {"items": items, "next_cursor": page.next_cursor}

    @staticmethod
    def link(request: DataRequest, reference: str, expires_at: dt.datetime) -> Body:
        return {"url": artifact_url(request, reference), "expires_at": format_time(expires_at)}

    async def _render(self, org_id: Any, requests: Sequence[DataRequest]) -> list[Body]:
        book = await self._references.book(org_id, members={request.member_id for request in requests})
        return [self._one(book, request) for request in requests]

    @staticmethod
    def _one(book: ReferenceBook, request: DataRequest) -> Body:
        member = book.member(request.member_id) or {"id": encode("mbr", request.member_id), "display_name": ""}
        return {
            "id": encode("dsr", request.id),
            "kind": request.kind.value,
            "member": member,
            "state": request.state.value,
            "due_at": format_time(request.due_at),
            "completed_at": _time(request.completed_at),
            "download_until": _time(request.download_until),
            "downloaded_at": _time(request.downloaded_at),
            "created_at": format_time(request.created_at),
        }
