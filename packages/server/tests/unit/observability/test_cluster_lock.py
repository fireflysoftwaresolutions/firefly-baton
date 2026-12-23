"""The scheduler's cluster lock at start (ADR 0037): in the prod profile an in-process lock, or no lock bean, refuses to
start the server and ``baton-server job run`` with it; the dev and test profiles warn and start; a lock other
processes see starts in every profile."""

from __future__ import annotations

from typing import Any

import pytest
from pyfly.scheduling.adapters.postgres_lock import PostgresAdvisoryLock
from pyfly.scheduling.lock import DistributedLock, InProcessDistributedLock, LocalLock

from baton_server.configuration import BatonProperties
from baton_server.shared.observability import cluster_lock
from baton_server.shared.observability.cluster_lock import ClusterLockCheck, InProcessClusterLockError


class RecordingLog:
    """The module's logger: the warning is what an operator reads, so the test reads it too."""

    def __init__(self) -> None:
        self.warnings: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **fields: Any) -> None:
        self.warnings.append((event, fields))


def properties(profile: str) -> BatonProperties:
    return BatonProperties.model_construct(profile=profile)


def unused_engine() -> Any:
    raise AssertionError("the check never connects")


@pytest.fixture
def log(monkeypatch: pytest.MonkeyPatch) -> RecordingLog:
    recording = RecordingLog()
    monkeypatch.setattr(cluster_lock, "_log", recording)
    return recording


@pytest.mark.parametrize(
    ("lock", "named"),
    [(LocalLock(), "LocalLock"), (InProcessDistributedLock(), "InProcessDistributedLock"), (None, "no lock bean")],
)
def test_the_prod_profile_refuses_to_start_with_an_in_process_lock_or_none(
    log: RecordingLog, lock: DistributedLock | None, named: str
) -> None:
    check = ClusterLockCheck(properties("prod"), lock)

    with pytest.raises(InProcessClusterLockError, match=named) as refused:
        check.check()

    assert "pyfly.scheduling.lock.provider postgres" in str(refused.value)
    assert log.warnings == []


@pytest.mark.parametrize("profile", ["dev", "test"])
def test_the_dev_and_test_profiles_warn_of_an_in_process_lock_and_start(log: RecordingLog, profile: str) -> None:
    ClusterLockCheck(properties(profile), LocalLock()).check()

    assert len(log.warnings) == 1
    event, fields = log.warnings[0]
    assert "every replica runs every locked job" in event
    assert fields["lock"] == "LocalLock"
    assert fields["profile"] == profile
    assert "pyfly.scheduling.lock.postgres.advisory true" in fields["setting"]


@pytest.mark.parametrize("profile", ["prod", "dev", "test"])
def test_the_postgresql_advisory_lock_starts_in_every_profile_without_a_word(log: RecordingLog, profile: str) -> None:
    ClusterLockCheck(properties(profile), PostgresAdvisoryLock(unused_engine)).check()

    assert log.warnings == []
