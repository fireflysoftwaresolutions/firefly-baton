"""A checkpoint sink on a directory of another volume or host (overview, "Decisions needed" 3, option B).

Each checkpoint is written once as ``<chain>/<last_seq>-<digest>.json`` with exclusive creation, so an existing
file is never replaced; reading recomputes each body's digest and skips files whose content does not match their
name. The directory must be writable by the server and not by the database operator.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from baton_server.journal.domain.verification import Checkpoint, checkpoint_from_body


class DirectorySink:
    def __init__(self, root: Path) -> None:
        self._root = root

    def _path(self, checkpoint: Checkpoint) -> Path:
        return self._root / str(checkpoint.chain_id) / f"{checkpoint.last_seq}-{checkpoint.digest}.json"

    async def write(self, checkpoint: Checkpoint) -> str:
        """Write once; raise ``FileExistsError`` rather than replace (the caller retries failed writes later)."""
        path = self._path(checkpoint)
        body = json.dumps(checkpoint.body(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        await asyncio.to_thread(self._write_new, path, body)
        return f"file:{checkpoint.chain_id}/{path.name}"

    @staticmethod
    def _write_new(path: Path, body: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o440)
        try:
            os.write(descriptor, body)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    async def read_all(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> Sequence[Checkpoint]:
        """Every checkpoint of the chain whose body matches its file name, oldest first; ``OSError`` when the
        directory cannot be read (verification then answers ``sink_unreadable``)."""
        return await asyncio.to_thread(self._read_all, org_id, chain_id)

    def _read_all(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> list[Checkpoint]:
        if not self._root.is_dir():
            raise FileNotFoundError(f"checkpoint sink {self._root} is not a directory")
        folder = self._root / str(chain_id)
        if not folder.is_dir():
            return []
        found: list[Checkpoint] = []
        for path in sorted(folder.glob("*-*.json")):
            seq_text, _, digest_text = path.stem.partition("-")
            try:
                body: dict[str, Any] = json.loads(path.read_bytes())
                checkpoint = checkpoint_from_body(body, checkpoint_id=uuid.uuid5(uuid.NAMESPACE_URL, path.name))
            except (ValueError, KeyError, TypeError):
                continue
            if checkpoint.digest != digest_text or str(checkpoint.last_seq) != seq_text or checkpoint.org_id != org_id:
                continue
            found.append(checkpoint)
        return sorted(found, key=lambda item: (item.last_seq, item.issued_at))

    async def healthy(self) -> bool:
        return await asyncio.to_thread(lambda: self._root.is_dir() and os.access(self._root, os.W_OK))
