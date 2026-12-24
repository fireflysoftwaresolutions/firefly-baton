# Journal verification fails

Use this runbook when a journal chain does not verify: an entry, a link or a checkpoint does not match.

## Detection

- The alert `BatonJournalVerificationFailed` fires when `baton_journal_verification_failures_total` grows: each
  verification that does not verify counts once, labelled with the project's TypeID (`prj_…`), or empty for the
  organization's and initiatives' chains.
- `baton journal verify --project <key>` exits with code 3 and names the failure and the entry where it starts.
- `sink_unreadable` is not this failure and is not counted: see
  [The checkpoint sink is unreachable](checkpoint-sink-unreachable.md).

## Impact

- The record of who did what in that project can no longer be trusted from the failing entry on: treat it as a
  security incident until you know the cause.

## Steps

1. Open an incident with the Incident commander and the Security engineer; keep notes of every step.
2. Freeze writes: baton has no per-chain freeze, so stop the replicas, or stop the work in that project.
3. Export the chain for the record, as an admin or auditor:

   ```bash
   (umask 077; baton journal export --project <key> --output <key>.jsonl)
   baton journal verify --file <key>.jsonl
   ```

4. Compare the failing range with the checkpoints in the sink: the sink's copy is the reference.
5. Check owner logins in the PostgreSQL log (`baton_owner` can turn triggers off) around the time of the failing
   entry.
6. If the database was changed, restore it to a moment before the change: see [A restore is needed](restore.md).

## Verification

1. `baton journal verify --project <key>` prints `verified` against every checkpoint in the sink.
2. The incident's postmortem names the cause.

## See also

[Contracts: journal verification](../../../contracts/events.md#verification)
