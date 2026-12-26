# The checkpoint sink is unreachable

Use this runbook when the server cannot write the hourly journal checkpoints to the sink outside the database.

## Detection

- The alert `BatonCheckpointWriteFailures` fires when `baton_checkpoint_write_failures_total` grew in the last 2
  hours, and stays firing until 2 hours after the last failed write.
- The alert `BatonCheckpointsStale` fires when `baton_checkpoint_stale_chains` stays over 0 for 10 minutes: an entry
  has waited more than 2 hours for a checkpoint the sink took. It also fires when the hourly checkpoint job does not
  run.
- `baton_checkpoint_sink_healthy` is 0 on a replica whose sink is not writable or that holds checkpoints still to
  write. The sink never fails readiness (every replica shares it); the `CheckpointSinkReadiness` component of
  `/actuator/health/readiness` carries `writable`, `unwritten`, `failed_writes` and `stale_chains` where the
  deployment shows components.
- `baton journal verify --project <key>` answers `NOT verified: sink_unreadable`.

## Impact

- Journal verification fails until the sink is back: it never falls back to the database's own copy.
- Nothing is lost: checkpoints the server could not write are kept and written again.

## Steps

1. Check the sink's settings: `PYFLY_BATON_CHECKPOINT_SINK_KIND` is `directory` and
   `PYFLY_BATON_CHECKPOINT_SINK_DIRECTORY` names a mounted path.
2. Check that the path is mounted on every replica, writable by the server's user, and not full. The server writes
   each checkpoint as a new read-only file and never overwrites one.
3. Once the path works, each replica writes the checkpoints it holds within 30 seconds, and the next hourly run
   (at five past the hour) writes a checkpoint for every chain that changed since. A replica that restarted while
   its checkpoints waited lost them: the hourly run covers those chains again.

## Verification

1. `baton_checkpoint_sink_healthy` is 1 on every replica, and after the next hourly run
   `baton_checkpoint_stale_chains` is 0 within 5 minutes.
2. `baton journal verify --project <key>` prints `verified`.

## See also

[Journal verification fails](journal-verification-failed.md) · [Back up and restore: checkpoints](../back-up-and-restore.md#checkpoints)
