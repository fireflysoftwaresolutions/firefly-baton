# The hash-chained journal

This page explains baton's journal: the record of every change, why it is chained with hashes, and how anyone can
check that nobody rewrote it.

## Every change is an entry

Each change in baton (a claim granted, an item given to someone, a handoff accepted, a result recorded) updates the
state and appends one journal entry, in the same database transaction. Either both happen or neither does, so the
journal never misses a change and never records one that did not happen.

An entry says what changed, the state after it, who made it (the person, their agent, the device, and the session),
when on the database's clock, and why when the change needs a reason. It never holds the contents of a document or a
prompt.

The journal is not where baton reads its current state from: the state tables are. The journal is the history, and
the [state verification](determinism-and-state-verification.md) proves the two agree.

## Chains

The journal has one chain per project, one per initiative, and one for the organization itself (its members,
devices, tokens, and imports). Each entry's hash covers its content and the hash of the entry before it:

```text
hash = SHA-256("baton-journal-v1\n" || canonical content || "\n" || previous hash)
```

The canonical content is RFC 8785 JSON, which any language can compute again. Change one entry, and every hash
after it no longer matches.

## Append only

The server's database role may read and add journal entries, never change or delete them; a trigger refuses
`UPDATE`, `DELETE`, and `TRUNCATE` for every role except the one that runs retention and erasure. Personal data,
such as a reason's text or a person's name, sits outside the hashed content, so an erasure removes it without
breaking the chain.

## Checkpoints outside the database

At five past every hour, baton writes a checkpoint of each chain that changed (its last position and hash) to the
database and to a checkpoint sink outside it, such as a folder on another volume. Verification compares the chain
with the latest checkpoint in the sink, so even someone who controls the database cannot shorten or recompute a
chain without the sink showing it. Without a sink, verification answers `NOT verified: sink_unreadable`.

## Verify it

Anyone who can see a project verifies its chain on the server, or exports it as JSON lines with its checkpoints
and verifies the file without the server:

```bash
baton journal verify --project acme/eu-fee-launch
baton journal export --project acme/eu-fee-launch --output eu-fee-launch.jsonl
baton journal verify --file eu-fee-launch.jsonl
```

The file check prints `verified offline: 140 entries, last hash …; 2 checkpoints checked`. Both exit with code 3
when the chain does not verify; on the server, a missing checkpoint sink counts as not verified. See
[Back up and restore](../operations/back-up-and-restore.md).

## See also

[Traceability](traceability.md) · [Time travel](time-travel.md) · [Events and hooks](../reference/events-and-hooks.md) ·
[ADR 0004: state tables and a hash-chained journal](../adr/0004-state-tables-and-hash-chained-journal.md)
