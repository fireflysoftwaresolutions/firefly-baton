"""The journal's answers in the contract's shapes: ``JournalEntry``, ``Chain``, ``Checkpoint`` and
``VerificationResult`` (contracts/openapi.yaml).

An entry names its attribution through ``References`` (one batch read per page) and its texts through the
``TextStore``: an erased text answers ``text: null`` with ``erased: true``, while its commitment stays, as it is
part of the hashed content (ADR 0016). Payloads are the canonical payloads exactly as hashed.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.journal.application.ports import ChainSummary, TextStore, TextView
from baton_server.journal.domain.entries import MAX_TEXT_LENGTH, Entry
from baton_server.journal.domain.verification import Checkpoint, VerificationResult
from baton_server.shared.kernel.events import ChainKind
from baton_server.shared.kernel.ids import subject_typeid
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.references import ReferenceBook, References
from baton_server.shared.kernel.text import frame

type Body = dict[str, Any]


def _id(prefix: str, value: uuid.UUID | None) -> str | None:
    return encode(prefix, value) if value is not None else None


def checkpoint_body(checkpoint: Checkpoint) -> Body:
    return {
        "id": encode("ckp", checkpoint.id),
        "chain": encode("chn", checkpoint.chain_id),
        "reason": checkpoint.reason.value,
        "body": checkpoint.body(),
        "digest": checkpoint.digest,
        "signature": None,
        "issued_at": format_time(checkpoint.issued_at),
    }


def chain_body(summary: ChainSummary, latest: Checkpoint | None) -> Body:
    kind = summary.ref.kind
    return {
        "id": encode("chn", summary.id),
        "kind": kind.value,
        "project": _id("prj", summary.ref.owner_id) if kind is ChainKind.PROJECT else None,
        "initiative": _id("ini", summary.ref.owner_id) if kind is ChainKind.INITIATIVE else None,
        "head_seq": summary.head.seq,
        "head_hash": summary.head.hash,
        "first_retained_seq": summary.head.first_retained_seq,
        "latest_checkpoint": checkpoint_body(latest) if latest is not None else None,
    }


def verification_body(chain_id: uuid.UUID, result: VerificationResult, verified_at: dt.datetime) -> Body:
    return {
        "chain": encode("chn", chain_id),
        "verified": result.verified,
        "entries": result.entries,
        "first_seq": result.first_seq,
        "last_seq": result.last_seq,
        "last_hash": result.last_hash,
        "anchored_by": _id("ckp", result.anchored_by),
        "checkpoints_checked": result.checkpoints_checked,
        "failure": result.failure.value if result.failure is not None else None,
        "at_seq": result.at_seq,
        "at_checkpoint": _id("ckp", result.at_checkpoint),
        "verified_at": format_time(verified_at),
    }


def _text_body(
    field: str, text_id: uuid.UUID, commitment: str, view: TextView | None, book: ReferenceBook
) -> dict[str, Any]:
    gone = view is None or view.erased or view.body is None
    text: dict[str, Any] | None = None
    if view is not None and view.body is not None and not view.erased:
        author = book.member(view.author_member_id)
        name = str(author["display_name"]) if author is not None and "display_name" in author else "unknown"
        text = {"text": view.body, "author": author, "framed": frame(view.body, name, None, MAX_TEXT_LENGTH)}
    return {"field": field, "text": text, "commitment": commitment, "erased": gone}


def entry_body(entry: Entry, book: ReferenceBook, texts: Mapping[uuid.UUID, TextView]) -> Body:
    return {
        "id": encode("jre", entry.id),
        "chain": encode("chn", entry.chain_id),
        "seq": entry.seq,
        "type": entry.type,
        "type_version": entry.type_version,
        "recorded_at": format_time(entry.recorded_at),
        "subject": {"type": entry.subject_type, "id": subject_typeid(entry.subject_type, entry.subject_id)},
        "project": _id("prj", entry.project_id),
        "attribution": book.attribution(entry.attribution, entry.recorded_at),
        "payload": dict(entry.payload),
        "texts": [
            _text_body(field, text_id, commitment, texts.get(text_id), book)
            for field, text_id, commitment in entry.text_refs
        ],
        "client": {
            "seq": entry.client.seq,
            "time": format_time(entry.client.time) if entry.client.time is not None else None,
            "outage": entry.client.outage,
        },
        "prev_hash": entry.prev_hash,
        "hash": entry.hash,
    }


@service
class JournalBodies:
    def __init__(self, references: References, texts: TextStore) -> None:
        self._references = references
        self._texts = texts

    async def entries(self, org_id: uuid.UUID, entries: Sequence[Entry]) -> list[Body]:
        """One batch read of the references and one of the texts for the whole list."""
        text_ids = [text_id for entry in entries for _, text_id, _ in entry.text_refs]
        texts = await self._texts.bodies(org_id, text_ids) if text_ids else {}
        authors = {view.author_member_id for view in texts.values() if view.author_member_id is not None}
        book = await self._references.book(
            org_id, attributions=[entry.attribution for entry in entries], members=authors
        )
        return [entry_body(entry, book, texts) for entry in entries]

    async def entry(self, org_id: uuid.UUID, entry: Entry) -> Body:
        return (await self.entries(org_id, [entry]))[0]

    async def entry_page(self, org_id: uuid.UUID, page: Page[Entry]) -> Body:
        return {"items": await self.entries(org_id, page.items), "next_cursor": page.next_cursor}
