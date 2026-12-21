"""The checkpoint sink the deployment configured (``baton.checkpoint-sink.*``), as the ``CheckpointSink`` bean.

- ``kind: directory`` on a POSIX host: pyfly's ``LocalArchiveAdapter`` on that directory, behind the archive sink
  (``archive.py``); on other hosts the directory sink (``directory.py``), which the server's portable unit suite
  runs on.
- ``kind: none``: no sink. Writes fail and are counted, verification answers ``sink_unreadable`` and readiness
  reports the sink as unhealthy; a verification never falls back to the database's copy (C-BE-26, C-BE-27).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Sequence
from pathlib import Path

from pyfly.audit.local_archive import LocalArchiveAdapter
from pyfly.container import component

from baton_server.configuration import BatonProperties
from baton_server.journal.adapters.sink.archive import ArchiveCheckpointSink
from baton_server.journal.adapters.sink.directory import DirectorySink
from baton_server.journal.application.ports import CheckpointSink
from baton_server.journal.domain.verification import Checkpoint

SINK_ID = "baton-checkpoints"


class NoSink(CheckpointSink):
    """No external sink is configured: nothing can be written to it or read from it."""

    async def write(self, checkpoint: Checkpoint) -> str:
        raise OSError("no checkpoint sink is configured (baton.checkpoint-sink.kind is none)")

    async def read_all(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> Sequence[Checkpoint]:
        raise OSError("no checkpoint sink is configured (baton.checkpoint-sink.kind is none)")

    async def healthy(self) -> bool:
        return False


def sink_for(kind: str, directory: str | None, *, posix: bool = os.name == "posix") -> CheckpointSink:
    if kind != "directory" or directory is None or not directory.strip():
        return NoSink()
    root = Path(directory.strip())
    if posix:
        archive = LocalArchiveAdapter(root, sink_id=SINK_ID)
        return ArchiveCheckpointSink(archive, archive, backend=archive)
    return DirectorySink(root)


@component
class ConfiguredCheckpointSink(CheckpointSink):
    def __init__(self, properties: BatonProperties) -> None:
        settings = properties.checkpoint_sink
        self._sink = sink_for(settings.kind, settings.directory)

    async def write(self, checkpoint: Checkpoint) -> str:
        return await self._sink.write(checkpoint)

    async def read_all(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> Sequence[Checkpoint]:
        return await self._sink.read_all(org_id, chain_id)

    async def healthy(self) -> bool:
        return await self._sink.healthy()
