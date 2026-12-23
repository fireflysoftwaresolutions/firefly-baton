"""The scheduler's cluster lock is shared by every replica, or the server says so at start (ADR 0037).

pyfly picks the lock of ``@scheduled(lock=...)`` from ``pyfly.scheduling.lock.provider``; ``pyfly.yaml`` sets
``postgres`` with advisory locks for every profile. With ``none`` or ``memory``, or with a provider whose library is
missing (``redis`` without ``redis.asyncio``), pyfly falls back to an in-process lock without a word, and every replica
runs every locked job: the hourly sign-in notices would go out once per replica. ``baton-server job run`` takes the
context's lock as well, and pyfly's local lock when the context has none.

:class:`ClusterLockCheck` reads the lock the context ended up with once its beans exist. In the prod profile an
in-process lock, or none, refuses to start the server, and so ``job run``, which starts the same context; in the dev
and test profiles, which may run a single process, it logs a warning that names the setting.
"""

from __future__ import annotations

from typing import Final

from pyfly.container import component
from pyfly.context import post_construct
from pyfly.logging import get_logger
from pyfly.scheduling.lock import DistributedLock, InProcessDistributedLock, LocalLock

from baton_server.configuration import BatonProperties

IN_PROCESS: Final = (LocalLock, InProcessDistributedLock)
"""pyfly's locks that no other process sees."""

SETTING: Final = "pyfly.scheduling.lock.provider postgres with pyfly.scheduling.lock.postgres.advisory true"

_log = get_logger(__name__)


class InProcessClusterLockError(RuntimeError):
    """The prod profile's scheduler would lock its jobs in this process only."""


def in_process(lock: DistributedLock | None) -> bool:
    """Whether ``lock`` (None: the context has no lock bean, so pyfly's local lock) keeps out nothing of another
    process."""
    return lock is None or isinstance(lock, IN_PROCESS)


def described(lock: DistributedLock | None) -> str:
    return "no lock bean, so pyfly's LocalLock" if lock is None else type(lock).__name__


@component
class ClusterLockCheck:
    def __init__(self, properties: BatonProperties, lock: DistributedLock | None = None) -> None:
        self._profile = properties.profile
        self._lock = lock

    @post_construct
    def check(self) -> None:
        if not in_process(self._lock):
            return
        if self._profile == "prod":
            raise InProcessClusterLockError(
                f"the scheduler's cluster lock is in-process ({described(self._lock)}): every replica would run every "
                f"locked job, and baton-server job run would run beside them; the prod profile needs {SETTING}, as "
                "pyfly.yaml sets it"
            )
        _log.warning(
            "the scheduler's cluster lock is in-process: every replica runs every locked job",
            lock=described(self._lock),
            profile=self._profile,
            setting=SETTING,
        )
