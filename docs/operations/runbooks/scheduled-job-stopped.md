# A scheduled job stopped

Use this runbook when one of the server's scheduled jobs has not succeeded for longer than its schedule allows.

The server runs its jobs on schedules, and `baton-server job ls` lists each one by name with its schedule and its
lock. A job with a lock in the `LOCK` column runs once per tick across the replicas: before each run, a replica's
scheduler takes the job's PostgreSQL advisory lock, and a replica that finds the lock taken skips that tick. The lock
is given back when the run ends, at the latest at the lock's ttl (the time after the comma in `LOCK`), and at once
when the database connection of its holder drops. A job with `-` in `LOCK` runs on every replica, each for its own
part.

## Detection

- The alert `BatonScheduledJobStale` fires when no replica has recorded a success of a job for more than twice the
  longest gap its schedule leaves between two runs, and at least 10 minutes: two runs in a row failed or never
  started. Its `scheduled_job` label is the job's name as `job ls` lists it. An hourly job fires after 2 hours, a
  daily job after 2 days, and a job that runs every second or every minute after 10 minutes.
- Each replica records every run of a job its workers run, by the job's name in the `scheduled_job` label, and one
  scrape of any of its workers answers for all of them:

  | Metric | What it holds |
  | --- | --- |
  | `baton_job_last_success_timestamp_seconds` | When the last run on any worker of this replica ended without an error; absent until one does |
  | `baton_job_last_failure_timestamp_seconds` | When the last run on any worker of this replica raised, logged an error, or ran past its lock's ttl; absent until one does |
  | `baton_job_interval_seconds` | The longest gap the job's schedule leaves between two runs |
  | `baton_job_scheduled_since_timestamp_seconds` | When the first worker of this replica took up the job |

  The alert reads the newest success of any replica. A job with no success since the replicas started counts from
  the oldest replica's start, because each replica keeps these values only while it runs: a restart sets them back. A run of
  `baton-server job run` is recorded only in the command's own process, which Prometheus does not scrape, so it
  never ends the alert.
- Read one replica's values by hand on its management port:

  ```bash
  curl -s http://127.0.0.1:9090/actuator/prometheus | grep '^baton_job_' | grep 'scheduled_job="SignInHourly.run"'
  ```

- The alert `BatonScheduledJobStaleOnReplica` fires for a job with `-` in `LOCK` that has not succeeded on one
  replica for more than twice the longest gap of its schedule, and at least 10 minutes, while another replica still
  succeeds at it. Its `instance` label names that replica. `BatonScheduledJobStale` stays quiet then, because it reads the newest success of any replica; when
  the job stops on every replica, `BatonScheduledJobStale` fires and this alert goes quiet. It never fires for a job
  with a lock: such a job runs on whichever replica takes its lock, so an old success on one replica says nothing
  about it. A replica's success is the newest of its workers', so neither alert fires while one worker of a replica
  stops running a job its other workers still run; that worker's part falls behind (its live readers, for the live
  poll) until the replica restarts.

## Impact

What falls behind depends on the job:

| Jobs | What falls behind while they do not succeed |
| --- | --- |
| `ClaimSweeper.sweep`, `ClaimSweeper.warn`, `SessionSweeper.sweep`, `HandoffTimers.sweep`, `TakeRequestTimer.pass_on` | Ended claims, due sessions and due handoffs change late, the ten-minute claim warnings and handoff reminders are late, and take requests wait to pass to their next decider. Each grant still expires ended claims before it decides ([The sweeper stopped](sweeper-stopped.md)) |
| `PushedCommitRecorder.record` | The commits pushes named that no hook recorded wait in `pushed_commits` and are not recorded as commit results, so journal coverage counts them late. None is lost: the next run records each once |
| `SignInHourly.run`, `ConnectorTokenExpiryNotices.run`, `SecretEndingNotices.run`, `DomainChecks.run` | Notices to members and admins are late: the suspension window, ending connector tokens, ending client secrets, and missing domain records. A member whose suspension window ended is suspended late, identity links past their 7 days are not expired, and domains are not looked up again |
| `SecretReseal.run` | After a rotation of the secret store's key, stored client secrets stay sealed under the old key, so the old key cannot leave the ring yet ([Rotate keys and tokens](../rotate-keys-and-tokens.md#the-secret-stores-key-ring)) |
| `RegisteredClientCleanup.run` | Registered connector clients are not cleaned up and come closer to the realm's client cap |
| `JournalJobs.checkpoints`, `JournalJobs.sink_health`, `JournalJobs.stale_chains` | Checkpoints are not written to the sink or retried, and `baton_checkpoint_stale_chains` keeps an old count, so `BatonCheckpointsStale` may stay quiet ([The checkpoint sink is unreachable](checkpoint-sink-unreachable.md)) |
| `StateVerificationJob.verify_state` | The nightly `journal.state_verified` entries are missing, so a difference between the journal and the state is found late |
| `JournalJobs.retention`, `MaintenanceJobs.remove_expired_history`, `MaintenanceJobs.remove_expired_rows`, `SessionRetention.remove_past_retention`, `IdentityLinkRetention.remove_past_retention`, `ClaimSweeper.clean`, `DataRequestJobs.retain` | Records, ended sessions, and ended identity links stay past the retention their organization set, with the personal data they hold (an admin's test sign-in claims, a link's reason), and the tables grow |
| `MaintenanceJobs.remove_expired_live_events`, `MaintenanceJobs.remove_expired_idempotency_keys` | Live events past their 2 hours and idempotency keys past their 24 hours pile up, and the next run has more to remove |
| `MaintenanceJobs.maintain_journal_partitions` | Nothing yet for weeks: it creates the journal's monthly partitions 3 months ahead. The past months that retention emptied are not dropped |
| `DataRequestJobs.run` | Data requests wait: exports, approved erasures, and the end of download windows |
| `SignInAttemptsGauge.count`, `SignInRefusalsCounted.run` | `baton_sign_in_attempts_held` keeps an old value or reads `NaN`, so `BatonSignInAttemptsNearCap` may stay quiet; the hourly `sign_in.refusals_counted` entries are missing |
| `LiveFanOut.poll`, `PresenceDigests.publish` | On the replica where they stopped: its live streams get no presence digests, and while its LISTEN connection is down, its live readers get no events |
| A job with `-` in `LOCK` that stopped on one replica (`BatonScheduledJobStaleOnReplica`) | What that replica does for itself: its live readers' digests and polls, its own gauges, and the checkpoints it could not write. The other replicas still run the job and take its share of sweeps and data requests |

## Steps

1. **Count the jobs that alert.** When every job alerts at once, the cause is shared by all of them:
   - the replicas' logs show `scheduled task '<name>' skipped: acquiring lock ... failed`: the database refuses the
     locks; follow [PostgreSQL down or failing over](postgresql-down.md);
   - the replicas run with `PYFLY_SCHEDULING_ENABLED=false`, the setting `baton-server job run` uses for its own
     process: no replica starts a job. Remove it from your deployment's configuration in git, then roll the replicas.

   When one job alerts, go on with that job.
2. **Read the job's log lines.** Search the replicas' logs for the job's name, such as `SignInHourly.run`:

   | Log line | What it means |
   | --- | --- |
   | `scheduled task '<name>' failed`, with a stack trace | The run raised: the stack trace names the cause |
   | An organization's error, with its ID, during the run | The job failed in that organization and went on with the next; the run counts as failed |
   | `scheduled task '<name>' ran past the ttl of lock`, or `scheduler_advisory_lock_expired` | The run took longer than its lock's ttl and was cancelled, or another replica may have run it beside it |
   | `scheduled task '<name>' skipped: acquiring lock ... failed` | The database refused the lock, so no run started |
   | `Scheduling loop task failed` | A replica's loop for a job ended: that replica runs the job no more until it restarts |
   | No line at all for the job | No run starts: the job's lock is held elsewhere, or the scheduler does not start it. A tick skipped because the lock is taken is logged at debug level only |

3. **Tell a stopped job from a lock held elsewhere.** For a job with a lock in `job ls`, find the session that holds
   it. In production that session is always in PostgreSQL: the prod profile refuses to start a replica, or
   `baton-server job run`, with a lock that lives in its own process (it stops with
   `the scheduler's cluster lock is in-process`). The dev and test profiles start with such a lock and log a warning
   instead; there every replica runs every locked job, and no lock is held elsewhere.

   The lock's key is a 64-bit BLAKE2b hash of its name, the part of `LOCK` before the comma. Compute it on any host
   with Python:

   ```bash
   python3 -I -c 'import hashlib, sys; print(int.from_bytes(hashlib.blake2b(sys.argv[1].encode(), digest_size=8).digest(), "big", signed=True))' baton.sign-in-hourly
   ```

   It prints `-3686125470533110734` for `baton.sign-in-hourly`. Then find the session that holds it:

   ```sql
   SELECT a.pid, a.client_addr, a.state, now() - a.state_change AS held_for
     FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid
    WHERE l.locktype = 'advisory' AND l.granted AND a.datname = 'baton'
      AND ((l.classid::bigint << 32) | l.objid::bigint) = -3686125470533110734;
   ```

   | What the query returns | What it means | What to do |
   | --- | --- | --- |
   | No row, at the job's next tick too | The lock is free: the job stopped | Go on with step 4 |
   | A row from a replica's address, held for less than the lock's ttl | A run is in progress on that replica | Wait for it to end. Never end its session: the lock would let a second run start beside it |
   | A row from a host where someone runs `baton-server job run`, held for less than the ttl | An operator's run holds the lock, so every replica skips the job | Let that run end; its success ends no alert, so let the next scheduled run succeed |
   | A row held for longer than the lock's ttl | The holder does not end its lock at the ttl: its process is frozen, or cut off from the network while its connection stays open | Restart that replica, or end the session: `SELECT pg_terminate_backend(<pid>)` |
   | A row from an address that is neither a replica nor an operator's host | Something else connects with the server's database role | Escalate at once (step 7) |

4. **Run the job once.** Read the `note:` line of the job in `job ls` first: it says what a run from here repeats,
   such as `SignInHourly.run` sending the hour's notices again. Then, on a host with the server's settings in the
   environment, as for `serve`, run it:

   ```bash
   baton-server job run SignInHourly.run
   ```

   It takes the job's lock as a replica does, runs the job once with the scheduler off, and exits with a code from
   [Run a scheduled job now](../../operations.md#run-a-scheduled-job-now): `0` the job finished; `1` it raised, logged
   an error, or ran past its lock's ttl; `3` its lock is held by a run elsewhere, so go back to step 3. A run of
   `SignInHourly.run` that finishes prints `SignInHourly.run finished in 0.42 s; it answered 3`.
5. **Fix what its error names.** The error line of step 2 or step 4 names it: the database
   ([PostgreSQL down or failing over](postgresql-down.md)), the checkpoint sink
   ([The checkpoint sink is unreachable](checkpoint-sink-unreachable.md)), or the identity provider's admin client
   (`BatonBreakerOpen` for `keycloak-admin`; [The identity provider is down](identity-provider-down.md)). Then run
   the job once more and check that it exits `0`.
6. **Restart the scheduler when the job runs from here but no replica runs it.** When `job run` exits `0` and the lock
   is free, yet no replica logs a run of the job, or a replica logged `Scheduling loop task failed`, roll the replicas
   one at a time: each replica's scheduler starts with its process, and the others keep taking requests meanwhile.
   A job with `-` in `LOCK` that stopped on one replica only, the replica that `BatonScheduledJobStaleOnReplica`
   names in its `instance` label, needs a restart of that replica alone.
7. **Escalate** when one of these holds:
   - the job keeps failing after you fixed what its error names, or the error is in baton's own code, such as a
     `TypeError` or a `KeyError`: give baton's maintainers the job's name, the error line with its stack trace, and
     the server's version;
   - every run goes past its lock's ttl: the ttl is set in the code, so the maintainers raise it;
   - `SignInHourly.run`, `DataRequestJobs.run`, or a retention job still fails a day after its alert: suspensions,
     erasures and retention are obligations of the organizations, so open an incident with the Incident commander;
   - the lock is held from an address that is neither a replica nor an operator's host: open an incident with the
     Security engineer, and treat the password of the server's database role as leaked.

## Verification

1. `baton_job_last_success_timestamp_seconds{scheduled_job="<name>"}` on one of the replicas is newer than the
   alert's start; for `BatonScheduledJobStaleOnReplica`, on the replica its `instance` label names. A restart sets
   the age back, so the alert can end with no success: check this metric, not only the alert.
2. The alert ends at the job's next scheduled success on a replica, within one interval of its schedule in `job ls`.
3. The replicas' logs show no new failure of the job for one interval.
4. What the job keeps up catches up, as the jobs' table in Impact says: for example `baton_checkpoint_stale_chains`
   falls back to 0 after `JournalJobs.checkpoints`.

## See also

[Run a scheduled job now](../../operations.md#run-a-scheduled-job-now) · [Monitor a deployment](../monitor.md) ·
[The sweeper stopped](sweeper-stopped.md) · [PostgreSQL down or failing over](postgresql-down.md)
