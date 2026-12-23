# Privacy and retention

This page explains what personal data baton keeps, how long it keeps it, and how a person's data is exported or
erased without breaking the hash-chained journal.

## Metadata, not contents

baton records who did what, where, and when: names, the parts people claim, reasons, handoff notes, plans,
comments, and the addresses and digests of results. It never stores the contents of documents, datasets, prompts,
transcripts, screens, or keystrokes. The [processing notice](../compliance/processing-notice.md) lists every kind of
record and why it is kept.

## Personal data stays out of the chain

The journal's hashes never cover personal data, so erasing it never breaks a chain:

- **Ids, not names.** Entries name people, agents, devices, and service accounts by opaque ids.
- **Free text as commitments.** A reason, a note, a comment, or a handoff's context is stored once, with a random
  salt; the journal holds only a hash of the salt and the text. Erasure deletes the text and the salt, and the hash
  that stays can never be guessed back.

## Erasure

An erased member keeps their ids, so every record still points at the same person, but nothing says who they were:
their name becomes **former member N**, their email and sign-in identity are cleared, their devices become
**former device N**, and their free text is deleted. A person asks for it on **Your data**; an admin approves or
refuses it on **Data requests**. A copy of a person's data comes as JSON from the same page. See
[Export and erase personal data](../how-to/export-and-erase-personal-data.md).

## How long baton keeps what

| Data | Kept |
| --- | --- |
| The journal | 13 months by default; an admin sets 3 to 120 months. Every day at 02:20, entries older than that are removed, each chain after a checkpoint |
| Presence details (heartbeat history) | 30 days |
| Ended claims (their history stays in the journal) | 30 days |
| Idempotency keys | 24 hours |
| Live events | 2 hours |
| Session notices | 7 days |
| Access logs with IP addresses, outside the database | 14 days |
| Database backups and archived write-ahead log | 30 days at most, so erased data leaves them within the erasure window |

A **legal hold** stops retention: nothing ages out, and the oldest moment you can read stays where it is.
See [Operations: retention and legal hold](../operations.md#set-retention-and-legal-hold).

## No ranking of people

Time per person is shown only to that person. A total shown to anyone else that includes people's time needs at
least 3 people, or reads **fewer than 3 people**. No page or report ranks or compares people by output.

## See also

[Processing notice](../compliance/processing-notice.md) · [Member guidance](../compliance/member-guidance.md) ·
[Time travel](time-travel.md) ·
[ADR 0016: personal data, erasure, and retention](../adr/0016-personal-data-erasure-and-retention.md)
