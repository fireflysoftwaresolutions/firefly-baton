# A restore is needed

Use this runbook when the database host or its data is lost, or the data must go back to a moment before damage.

## Detection

- The incident: a lost host, a corrupted database, or a change that must be undone (journal verification failed).

## Impact

- baton is down for changes until the restore ends; the targets are a recovery point of 5 minutes and a recovery
  time of 1 hour.
- Changes after the recovery point are lost on the server; clients' buffers replay what they still hold.

## Steps

1. Keep the replicas stopped, so nothing writes to a half-restored database.
2. On a new PostgreSQL 17 host, restore the latest base backup and replay the archived WAL with your backup tool
   (pgBackRest `restore`, or WAL-G `backup-fetch` with `restore_command`), to the end of the archive or to the
   moment before the damage (`recovery_target_time`).
3. Start PostgreSQL and wait until it leaves recovery: `SELECT pg_is_in_recovery()` answers `f`.
4. Run the deployment check: `psql "host=db.example.internal dbname=baton user=postgres sslmode=verify-full" -At -f deploy/postgres/verify.sql` returns no row.
5. Re-apply every member erasure recorded since the backup (`member.erased` entries). Not built yet: a command that
   does it; until then the Security engineer re-runs each erasure.
6. Start one replica and verify each project's journal with `baton journal verify --project <key>`.
7. Verify the state against the journal as an admin or auditor: `baton verify state` exits with code 0 when every
   state table agrees with its journal's fold, and 3 with the first difference and its position. One call walks for
   at most 20 seconds and answers `503` past it; on a large organization verify one family at a time
   (`baton verify state --families claims`, then `work_items`, `handoffs` and `runs`), or one project with
   `--project <key>`. On a difference, follow [State verification disagrees](state-verification-disagrees.md) before
   you open writes.
8. Start the other replicas, then open writes: point the load balancer at them.

## Verification

1. Every project's journal verifies, `baton verify state` exits with code 0 for every family, and readiness answers
   `200` on every replica.
2. You recorded the recovery point (the last commit restored) and the time the restore took.
3. Practice it before each release with the restore drill, `uv run python tools/restore_drill.py`, which measures
   both against the targets and runs the state verification on the restored database.

## See also

[Back up and restore](../back-up-and-restore.md) · [Disk full on the database host](database-disk-full.md)
