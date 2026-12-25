"""A worker's health file, as the other workers of its replica and their supervisor read it: readiness fails from any
worker while another worker's LISTEN connection has been down for more than 5 seconds, a file its worker stopped
writing no longer counts, and a reader takes only a health record this user wrote, never a link or other content."""

from __future__ import annotations

import os
import stat
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from pyfly.core import Config

from baton_server.integration.live.components import ListenReadiness
from baton_server.shared.observability.worker_health import (
    STALE_SECONDS,
    WorkerHealth,
    WorkerHealthFile,
    path_of,
    read,
    write,
)
from baton_server.shared.web.health import ShutdownReadiness
from baton_server.shared.web.shutdown import GracefulShutdown
from packages.server.tests.unit.integration.test_live_stream import Source

OTHER = 2_000_000
"""A pid no worker of the test has."""


def readiness(directory: Path) -> ListenReadiness:
    """This worker's LISTEN readiness, with its own connection up, reading the health files in ``directory``."""
    return ListenReadiness(Source([]), WorkerHealthFile(GracefulShutdown(ShutdownReadiness(), Config({})), directory))


@pytest.mark.parametrize(("down", "expected"), [(None, "UP"), (4.9, "UP"), (5.1, "DOWN")])
async def test_another_workers_listen_connection_fails_readiness_only_after_five_seconds_down(
    tmp_path: Path, down: float | None, expected: str
) -> None:
    write(tmp_path, WorkerHealth(OTHER, time.monotonic(), down))
    found: Any = await readiness(tmp_path).health()
    assert found.status == expected
    if expected == "DOWN":
        assert found.details["workers"] == 1
        assert found.details["down_seconds"] >= 5.1


async def test_a_file_its_worker_stopped_writing_no_longer_counts_for_readiness(tmp_path: Path) -> None:
    write(tmp_path, WorkerHealth(OTHER, time.monotonic() - STALE_SECONDS - 1, 60.0))
    found: Any = await readiness(tmp_path).health()
    assert found.status == "UP"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes and links")
def test_a_health_file_is_the_owners_alone_and_a_reader_takes_only_records(tmp_path: Path) -> None:
    write(tmp_path, WorkerHealth(OTHER, 12.5, None))
    assert stat.S_IMODE(path_of(tmp_path, OTHER).stat().st_mode) == 0o600

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    write(elsewhere, WorkerHealth(1, 1.0, 99.0))
    os.symlink(path_of(elsewhere, 1), path_of(tmp_path, 1))  # a link to a valid record
    path_of(tmp_path, 2).write_text('{"written": 1.0, "listen_down": ' + "9" * 2000 + "}")  # too long
    path_of(tmp_path, 3).write_text("not a record")
    path_of(tmp_path, 4).write_text('{"written": true, "listen_down": null}')
    path_of(tmp_path, 5).write_text('{"written": 1.0, "listen_down": -1.0}')
    (tmp_path / "worker-health-x.json").write_text('{"written": 1.0, "listen_down": null}')

    assert read(tmp_path) == [WorkerHealth(OTHER, 12.5, None)]


@pytest.mark.skipif(not hasattr(os, "getuid"), reason="POSIX owners")
def test_a_reader_skips_a_health_record_another_user_owns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A record in the directory that this worker's user does not own, as another user of a shared host could leave
    there, says nothing of this replica's workers: it never fails readiness or has a worker replaced."""
    write(tmp_path, WorkerHealth(OTHER, 12.5, 60.0))
    owner = path_of(tmp_path, OTHER).stat().st_uid
    assert read(tmp_path) == [WorkerHealth(OTHER, 12.5, 60.0)]

    monkeypatch.setattr(os, "getuid", lambda: owner + 1)

    assert read(tmp_path) == []
