# Time travel: every state at any past moment

This page explains how baton shows its state as it was at a past moment, such as last Tuesday at 17:00, and what
limits that view.

## Journal positions

Every change baton commits takes the next **journal position**, a number that only grows across the whole
deployment. Every answer that reads state says which position it reflects, in the `Baton-Journal-Position` header
(and in `_meta` of MCP answers). A position is an exact moment: reading at it again gives the same answer.

## How a past moment is read

Each state table has a history table. When a change replaces a row, the database copies the old version into the
history table with the positions it was valid between. A read **as of** a moment resolves a time to the last
position committed by then, and reads the rows that were current at that position.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../architecture/diagrams/time-travel-dark.svg">
  <img src="../architecture/diagrams/time-travel-light.svg" alt="A command changes state rows; triggers copy each old version into its history table; the journal entry is appended; at the end, under the live lock, the transaction gets the next journal position. An as_of read resolves a time to a position and reads current and history rows valid at that position." width="100%">
</picture>

## Where you use it

| Where | How |
| --- | --- |
| The console | The time control in the header, on any page; **Back to now** returns to the live page |
| The `baton` command | `--as-of` on every read of state, with a position such as `1204330` or a time such as `2026-12-20T17:00:00Z`; stderr names the position and time it answered |
| The REST API | `as_of` on every read of state; `Baton-Min-Position` reads at least a position an earlier answer named |
| MCP | `as_of` on the tools that read state |

## Limits

- **Rights are today's.** What you may see at a past moment is decided by your rights now: a project you lost access
  to stays hidden, even for a moment when you had access.
- **Retention.** The oldest moment you can read is the organization's retention (13 months by default). An earlier
  moment answers `as-of-before-retention` with the oldest moment that works. A legal hold keeps everything.
- **Not in the future.** A moment after now answers `as-of-in-future`.
- **Reads only.** A change sent with `as_of` answers `as-of-on-write` and changes nothing.
- **Things that did not exist yet.** A record created after the moment answers `404` and says when it came to be.

## See also

[Read a past moment](../how-to/read-a-past-moment.md) · [The journal](journal.md) ·
[ADR 0036: time travel](../adr/0036-time-travel-with-history-tables-and-journal-positions.md)
