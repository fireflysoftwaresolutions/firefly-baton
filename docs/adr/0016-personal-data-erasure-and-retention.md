# ADR 0016: Salted text commitments, pseudonymization, retention by partition and per organization

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus); Security engineer (The Keymaker) reviews
- **Applies:** D7 extended by D21, D13, PO-2

## Context

Personal data is limited to display name, email, OIDC subject, device names and free text people write (NFR-11).
It must stay outside the hashed content of journal entries (R9.8); erasure replaces personal data with a pseudonym
and deletes the person's free text while the chain still verifies (R9.10). A plain SHA-256 of a short text (`ok`,
`refactor`) can be reversed by guessing, which would defeat erasure. Retention is per organization, 3 months to 10
years, with a legal hold, removing the oldest entries only and leaving a checkpoint (R9.9). Per-member time and that
member's agent time are visible only to the member; totals shown to others need at least 3 members (D21).

## Decision

1. **Ids, not names, in hashed content.** Entries reference members, agents, devices and service accounts by
   opaque ids only.
2. **Free text as salted commitments.** Every free text (reason, note, comment, status block, handoff context,
   lesson text, item description, plan body) is stored once in `texts` with `body`, a random 16-byte `salt`,
   `commitment = SHA-256(salt || UTF-8 body)`, its author and its record. The journal entry holds
   `{"field": "reason", "text_id": "txt_…", "commitment": "<hex>"}`. Erasure deletes `body` and `salt` (sets
   `erased_at`); the commitment stays, the chain verifies, and nothing can be guessed back.
3. **Pseudonymization.** Erasure of a member sets `display_name` to `former member N` (N counts per organization), clears
   `email`, the OIDC issuer and subject (keeping a salted hash so the same person is not re-matched by accident),
   renames their devices `former device N`, deletes their free text as above, and records `member.erased` in the
   organization chain. Records keep pointing at the same ids.
4. **Retention.** Journal tables are range-partitioned by month on `recorded_at`. A daily job, per organization,
   computes the cutoff (`now() - retention`), and for each chain removes the prefix of entries older than the cutoff
   through the `SECURITY DEFINER` function `baton_journal_apply_retention(org, chain, through_seq)`, after writing a
   retention checkpoint (first retained sequence and the hash that precedes it). A legal hold makes the function
   refuse. A monthly partition whose every row is gone is detached and dropped by the migrator-owned
   `baton_journal_drop_empty_partitions()`. Imported entries carry the import time as their entry time, so their
   retention counts from the import (PO-2).
5. **Other retention.** Presence details (heartbeat history) 30 days; idempotency keys 24 hours; live events 2
   hours; terminal claim rows 30 days (their history is in the journal); session notices 7 days; access logs with IP
   addresses 14 days (outside the database); texts with their record; webhook delivery logs 30 days (next release).
6. **Accounting visibility (D21).** Per-member active time, per-agent time and usage are returned only to that
   member. Any total shown to someone else that includes per-member time is computed over at least 3 contributing
   members, otherwise the API returns `{"suppressed": "fewer than 3 people"}`. Rankings and per-person comparisons
   are never offered.
7. **Data subject requests.** Export (article 15) as JSON within an hour through an asynchronous data request;
   erasure (article 17) within 30 days after the retention the security purpose needs, through an admin-approved
   data request.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Salted commitments outside the hash (chosen) | Erasure keeps the chain; nothing reversible | **Chosen** |
| B. Unsalted hashes of text | Simple, but short texts are guessable after erasure | Rejected |
| C. Text inside the hashed content, chain rewritten on erasure | Exact, but erasure breaks verification and every checkpoint | Rejected |
| D. Crypto-shredding (per-member keys, encrypted text) | Strong, but key management for every read and search | Rejected for v1 |
| Retention by `DELETE` only | Simple, but bloat on a 30-million-row table | Rejected; partitions plus a prefix delete |

## Consequences

- Search indexes hold text, so erasure also deletes the member's rows from `search_documents`.
- An auditor can verify that a text existed and was not changed while it existed, not what it said after erasure.

> **Amended by [ADR 0025](0025-others-history-and-personal-data-in-shared-records.md)** (2026-12-21): no email,
> email hash or `user@machine` string in hashed content (G-2, G-3); the export is downloaded once within 24 hours
> through a one-time link (D55) and carries the article 15(1) information (G-6).
>
> **Amended by [ADR 0032](0032-results-findings-citations-and-checks-of-every-kind.md)** (2026-12-21): citation quotes (at most 500 characters) are erasable texts, only their hash in the journal.
>
> **Amended by [ADR 0036](0036-time-travel-with-history-tables-and-journal-positions.md)** (2026-12-21): erasure rewrites the personal columns of history rows; history ages out with the journal.
