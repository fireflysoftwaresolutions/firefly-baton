"""The checkpoint sink in the replica's readiness details, never as a reason to fail it (ADR 0037 decision 1).

ADR 0037 fails readiness for four reasons only: PostgreSQL not answering within 1 second, the LISTEN connection down
for more than 5 seconds, migrations behind the code, and shutdown. The sink is not one of them, on purpose: every
replica writes to the same sink, so a sink that cannot write would take every replica out of the load balancer at
once and turn a verification outage into a full outage, while nothing is lost: checkpoints wait in memory and are
retried every 30 seconds, and verification answers ``sink_unreadable`` until the sink is back (the failure catalog's
first response). The alerts on ``baton_checkpoint_write_failures_total`` and ``baton_checkpoint_stale_chains`` are the
signal; this indicator is always ``UP`` and carries what the sink jobs last saw, without touching the sink per probe.
"""

from __future__ import annotations

from pyfly.actuator import HealthStatus, ProbeGroup
from pyfly.container import component

from baton_server.journal.application.jobs import JournalJobs


@component
class CheckpointSinkReadiness:
    probe_groups = frozenset({ProbeGroup.READINESS})

    def __init__(self, jobs: JournalJobs) -> None:
        self._jobs = jobs

    async def health(self) -> HealthStatus:
        report = self._jobs.report()
        return HealthStatus(
            "UP",
            {
                "writable": report.writable,
                "unwritten": report.unwritten,
                "failed_writes": report.failed_writes,
                "stale_chains": report.stale_chains,
            },
        )
