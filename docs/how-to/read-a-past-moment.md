# See what the state was last Tuesday

This guide shows how to read baton as it was at a past moment, such as last Tuesday at 17:00: the board, who held
which part, and who worked where.

## Before you begin

- You can see the project now: a past moment shows only what your rights allow today.
- The moment is within the organization's retention, 13 months by default.

## In the console

1. Open the page you want to read: the project's **Work**, **Live**, or **History**.
2. Open the time control in the header and pick the day and the time. The page shows the moment, and every link you
   follow keeps it.
3. Select **Back to now** to return to the live page.

Nothing can change while you read a past moment: the page's actions wait until you are back to now.

## From a terminal

Every read of state of the `baton` command takes `--as-of`, with a time in UTC or a journal position:

```bash
baton board --project acme/eu-fee-launch --as-of 2026-12-15T17:00:00Z
baton presence --project acme/eu-fee-launch --as-of 2026-12-15T17:00:00Z
```

The board shows the cards and columns as they were then. On stderr, `baton` names the moment it answered: the
journal position the time resolved to and when that position was committed.

```text
baton: as of journal position 1198207, committed at 2026-12-15T16:59:58Z
```

A few reads have no past moment and take no `--as-of`: `baton invite ls`, since invitations keep no history, and
`baton plan distribute`, whose preview is computed from the work as it is now. A moment before the oldest one baton keeps answers
`The moment is older than the oldest kept journal position.` (the problem type `as-of-before-retention`); with
`--json`, its `oldest_as_of` member is the oldest moment that works. Pick that or a later one.

## To read exactly what someone else read

Every answer names the journal position it reflects, in the `Baton-Journal-Position` header, and `baton` prints it
for a read of a past moment. Read again at that position to get the same answer, byte for byte:

```bash
baton board --project acme/eu-fee-launch --as-of 1204330
```

A program reads the position of each answer from the SDK's `position` and passes it back as `as_of`, or as
`min_position` to read at least that state (see the
[SDK's README](../../packages/sdk/README.md#read-at-least-a-state-you-saw)).

## See also

[Time travel](../concepts/time-travel.md) · [History](../reference/console/history.md) ·
[Command reference](../cli.md) · [Problem types](../reference/problem-types.md#past-moments-and-the-journal)
