"""The checkpoint sink on pyfly's immutable archive (``pyfly.audit.ArchiveSink`` and ``ArchiveReceiptStore``; ADR
0028, the pyfly design's module table).

Each checkpoint is stored as the object ``"baton-checkpoint-v1\\n" || JCS(body)``, whose SHA-256 is the checkpoint's
digest (contracts/events.md), so the archive's content address is the digest itself and a body that does not match
it cannot be read back. The archive keeps no listing, so each chain also has an index of immutable slots: slot
``k`` of a chain is a receipt reference whose id is ``SHA-256("baton-checkpoint-slot-v1\\n" || org || "\\n" || chain
|| "\\n" || k)``, written once with conditional creation. Slots are filled in order, so reading a chain's checkpoints
from the sink walks its slots until the first empty one, and finding the next free slot is a doubling search
followed by a bisection. Neither the database nor the server can rewrite a slot or an object: a second write of a
slot with other content is refused by the archive (``AuditConflict``), and the writer moves to the next slot.

The archive's errors surface as ``OSError``, which the checkpoint writer counts and retries and the verifier answers
as ``sink_unreadable``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Sequence
from typing import Any, Protocol

from pyfly.audit.archive_models import ArchiveDeliveryReceipt
from pyfly.audit.archive_ports import ArchiveReceiptStore, ArchiveSink
from pyfly.audit.ports import AuditConflict, AuditError

from baton_protocol.canonical import CHECKPOINT_DOMAIN, canonical_json
from baton_server.journal.application.ports import CheckpointSink
from baton_server.journal.domain.verification import Checkpoint, checkpoint_from_body

SLOT_DOMAIN = b"baton-checkpoint-slot-v1\n"
MAX_SLOT_CONFLICTS = 8
"""Concurrent writers of one chain that each took the slot a writer found free, before the write gives up."""


class Startable(Protocol):
    async def start(self) -> None: ...


def checkpoint_content(checkpoint: Checkpoint) -> bytes:
    """The archived bytes: the digest's input, so their SHA-256 is the checkpoint's digest."""
    return CHECKPOINT_DOMAIN + canonical_json(checkpoint.body())


def slot_id(org_id: uuid.UUID, chain_id: uuid.UUID, slot: int) -> str:
    return hashlib.sha256(SLOT_DOMAIN + f"{org_id}\n{chain_id}\n{slot}".encode("ascii")).hexdigest()


def checkpoint_id(digest: str) -> uuid.UUID:
    """A stable id for a checkpoint read from the sink, which keeps none (the service maps it to the database's)."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"baton-checkpoint:{digest}")


class ArchiveCheckpointSink(CheckpointSink):
    def __init__(self, archive: ArchiveSink, slots: ArchiveReceiptStore, *, backend: Startable | None = None) -> None:
        self._archive = archive
        self._slots = slots
        self._backend = backend
        self._started = backend is None
        self._starting = asyncio.Lock()

    async def _ready(self) -> None:
        if self._started:
            return
        async with self._starting:
            if not self._started and self._backend is not None:
                await self._backend.start()
                self._started = True

    async def write(self, checkpoint: Checkpoint) -> str:
        """Store the object, then take the chain's next free slot for it; a slot that already names this
        checkpoint (a retried write) is kept as it is."""
        try:
            await self._ready()
            content = checkpoint_content(checkpoint)
            receipt = await self._archive.put(checkpoint.digest, content)
            slot = await self._next_free(checkpoint.org_id, checkpoint.chain_id, checkpoint.digest)
            if slot is None:
                return f"archive:{checkpoint.digest}"
            for _ in range(MAX_SLOT_CONFLICTS):
                key = slot_id(checkpoint.org_id, checkpoint.chain_id, slot)
                try:
                    await self._slots.record(
                        key, ArchiveDeliveryReceipt(delivery_id=key, segment=receipt, checkpoint=receipt)
                    )
                    return f"archive:{checkpoint.digest}"
                except AuditConflict:
                    taken = await self._slots.lookup(key)
                    if taken is not None and taken.checkpoint.content_id == checkpoint.digest:
                        return f"archive:{checkpoint.digest}"
                    slot += 1
            raise OSError("the checkpoint sink's slots kept changing under the write")
        except AuditError as error:
            raise OSError("the checkpoint sink refused the write") from error

    async def _next_free(self, org_id: uuid.UUID, chain_id: uuid.UUID, digest: str) -> int | None:
        """The first empty slot of the chain; None when the last filled slot already holds ``digest``."""
        if await self._slots.lookup(slot_id(org_id, chain_id, 1)) is None:
            return 1
        filled, empty = 1, 2
        while await self._slots.lookup(slot_id(org_id, chain_id, empty)) is not None:
            filled, empty = empty, empty * 2
        while empty - filled > 1:
            middle = (filled + empty) // 2
            if await self._slots.lookup(slot_id(org_id, chain_id, middle)) is None:
                empty = middle
            else:
                filled = middle
        last = await self._slots.lookup(slot_id(org_id, chain_id, filled))
        if last is not None and last.checkpoint.content_id == digest:
            return None
        return empty

    async def read_all(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> Sequence[Checkpoint]:
        """Every checkpoint in the chain's slots, oldest first; objects of another organization or chain, or that do
        not parse as a checkpoint body, are skipped."""
        try:
            await self._ready()
            found: list[Checkpoint] = []
            slot = 1
            while (receipt := await self._slots.lookup(slot_id(org_id, chain_id, slot))) is not None:
                checkpoint = _parse(await self._archive.get(receipt.checkpoint), receipt.checkpoint.content_id)
                if checkpoint is not None and checkpoint.org_id == org_id and checkpoint.chain_id == chain_id:
                    found.append(checkpoint)
                slot += 1
        except AuditError as error:
            raise OSError("the checkpoint sink cannot be read") from error
        return sorted(found, key=lambda item: (item.last_seq, item.issued_at))

    async def healthy(self) -> bool:
        try:
            await self._ready()
            await self._slots.lookup(slot_id(uuid.UUID(int=0), uuid.UUID(int=0), 1))
        except (AuditError, OSError):
            return False
        return True


def _parse(content: bytes, digest: str) -> Checkpoint | None:
    if not content.startswith(CHECKPOINT_DOMAIN):
        return None
    try:
        body: dict[str, Any] = json.loads(content.removeprefix(CHECKPOINT_DOMAIN))
        checkpoint = checkpoint_from_body(body, checkpoint_id=checkpoint_id(digest))
    except (ValueError, KeyError, TypeError):
        return None
    return checkpoint if checkpoint.digest == digest else None
