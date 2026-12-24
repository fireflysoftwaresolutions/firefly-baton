# Back up and restore

This guide keeps a baton deployment's data safe: what to back up, how to restore it, and how to prove before each
release that a restore meets its targets. The targets are a recovery point of 5 minutes (at most 5 minutes of
changes lost) and a recovery time of 1 hour (writes open again within an hour).

## What to back up

| What | How | Keep |
| --- | --- | --- |
| The database | A base backup every day, and the write-ahead log archived continuously (`archive_timeout = 60s`), with pgBackRest or WAL-G; the role `baton_backup` streams it | 30 days at most, so erased personal data leaves the backups within the erasure window |
| The checkpoint sink | The folder of journal checkpoints, on storage outside the database host | As long as the journal; the sink is what proves the journal was not rewritten |
| The configuration | The replicas' environment and the realm's settings, in your secret manager | As your secret manager keeps versions |

`deploy/postgres/postgresql.baton.conf` holds the database settings for archiving. The server keeps no state of its
own, so a replica needs no backup.

## Restore

The [restore runbook](runbooks/restore.md) has every step. In short:

1. Restore the base backup and replay the archived write-ahead log up to the moment you choose.
2. Apply again every member erasure recorded after the moment you restored, so erased data does not come back: list
   them with `deploy/postgres/erasures.sql` from a database that still holds the later journal, then run
   `baton-server erasures reapply erasures.jsonl` on the restored one. It exits with `0` once none waits. Writes
   stay closed while a line says `last admin` or `failed`: for `last admin`, make another active person that
   organization's admin with `baton-server admins add <org_ id> <mbr_ id> --reason "…"`, then run `erasures reapply`
   again. Only a `held` line may wait: its member, under a legal hold, is deactivated already, and the erasure runs
   when you run the command again after the hold ends. Delete `erasures.jsonl` from the server host once the command
   exits with `0`.
3. Apply again every revocation recorded after that moment, so revoked tokens, devices, and delegations,
   deactivations, and lowered roles do not come back: list them with `deploy/postgres/revocations.sql` from the same
   database, then run `baton-server revocations reapply revocations.jsonl`. When no database holds the journal after
   the restored moment, run `baton-server revocations reapply --all-tokens` instead, which revokes every token and
   connector sign-in. Either way it ends every console session. Delete `revocations.jsonl` once it exits with `0`.
4. Verify the journal and the state before anyone writes:

   ```bash
   baton journal verify --project acme/eu-fee-launch
   baton verify state --families claims,work_items
   baton verify state --families handoffs,runs
   ```

   The first exits with `0` when the chain verifies against the checkpoint sink; the others when the state agrees
   with the journal, and with `3` and the first difference otherwise.
5. Open writes: start the replicas.

## Prove it before each release: the restore drill

The restore drill measures both targets on Docker, in a compose project of its own, `baton-restore-drill`, which it
removes at the end. It never touches the development stack's data.

```bash
uv run python tools/restore_drill.py --scale 0.1 --evidence restore-drill.json
```

It loads a large organization's data set at the scale you give into a PostgreSQL with WAL archiving
(`deploy/compose/compose.archive.yaml`), takes a base backup, kills PostgreSQL while it commits, restores into a
fresh PostgreSQL 17, verifies the journal, and verifies the state against it, one family at a time. It prints the
recovery point, the recovery time, and the recovery time extrapolated to a year of data, writes them to the evidence
file, and exits with code `1` when one misses its target or the state disagrees with the journal.

The drill verifies the state as each organization's auditor, or its admin when it has no auditor, and stops when an
organization has neither. At scale `0.1` it needs about 3 GB of free Docker disk. It runs on every push to the main
branch, and a release is tagged only on a commit where it passed.

## Checkpoints

At five past every hour one replica writes a checkpoint for each chain that changed, and every replica retries the
checkpoints the sink did not take every 30 seconds. Without a sink, `baton journal verify` answers
`NOT verified: sink_unreadable` and exits with code `3`.

## Export a chain

Anyone who can see a project exports its chain as JSON lines with its checkpoints, and anyone can verify the file
without the server:

```bash
baton journal export --project acme/eu-fee-launch --output eu-fee-launch.jsonl
baton journal verify --file eu-fee-launch.jsonl
```

The check prints `verified offline: 140 entries, last hash …; 2 checkpoints checked`, and exits with code `3` when
the file does not verify.

## See also

[Restore runbook](runbooks/restore.md) · [The journal](../concepts/journal.md) ·
[Resilience](../concepts/resilience.md) · [The PostgreSQL guide](../../deploy/postgres/README.md)
