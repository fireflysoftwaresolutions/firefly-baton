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

1. Keep the replicas stopped, restore the base backup, and replay the archived write-ahead log up to the moment you
   choose.
2. Apply again every revocation, sign-in change, and legal hold change recorded after the moment you restored, so
   revoked tokens, devices, and delegations, deactivations, lowered roles, sign-in changes, disabled service accounts,
   and project grants and team memberships removed or lowered do not come back, and the erasures of step 3 see each legal hold as it was last set: list them with
   `deploy/postgres/revocations.sql` from a database that still holds the later journal, then run
   `baton-server revocations reapply revocations.jsonl` on the restored one. When no database holds the journal
   after the restored moment, run `baton-server revocations reapply --all-tokens` instead, which revokes every token
   and connector sign-in, and tell each organization's admins to check their sign-in settings, legal hold, project
   grants and team members. Either way it ends every console session. Delete `revocations.jsonl` once it exits with `0`.
3. Apply again every member erasure recorded after that moment, so erased data does not come back: list them with
   `deploy/postgres/erasures.sql` from the same database, then run `baton-server erasures reapply erasures.jsonl`.
   It exits with `0` once none waits. A `held` line, whose member is under a legal hold, does not wait: the member is
   deactivated already, and the erasure runs once the hold ends. Delete `erasures.jsonl` once the command exits with
   `0`.
4. Create again the data requests asked after the restored moment that were still open: list them with
   `deploy/postgres/data-requests.sql` from the same database, then run
   `baton-server data-requests reapply data-requests.jsonl`. Each comes back with its first asked time, so the
   member's deadline stays, and every admin of its organization is told; it is never approved, so an admin approves
   an erasure again. Delete `data-requests.jsonl` once the command exits with `0`.
5. Verify the journal and the state before anyone writes:

   ```bash
   baton journal verify --project acme/eu-fee-launch
   baton verify state --families claims,work_items
   baton verify state --families handoffs,runs
   ```

   The first exits with `0` when the chain verifies against the checkpoint sink; the others when the state agrees
   with the journal, and with `3` and the first difference otherwise.
6. Open writes: start the replicas.

Write each list of steps 2 to 4 with `umask 077`, so only you can read it, or pipe `psql` straight into the command
(`baton-server revocations reapply -`, `baton-server erasures reapply -`), and keep it on the server host only. The
lists hold ids only, but they still say who was deactivated or erased. Writes stay closed while a line of steps 2 or 3
says `last admin` or `failed`: for `last admin`, agree with the organization who takes the admin role, make that
active person its admin with `baton-server admins add <org_ id> <mbr_ id> --ticket <ticket>`, then run the command
again.

Steps 2 to 4 apply what was recorded after the restored moment, `since`: the time of the newest journal entry in the
restored database. [Step 5.1 of the restore runbook](runbooks/restore.md#steps) reads it once, before any write, into
the restore record, `restore-record.txt`, in the folder on the server host where you run the commands. Every later
command reads `since` from the record, so each step works in a new shell. If you run step 5.1 again, the record keeps
the first value and the shell says `cannot overwrite existing file`: the restored database's newest entry moves to now
once the restore writes, so a second reading would be wrong. When the restore ends, add the recovery point (the last
database commit restored) and the time the restore took. The record holds no ids of people or tokens, so, unlike the
lists, keep it with the restore's evidence in the incident or change ticket.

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
