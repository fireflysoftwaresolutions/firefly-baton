# State verification disagrees

Use this runbook when the state baton reports differs from the state its journal folds to.

## Detection

- `baton verify state`, run by an admin or auditor, exits with code 3 and names the first difference: its family,
  subject, field, both values, the side it is missing in, and the journal position of the subject's latest entry.
  Each run records a `journal.state_verified` entry with `agree: false`.
- One run walks for at most 20 seconds and answers `503` past it: on a large organization run it per family
  (`--families claims`, `work_items`, `handoffs`, `runs`) or per project (`--project <key>`); `--position` checks a
  past position against the history tables. One verification runs per organization at a time (`409`), and the same
  verification (the same families and project) again within 60 seconds answers `429` with `Retry-After`.
- The nightly verification, at 03:40 on one replica, verifies every organization one family at a time, and a family
  past the 20-second budget one project at a time. Each check is a journal entry attributed to the system, and each
  disagreement counts in `baton_journal_verification_failures_total`, which raises the alert
  `BatonJournalVerificationFailed`. Run the command by hand after every restore and failover too.

## Impact

- A record shown to people and agents (a claim, an item, a step) disagrees with the history that should produce it.

## Steps

1. Note the first difference and its journal position from the verification's answer.
2. Find the change at that position in the journal, and the change that should have followed it.
3. Correct the state through a journaled repair, never by an `UPDATE` by hand; if the difference is wide, restore
   to a moment before it: see [A restore is needed](restore.md).

## Verification

1. `baton verify state` exits with code 0 (agreement) for every family it disagreed on.

## See also

[ADR 0035: determinism and state verification](../../adr/0035-determinism-and-state-verification.md)
