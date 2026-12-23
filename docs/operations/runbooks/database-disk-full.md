# Disk full on the database host

Use this runbook when the disk of the database host or its WAL volume runs out of space.

## Detection

- Your host's storage alert, or PostgreSQL log lines with `No space left on device`.
- WAL that cannot be archived piles up in `pg_wal`. Check the archiver:

  ```sql
  SELECT archived_count, last_archived_time, failed_count, last_failed_time FROM pg_stat_archiver;
  ```

  A `last_failed_time` later than `last_archived_time` means archiving fails.

## Impact

- Writes fail; when the WAL volume is full, PostgreSQL stops.
- The recovery point grows while archiving fails, because WAL that is not archived is lost with the
  host.

## Steps

1. Fix archiving first: the archive destination, its credentials, its space. PostgreSQL then removes the archived
   segments from `pg_wal` by itself.
2. Free space by expiring old backups and archived WAL past their retention (30 days at most) with your backup
   tool.
3. Never delete files in `pg_wal` by hand, and never remove journal rows or partitions by hand: the server's
   maintenance drops journal partitions only when retention empties them.
4. Grow the volume if the database simply outgrew it.

## Verification

1. `pg_stat_archiver` shows `last_archived_time` after `last_failed_time`, and it moves forward.
2. The disk has the free space your alert expects, and a change goes through.

## See also

[A restore is needed](restore.md) · [The PostgreSQL guide](../../../deploy/postgres/README.md)
