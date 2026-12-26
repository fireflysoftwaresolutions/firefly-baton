"""The supervisor of a replica's workers tells each worker it starts how many workers the replica runs, in
``_PYFLY_WORKERS``: the worker takes its share of each shared rate budget by that count (C-BE-20), and pyfly's
``server_workers`` gauge reports it. ``SIGTTIN`` and ``SIGTTOU`` change the count, so a worker started after either,
whether added or a replacement, reads the new one; and ``SIGTTIN`` adds no worker past the smallest shared budget, as
``baton-server serve`` starts none past it."""

from __future__ import annotations

import os
import signal
from typing import Any

import pytest
import uvicorn

from baton_server import main
from baton_server.shared.web import security
from baton_server.shared.web.security import SIGN_IN_STARTS, Limit, replica_workers


class Worker:
    """A worker the test never starts: it has no process, and stops at once."""

    pid = None
    exitcode = None

    def terminate(self) -> None:
        pass

    def join(self) -> None:
        pass


def supervisor_of(monkeypatch: pytest.MonkeyPatch, workers: int) -> tuple[main.BatonWorkers, list[int]]:
    """A supervisor of ``workers`` running workers, and the sign-in start share of each worker it starts from now on."""
    monkeypatch.setattr(signal, "signal", lambda *arguments: None)  # the supervisor's handlers stay off this process
    monkeypatch.setenv(main.PYFLY_WORKERS, str(workers))
    supervisor = main.BatonWorkers(uvicorn.Config("baton_server.main:APP", workers=workers), [])
    shares: list[int] = []

    def started() -> Any:
        shares.append(SIGN_IN_STARTS.share(replica_workers()).tokens)
        return Worker()

    monkeypatch.setattr(supervisor, "_started", started)
    supervisor.processes.extend(Worker() for _ in range(workers))  # pyright: ignore[reportArgumentType]
    return supervisor, shares


def test_a_worker_started_after_sigttin_or_sigttou_takes_its_share_by_the_new_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor, shares = supervisor_of(monkeypatch, 4)

    supervisor.handle_ttin()  # 5 workers: 20 sign-in starts over 5
    supervisor.handle_ttou()
    supervisor.handle_ttou()  # 3 workers
    supervisor.processes[0] = supervisor._started()  # a replacement, as for a worker that died

    assert shares == [4, 6]
    assert len(supervisor.processes) == supervisor.processes_num == 3


def test_sigttin_adds_no_worker_past_the_smallest_shared_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each worker takes at least 1 token of a shared budget, so a sixth worker would give a device 6 of the 5 journaled
    refusals: the replica keeps its 5 workers, and the count they read."""
    monkeypatch.setattr(security, "JOURNALED_REFUSALS_PER_DEVICE", Limit(5, 600))
    supervisor, shares = supervisor_of(monkeypatch, 5)

    supervisor.handle_ttin()

    assert shares == []
    assert len(supervisor.processes) == supervisor.processes_num == 5
    assert os.environ[main.PYFLY_WORKERS] == "5"
