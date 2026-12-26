# ADR 0035: Deterministic behavior, and verifying the state against the journal

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the developer (design v8, R50) and the tech lead (Morpheus), D84; designed by the Software architect
  (The Architect); Backend engineer (Tank), Senior engineer (Neo) and Database engineer (Dozer) informed
- **Applies:** R50
- **Amends:** [ADR 0004](0004-state-tables-and-hash-chained-journal.md) (entries carry the verified state),
  [ADR 0014](0014-api-versioning-concurrency-idempotency.md) (sort keys, idempotency everywhere)

## Context

The same commands in the same order must produce the same state and the same answers on any replica (R50). Most of
it holds already (database clock, RFC 8785 for hashes, idempotency keys), but not everywhere: list orders are
implicit, a few mutating operations take no key, rendered text depends on whoever wrote the template, and nothing
checks that the state tables still agree with the journal.

Forces:

- **Requirements:** the database clock only (R50.1); randomness only for ids, secrets and retry timing (R50.2); a
  total, documented sort order with the id last on every list (R50.3); canonical serialization wherever hashed or
  compared (R50.4); idempotency on every mutating command (R50.5); byte-for-byte rendering from stored data at a
  journal position (R50.6); no language model in any decision (R50.7); `baton verify state` reports the first
  difference with its journal position and exits 0 only when state and journal agree (R50.8).
- **What must not change:** the journal's canonical content and hash (events.md), the lock order, the hook budget.

## Decision

1. **Clock.** Every stored or decided time comes from the transaction's `now()`, or `clock_timestamp()` after the
   scope locks (claims.md); client times are stored as `client_*` and decide nothing. Unit tests use the
   `DatabaseClock` port with a fixed time.
2. **Sort keys are part of the contract.** Every list operation in `openapi.yaml` declares `x-baton-sort`: its keys
   in order with their direction, the id always last. Where a list offers `sort`, each choice declares its keys the
   same way. Cursors encode the full key tuple (keyset pagination), so a page boundary never repeats or skips a row.
   Lists inside an answer (the steps of a run, the citations of a finding) are ordered by their declared key in the
   schema description. The contract test asserts each order on a fixture with ties.
3. **Canonical forms.** RFC 8785 (JCS) over the restricted value domain of events.md for every hash and comparison:
   journal entries, checkpoints, registry documents, plan bodies' digests, playbook digests, idempotency body hashes
   and the state verification's comparisons. Quote hashes use `quote-normalization-v1` (ADR 0032); content hashes the
   form git stores (ADR 0022).
4. **Idempotency on every mutating operation.** Every `POST`, `PUT`, `PATCH` and `DELETE` accepts `Idempotency-Key`,
   except operations that are idempotent by their own protocol, which declare `x-baton-idempotency` with the reason:
   heartbeats (a repeat sets the same lease), outage replay (per-session `client_seq`), read-only `POST`s (checks,
   recall, verifications, searches) and the OAuth endpoints whose RFCs define their own retry behavior.
5. **Deterministic rendering.** Briefings, reports, conflict answers, templates and MCP text forms render from data
   read at one journal position, with fixed templates in `baton_server` (never stored text), ordering by the declared
   keys, times in UTC unless the request names a time zone (`tz`), numbers without locale grouping in agent text, and
   cuts at fixed code-point limits. A rendered answer carries its `Baton-Journal-Position`; rendering it again with
   `as_of` at that position gives the same bytes (R50.6). Golden tests cover every template.
6. **No language model in baton.** Grants, conflicts, routing, the choice and order of lessons in a briefing, playbook
   criteria and every rule follow stored data and fixed rules. pyfly's `agentic` module stays unadopted.
7. **Every verified change carries its state.** The journal entries of claims, work items, handoffs and progress
   runs and steps include `after`: the verified fields of the subject after the change (claims.md, events.md list
   them). These are ids, states, versions and tokens, never personal data.
8. **`baton verify state`** (`POST /v1/journal/state-verifications`, admin or auditor, one at a time per
   organization, on the read-only role in one REPEATABLE READ snapshot): for each requested family and project, up to
   a position P (default the head):
   1. Fold the journal: walk the entries of the family's subject types in position order, then chain and sequence
      order, keeping for each subject the `after` of its latest entry at or before P.
   2. Read the state as of P (current and history rows, [ADR 0036](0036-time-travel-with-history-tables-and-journal-positions.md))
      for the same family, projected onto the verified fields.
   3. Compare both maps in subject id order with JCS-equal values. The first subject missing on one side, or the
      first field that differs, is the answer: `{agree: false, family, subject, field, journal_value, state_value,
      position}` with the position of the subject's latest entry. Otherwise `{agree: true, checked: {…}, position:
      P}`.
   4. Record `journal.state_verified` with the outcome; the CLI exits 0 only on agreement.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Declared sort keys, entries with `after`, a fold compared with `as_of` state (chosen) | Exact and cheap: one fold per family; `as_of` lets the comparison run at any past position | **Chosen** |
| B. Replaying the full command history through the domain to rebuild state | Proves the domain too, but needs every command's full input, which the journal does not store (no contents) | Rejected |
| C. Hashing each state row into the journal | Detects drift quickly, but personal data would enter hashed content | Rejected (ADR 0025) |
| D. Implicit orders documented in prose | No contract change, but nothing tests them | Rejected |

## Threats

Pending the Security engineer's review.

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| `verifyState` | Denial of service by repeated full folds | Admin or auditor; one per organization at a time (409 `verification-running`); rate limited; read-only role |
| Verification answers | Information disclosure: field values of other members' records | Values are ids, states, versions and tokens; the answer is for admins and auditors only |
| Operator edits to state or history | Tampering that keeps the chain intact | The fold disagrees with the edited state at the edited subject |

## Consequences

- `openapi.yaml` declares `x-baton-sort` on every list and `x-baton-idempotency` where no key is taken; the
  contract test checks both.
- Event payloads of four families gain `after` (events.md); entries of those families written before this change do
  not exist, since v1 has not shipped.
- State verification runs nightly on a reporting replica and before each release, and its result is part of the
  release check.

> **Amended by [ADR 0050](0050-codex-setup-sdk-sessions-confirmed-approvals-and-run-versions.md)** (2026-12-22): decision 7 holds per subject: a subject's `version` moves only in a
> transaction that journals that subject's `after`, so a run's version counts the run's own changes and a step's
> change moves only the step's (D313).
>
> **Amended by [ADR 0051](0051-refused-sign-ins-emulated-issuers-the-requirement-start-lock-changes-and-the-session-start-text.md)** (2026-12-22): every transaction that changes a verified field journals its
> subject's `after`, even when the subject's version does not move: an item's lock that ends or moves while nothing
> else journals the item writes `item.lock_changed` (D329).
>
> **Amended by [ADR 0055](0055-request-digests-in-full-rfc-8785-estimates-per-item-mention-links-and-kinds-without-claims.md)** (2026-12-24): decision 3's request bodies (idempotency and person confirmation digests, MCP tool arguments) and registry documents hash in full RFC 8785 from `baton_protocol.canonical.jcs`: ECMAScript numbers, UTF-16 member order, any member names. A body without that form is compared by its bytes and is not confirmable. The journal, checkpoints and state verification keep the restricted domain.
