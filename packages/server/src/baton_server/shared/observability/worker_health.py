"""Each worker's health, kept where the other workers of its replica and their supervisor read it (ADR 0057, ADR 0037).

A replica runs several Uvicorn workers, and each probe of the management port reaches one of them. So that readiness
answers for the replica, whichever worker a probe reaches, each worker writes its health every
:data:`~baton_server.shared.observability.metrics.REFRESH_SECONDS` to a file of its own in the directory the workers
share for their metrics: when it wrote, and how long its live stream's LISTEN connection had been down by then.
``ListenReadiness`` reads the other workers' files, and the supervisor (``baton_server.main.BatonWorkers``) replaces a
worker whose LISTEN connection stays down, or whose event loop stops writing. A worker that stops removes its file at
once, and the supervisor removes the file of a worker that died, so neither counts for the replica any more.

Times are ``time.monotonic()``, which every process of a host reads from the same clock. Each file is replaced whole,
never written in place, so a reader never reads half of one; it is the owner's alone (``0600``), in the workers'
directory, which ``share_across_workers`` makes owner-only. A reader takes only a regular file of this user, never a
link, of at most :data:`FILE_LIMIT` bytes, and skips one it cannot read as a health record, so a file put there by
someone else can neither crash a probe nor be followed elsewhere.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import os
import stat
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Final, TypeIs

from pyfly.container import component
from pyfly.container.types import NoAutowire
from pyfly.context import post_construct, pre_destroy
from pyfly.logging import get_logger
from pyfly.observability.multiprocess import is_multiprocess

from baton_server.shared.observability.metrics import HEALTH_FILE_PREFIX, MULTIPROCESS_DIRECTORY, REFRESH_SECONDS
from baton_server.shared.web.shutdown import GracefulShutdown

STALE_SECONDS: Final = 5.0
"""A file not written for this long no longer counts for readiness: its worker has stopped or its event loop is stuck,
which its supervisor sees to."""
FILE_LIMIT: Final = 1024
"""The most bytes a reader reads of a health file; a record is under 100."""
_SUFFIX: Final = ".json"

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class WorkerHealth:
    """A worker's health as it wrote it at ``written``: ``listen_down`` is how long its LISTEN connection had been down
    then, ``None`` while it listened."""

    pid: int
    written: float
    listen_down: float | None

    def listen_down_at(self, now: float) -> float | None:
        """How long the LISTEN connection has been down at ``now``, if it was down when the worker last wrote."""
        return None if self.listen_down is None else self.listen_down + max(0.0, now - self.written)

    def fresh(self, now: float) -> bool:
        return now - self.written <= STALE_SECONDS


def path_of(directory: Path, pid: int) -> Path:
    return directory / f"{HEALTH_FILE_PREFIX}{pid}{_SUFFIX}"


def write(directory: Path, health: WorkerHealth) -> None:
    """Replace the worker's file with ``health``, as one file made owner-only from the start."""
    record = json.dumps({"written": health.written, "listen_down": health.listen_down}).encode()
    descriptor, temporary = tempfile.mkstemp(prefix=f".{HEALTH_FILE_PREFIX}", dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(record)
        os.replace(temporary, path_of(directory, health.pid))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def remove(directory: Path, pid: int) -> None:
    with contextlib.suppress(OSError):
        path_of(directory, pid).unlink()


def read(directory: Path) -> list[WorkerHealth]:
    """Every worker's health in ``directory``, by pid; a file that is not a health record of this user is skipped."""
    records: list[WorkerHealth] = []
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return records
    for entry in entries:
        pid = entry.name.removeprefix(HEALTH_FILE_PREFIX).removesuffix(_SUFFIX)
        if not entry.name.startswith(HEALTH_FILE_PREFIX) or not entry.name.endswith(_SUFFIX) or not pid.isdigit():
            continue
        record = _record(Path(entry.path), int(pid))
        if record is not None:
            records.append(record)
    return sorted(records, key=lambda record: record.pid)


def _record(path: Path, pid: int) -> WorkerHealth | None:
    try:
        status = path.lstat()
        if not stat.S_ISREG(status.st_mode) or status.st_size > FILE_LIMIT:
            return None
        if hasattr(os, "getuid") and status.st_uid != os.getuid():
            return None
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as file:
            values = json.loads(file.read(FILE_LIMIT))
    except (OSError, ValueError):
        return None
    if not isinstance(values, dict):
        return None
    written, down = values.get("written"), values.get("listen_down")
    if not _seconds(written) or not (down is None or (_seconds(down) and down >= 0)):
        return None
    return WorkerHealth(pid, float(written), None if down is None else float(down))


def _seconds(value: object) -> TypeIs[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


@component
class WorkerHealthFile:
    """This worker's health file, written every ``REFRESH_SECONDS`` from its event loop while a replica of several
    workers serves, and removed as soon as the worker is asked to stop."""

    def __init__(self, shutdown: GracefulShutdown, directory: Annotated[Path | None, NoAutowire] = None) -> None:
        self._listen: Callable[[], float | None] = lambda: None
        self._directory = directory
        self._writing: asyncio.Task[None] | None = None
        shutdown.on_stop(self.leave)

    def watch_listen(self, down_for: Callable[[], float | None]) -> None:
        """Write how long ``down_for`` says the LISTEN connection has been down, ``None`` while it listens."""
        self._listen = down_for

    def others(self, now: float) -> list[WorkerHealth]:
        """The health the replica's other workers wrote in the last ``STALE_SECONDS``; none with a single worker."""
        if self._directory is None:
            return []
        own = os.getpid()
        return [record for record in read(self._directory) if record.pid != own and record.fresh(now)]

    @post_construct
    async def start(self) -> None:
        chosen = os.environ.get(MULTIPROCESS_DIRECTORY)
        if self._directory is None and chosen and is_multiprocess():
            self._directory = Path(chosen)
        if self._directory is not None:
            self._writing = asyncio.create_task(self._write_every(REFRESH_SECONDS), name="baton-worker-health")

    def leave(self) -> None:
        """The worker stops: its file goes now, so its health no longer counts for the replica."""
        if self._writing is not None:
            self._writing.cancel()
        if self._directory is not None:
            remove(self._directory, os.getpid())

    @pre_destroy
    async def stop(self) -> None:
        self.leave()
        if self._writing is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self._writing
            self._writing = None

    def write_now(self) -> None:
        if self._directory is None:
            return
        try:
            write(self._directory, WorkerHealth(os.getpid(), time.monotonic(), self._listen()))
        except OSError:
            _log.warning("this worker's health could not be written", directory=str(self._directory))

    async def _write_every(self, seconds: float) -> None:
        while True:
            self.write_now()
            await asyncio.sleep(seconds)
