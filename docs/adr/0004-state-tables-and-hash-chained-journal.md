# ADR 0004: State tables plus a hash-chained journal in the same transaction, checkpoints, outbox

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus)
- **Settles:** OQ-7 (with the product owner's move of signing to the next release)

## Context

Every state change must land in an append-only, tamper-evident journal in the same transaction as the change (R9.1),
hash-chained per project (R9.3), queryable by many dimensions (R9.6), with retention from the oldest end (R9.9) and
erasure that keeps the chain verifying (R9.10). Hooks and the board need the current state fast (NFR-1). A hash
chain in the same database detects a changed entry but not a full recomputation of the chain or a cut tail by
someone with database access (OQ-7).

pyfly offers `pyfly.audit` (an append-only SQL journal with mutation guards, scoped heads, Ed25519 checkpoint ports).
Its `AuditEvent` forbids arbitrary payloads and free text references, it has no retention-delete API, and its
canonical form (`pyfly-json-v1`) is explicitly not RFC 8785.

## Decision

1. **State tables are the source of truth for current state; the journal is the source of truth for history.**
   Each command updates its state rows and appends one journal entry per domain event, in one transaction. Not
   event sourcing: state is never rebuilt from the journal.
2. **Chains.** One chain per project, one per initiative and one per organization (members, devices, tokens,
   organization policy, imports: R9.11). An entry belongs to exactly one chain; a command that touches two chains
   (rare: a handoff across projects) appends to each, locking their heads in sorted chain id order.
3. **Append procedure** (the journal adapter, inside the caller's transaction): lock the chain head row
   (`SELECT … FOR UPDATE`), take `seq = head.seq + 1`, build the canonical content, compute
   `hash = SHA-256("baton-journal-v1\n" || canonical || "\n" || prev_hash_hex)`, insert the entry, update the head.
   The server computes hashes in Python; the database stores and guards them. Canonical form: RFC 8785 (JCS) over
   a restricted value domain (ASCII keys, integers only, no floats), which equals
   `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")` in Python and can be
   recomputed offline in any language. Exact fields in [events.md](../../contracts/events.md#hash-chain).
4. **Append-only enforcement.** The service role has `SELECT, INSERT` on journal tables only; a trigger rejects
   `UPDATE`, `DELETE` and `TRUNCATE` for every role except the retention function's owner; retention and erasure run
   through `SECURITY DEFINER` functions owned by the migrator role ([data-model.md](../architecture/data-model.md#journal)).
5. **Personal data outside the hashed content** ([ADR 0016](0016-personal-data-erasure-and-retention.md)).
6. **Checkpoints.** Every hour, and every 10,000 entries of a chain, the checkpointer writes a checkpoint (chain,
   first retained sequence, last sequence, last hash, issue time, digest of the previous checkpoint) to the
   `journal_checkpoints` table **and** to an external checkpoint sink (a directory on another volume or an
   S3-compatible bucket with object lock, configured per deployment). Retention writes one before it removes
   entries. Verification compares the recomputed head with the latest external checkpoint, so a truncated tail or a
   recomputed chain is detected as long as the sink is out of the database operator's reach.
7. **Signing next release.** The checkpoint bytes are fixed now (`"baton-checkpoint-v1\n" || JCS(body)`); the next
   release signs them with Ed25519 through pyfly's `CheckpointSigner` and `CheckpointVerifier` ports
   (`Ed25519CheckpointSigner`) with a key from the secret manager, never from the database. Columns `algorithm`,
   `key_ref` and `signature` exist and stay null in v1.
8. **Outbox.** Live fan-out uses the ordered `live_events` table ([ADR 0007](0007-live-fan-out-listen-notify-sse.md)).
   Integrations that need at-least-once delivery with retries (webhooks, OTLP export, next release) use pyfly's
   transactional outbox (`DatabaseEventBus` on PostgreSQL), publishing one CloudEvent per journal entry
   ([ADR 0013](0013-cloudevents-envelope.md)); its consumers deduplicate on the entry id.

## Options considered

| Option | Integrity | Query and state speed | Retention and erasure | Fit | Verdict |
| --- | --- | --- | --- | --- | --- |
| A. State tables plus own hash-chained journal (chosen) | Chain plus external checkpoints | State reads are direct | Designed in | pyfly signer ports reused | **Chosen** |
| B. `pyfly.audit` as the journal | Same chain idea, mutation guards | Same | No retention API; no payloads; no text references | Would need forking its model | Rejected: does not fit R9.7 to R9.10; its signing ports are reused |
| C. Full event sourcing | Natural | Every read through projections; hooks need fresh state | Erasure inside events is hard | Two models to keep in step | Rejected |
| D. Generic row-change triggers as the journal | Captures every write | Fast | Hard: row images hold personal data | Loses intent, reasons and attribution | Rejected |
| E. Chain per organization instead of per project | One chain | A hot head lock for all projects | Same | R9.3 asks per project | Rejected |

## Consequences

- The journal head of a chain serializes that chain's writers. At v1 scale (30 million entries a year, peaks of
  about 20 per second in one project) the lock is held for under a millisecond per entry.
- Verification of one chain reads it in sequence order through `(chain_id, seq)`; exports stream JSON lines with
  the checkpoints so an auditor can verify offline (UC-14).
- An operator with database owner rights can still rewrite everything except the external checkpoint sink; that is
  why the sink must have separate custody, and why signing comes before the first outside organization.

> **Amended by [ADR 0035](0035-determinism-and-state-verification.md)** (2026-12-21): entries of claims, work items, handoffs and runs carry `after`, the verified fields, and `baton verify state` compares the state with the journal's fold.
>
> **Amended by [ADR 0036](0036-time-travel-with-history-tables-and-journal-positions.md)** (2026-12-21): every writing transaction gets a journal position under the live lock; entries record their `txn_id` outside the hashed content; history tables keep every past version.
>
> **Amended by [ADR 0037](0037-resilience-and-recovery.md)** (2026-12-21): the outbox for integration events is in v1.
