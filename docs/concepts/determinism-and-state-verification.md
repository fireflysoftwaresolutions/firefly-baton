# Determinism and state verification

This page explains why baton gives the same answer to the same question every time, and how it proves that the
state it shows agrees with its journal.

## The same question, the same answer

baton makes every decision from stored data and fixed rules, so two replicas, or the same replica a week later,
answer alike:

- **One clock.** Every time baton stores or decides on comes from the database's clock inside the transaction.
  Times a client reports are kept for information and decide nothing.
- **One order.** Every list declares its sort keys, with the id last, and pages use cursors over the whole key,
  so a page never repeats or skips a row.
- **One form.** Hashes and comparisons use RFC 8785 canonical JSON: journal entries, checkpoints, registry
  documents, plan digests, and idempotency keys.
- **Fixed texts.** Briefings, reports, conflict answers, and tool answers render from data read at one journal
  position with fixed templates. Rendering the same answer again at that position gives the same bytes.
- **No language model inside baton.** Grants, conflicts, the lessons a briefing picks, playbook criteria, and every
  other rule follow stored data; agents bring the intelligence, baton keeps the record.
- **Safe retries.** Every change accepts an `Idempotency-Key`: a retry within 24 hours gets the first answer, so a
  network error never makes a change twice.

## State verification

Every journal entry of a claim, a work item, a handoff, or a run carries the subject's verified fields after the
change: ids, states, versions, and tokens, never personal data. Folding the journal therefore gives the state each
subject should have, and baton compares that with the state tables.

```bash
baton verify state --families claims,work_items
```

An admin or an auditor runs it. It exits with code 0 only when the two agree; otherwise it exits with code 3 and
names the first difference: its family, subject, field, both values, and the journal position. Each run is itself a
journal entry.

- One run walks for at most 20 seconds and answers `503` past it; run it per family (`claims`, `work_items`,
  `handoffs`, `runs`) or per project with `--project`.
- One verification runs per organization at a time (`409`), and the same verification again within a minute answers
  `429` with the time to wait.
- **Every night at 03:40,** one replica verifies every organization, one family at a time, and a family past the
  budget one project at a time. A disagreement counts in the metric `baton_journal_verification_failures_total`,
  which alerts.

If it disagrees, follow the runbook [State verification disagrees](../operations/runbooks/state-verification-disagrees.md).

## See also

[The journal](journal.md) · [Time travel](time-travel.md) · [REST API](../reference/rest-api.md) ·
[ADR 0035: determinism and state verification](../adr/0035-determinism-and-state-verification.md)
