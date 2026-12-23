"""The nightly state verification's schedule: once a night, on one replica of the cluster, with room to finish."""

from typing import Any

from baton_server.journal.application.jobs import JournalJobs, StateVerificationJob


def test_the_nightly_state_verification_runs_on_one_replica_under_a_lock_of_its_own() -> None:
    nightly: Any = StateVerificationJob.verify_state
    others = {getattr(JournalJobs, name).__pyfly_scheduled_lock__ for name in ("checkpoints", "retention")}

    assert nightly.__pyfly_scheduled_cron__.split()[2:] == ["*", "*", "*"]  # every day
    assert isinstance(nightly.__pyfly_scheduled_lock__, str)  # a named cluster lock: one replica runs a night
    assert nightly.__pyfly_scheduled_lock__ not in others
    assert nightly.__pyfly_scheduled_lock_ttl__ >= 3600  # a run still going at the lock's end is cancelled
