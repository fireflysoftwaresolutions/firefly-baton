# Runbooks

This folder holds one runbook for each failure of the
[failure catalog](../../architecture/overview.md#failure-catalog). Each one says how you notice the failure, what it
affects, what to do, and how you know it is over.

A runbook's title is its catalog entry, word for word, and it has the sections Detection, Impact, Steps, and
Verification. `uv run python tools/check_runbooks.py` fails when a catalog entry has no runbook, a section is
missing or empty, or this index leaves a runbook out.

Some detections name a signal baton does not have yet, such as a metric or a readiness check: the runbook says so
and gives the check to run by hand until it exists.

| Failure | Runbook |
| --- | --- |
| PostgreSQL down or failing over | [postgresql-down.md](postgresql-down.md) |
| A replica crashes | [replica-crash.md](replica-crash.md) |
| A migration is stuck or failed | [migration-stuck.md](migration-stuck.md) |
| The live stream's LISTEN connection is lost | [listen-connection-lost.md](listen-connection-lost.md) |
| The lesson cache's LISTEN connection is lost | [lesson-cache-listen-lost.md](lesson-cache-listen-lost.md) |
| The live lock saturates | [live-lock-saturated.md](live-lock-saturated.md) |
| The sweeper stopped | [sweeper-stopped.md](sweeper-stopped.md) |
| Claim checks are slow | [claim-checks-slow.md](claim-checks-slow.md) |
| A scheduled job stopped | [scheduled-job-stopped.md](scheduled-job-stopped.md) |
| The identity provider is down | [identity-provider-down.md](identity-provider-down.md) |
| Sign-in starts fill the login attempts | [sign-in-attempts-fill-up.md](sign-in-attempts-fill-up.md) |
| The checkpoint sink is unreachable | [checkpoint-sink-unreachable.md](checkpoint-sink-unreachable.md) |
| Journal verification fails | [journal-verification-failed.md](journal-verification-failed.md) |
| State verification disagrees | [state-verification-disagrees.md](state-verification-disagrees.md) |
| Disk full on the database host | [database-disk-full.md](database-disk-full.md) |
| A token is leaked or stolen | [token-leaked.md](token-leaked.md) |
| A device is lost | [device-lost.md](device-lost.md) |
| The database clock jumps | [database-clock-jump.md](database-clock-jump.md) |
| The outbox backlog grows | [outbox-backlog.md](outbox-backlog.md) |
| A restore is needed | [restore.md](restore.md) |
| baton is unreachable from clients | [baton-unreachable.md](baton-unreachable.md) |
| A client's outage buffer is full | [outage-buffer-full.md](outage-buffer-full.md) |
| A client's local state is corrupt | [client-state-corrupt.md](client-state-corrupt.md) |

## See also

[Operations guide](../../operations.md) · [ADR 0037: resilience and recovery](../../adr/0037-resilience-and-recovery.md)
