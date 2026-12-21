"""Journal entries, text commitments and the hash chain (ADR 0004, ADR 0016, contracts/events.md).

The canonical content of an entry is built here, in one place, and hashed with the previous hash of its chain. The
content holds ids, times, metadata and text commitments only: free text and names never enter it, so erasure and
retention keep every chain verifying.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import hashlib
import secrets
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from baton_protocol.canonical import ZERO_HASH, canonical_json, entry_hash, format_time
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.events import DomainEvent, TextField

ENTRY_VERSION = 1
SALT_BYTES = 16
MAX_TEXT_LENGTH = 200_000
MAX_PAYLOAD_BYTES = 32_768
MAX_SUBJECT_ID = 600  # journal_entries.subject_id is text of at most 600 characters


def canonical_value(value: Any) -> Any:
    """Turn a payload value into the restricted canonical domain: UUIDs as strings, times in the fixed form,
    enums as their values, tuples and sets as lists (sets sorted)."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, enum.Enum):
        return canonical_value(value.value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dt.datetime):
        return format_time(value)
    if isinstance(value, Mapping):
        return {str(key): canonical_value(item) for key, item in cast("Mapping[object, object]", value).items()}
    if isinstance(value, (set, frozenset)):
        return sorted(canonical_value(item) for item in cast("Iterable[object]", value))
    if isinstance(value, (list, tuple)):
        return [canonical_value(item) for item in cast("Iterable[object]", value)]
    raise TypeError(f"{type(value).__name__} cannot appear in a journal payload")


@dataclass(frozen=True, slots=True)
class StoredText:
    """A free text with its salted commitment (``SHA-256(salt || utf8(body))``); erasure deletes body and salt."""

    id: uuid.UUID
    field: str
    body: str = dataclasses.field(repr=False)
    salt: bytes = dataclasses.field(repr=False)
    commitment: bytes
    author_member_id: uuid.UUID | None

    @classmethod
    def commit(cls, text_id: uuid.UUID, text: TextField) -> StoredText:
        if len(text.text) > MAX_TEXT_LENGTH:
            raise ValueError("a free text is at most 200,000 characters")
        salt = secrets.token_bytes(SALT_BYTES)
        return cls(text_id, text.field, text.text, salt, commitment(salt, text.text), text.author_member_id)


def commitment(salt: bytes, body: str) -> bytes:
    return hashlib.sha256(salt + body.encode("utf-8")).digest()


@dataclass(frozen=True, slots=True)
class ClientInfo:
    """What the client said about the fact: its own sequence and time (information only) and whether it was buffered."""

    seq: int | None = None
    time: dt.datetime | None = None
    outage: bool = False

    def canonical(self) -> dict[str, Any]:
        return {"seq": self.seq, "time": format_time(self.time) if self.time else None, "outage": self.outage}


@dataclass(frozen=True, slots=True)
class JournalPath:
    """A path an entry names, for queries by path and the claims map (``journal_paths``)."""

    source_id: uuid.UUID
    path: str
    path_key: str
    role: str


@dataclass(frozen=True, slots=True)
class ChainHead:
    chain_id: uuid.UUID
    seq: int
    hash: str
    first_retained_seq: int = 1
    retained_prev_hash: str = ZERO_HASH


@dataclass(frozen=True, slots=True)
class Entry:
    """A sealed entry: its canonical content, hashes, and the texts and paths stored beside it."""

    org_id: uuid.UUID
    chain_id: uuid.UUID
    seq: int
    id: uuid.UUID
    type: str
    type_version: int
    recorded_at: dt.datetime
    subject_type: str
    subject_id: str
    project_id: uuid.UUID | None
    attribution: Attribution
    payload: Mapping[str, Any]
    text_refs: tuple[tuple[str, uuid.UUID, str], ...]
    client: ClientInfo
    prev_hash: str
    hash: str
    texts: tuple[StoredText, ...] = ()
    paths: tuple[JournalPath, ...] = ()

    def content(self) -> dict[str, Any]:
        return entry_content(
            org_id=self.org_id,
            chain_id=self.chain_id,
            seq=self.seq,
            entry_id=self.id,
            type_=self.type,
            type_version=self.type_version,
            recorded_at=self.recorded_at,
            subject_type=self.subject_type,
            subject_id=self.subject_id,
            project_id=self.project_id,
            attribution=self.attribution,
            payload=self.payload,
            text_refs=self.text_refs,
            client=self.client,
        )


def entry_content(
    *,
    org_id: uuid.UUID,
    chain_id: uuid.UUID,
    seq: int,
    entry_id: uuid.UUID,
    type_: str,
    type_version: int,
    recorded_at: dt.datetime,
    subject_type: str,
    subject_id: str,
    project_id: uuid.UUID | None,
    attribution: Attribution,
    payload: Mapping[str, Any],
    text_refs: Sequence[tuple[str, uuid.UUID, str]],
    client: ClientInfo,
) -> dict[str, Any]:
    """The canonical content of contracts/events.md, every key present."""
    return {
        "v": ENTRY_VERSION,
        "org": str(org_id),
        "chain": str(chain_id),
        "seq": seq,
        "id": str(entry_id),
        "type": type_,
        "type_version": type_version,
        "recorded_at": format_time(recorded_at),
        "subject": {"type": subject_type, "id": subject_id},
        "project": str(project_id) if project_id else None,
        "attribution": attribution.canonical(),
        "trust": attribution.trust.value,
        "payload": canonical_value(payload),
        "texts": [{"field": name, "text": str(text_id), "commitment": digest} for name, text_id, digest in text_refs],
        "client": client.canonical(),
    }


def seal(
    *,
    head: ChainHead,
    org_id: uuid.UUID,
    entry_id: uuid.UUID,
    event: DomainEvent,
    recorded_at: dt.datetime,
    project_id: uuid.UUID | None,
    attribution: Attribution,
    text_ids: Iterable[uuid.UUID],
    client: ClientInfo | None = None,
    paths: Sequence[JournalPath] = (),
) -> Entry:
    """Build the next entry of the chain whose head is locked, with its texts committed."""
    client_info = client or ClientInfo()
    subject_id = str(event.subject_id)
    if len(subject_id) > MAX_SUBJECT_ID:
        raise ValueError(f"a journal subject id is at most {MAX_SUBJECT_ID} characters")
    ids = list(text_ids)
    if len(ids) != len(event.texts):
        raise ValueError("one text id per text of the event")
    new_texts: list[StoredText] = []
    refs_list: list[tuple[str, uuid.UUID, str]] = []
    for text_id, text in zip(ids, event.texts, strict=True):
        if text.text_id is not None and text.commitment is not None:
            refs_list.append((text.field, text.text_id, text.commitment.hex()))
            continue
        stored = StoredText.commit(text_id, text)
        new_texts.append(stored)
        refs_list.append((stored.field, stored.id, stored.commitment.hex()))
    texts = tuple(new_texts)
    refs = tuple(refs_list)
    payload = canonical_value(event.payload)
    if len(canonical_json(payload)) > MAX_PAYLOAD_BYTES:
        raise ValueError("a journal payload is at most 32 KiB")
    seq = head.seq + 1
    content = entry_content(
        org_id=org_id,
        chain_id=head.chain_id,
        seq=seq,
        entry_id=entry_id,
        type_=event.type,
        type_version=event.type_version,
        recorded_at=recorded_at,
        subject_type=event.subject_type,
        subject_id=subject_id,
        project_id=project_id,
        attribution=attribution,
        payload=payload,
        text_refs=refs,
        client=client_info,
    )
    digest = entry_hash(canonical_json(content), head.hash)
    return Entry(
        org_id=org_id,
        chain_id=head.chain_id,
        seq=seq,
        id=entry_id,
        type=event.type,
        type_version=event.type_version,
        recorded_at=recorded_at,
        subject_type=event.subject_type,
        subject_id=subject_id,
        project_id=project_id,
        attribution=attribution,
        payload=payload,
        text_refs=refs,
        client=client_info,
        prev_hash=head.hash,
        hash=digest,
        texts=texts,
        paths=tuple(paths),
    )


def recompute_hash(content: Mapping[str, Any], prev_hash: str) -> str:
    return entry_hash(canonical_json(content), prev_hash)
