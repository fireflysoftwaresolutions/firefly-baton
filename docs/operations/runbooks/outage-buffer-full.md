# A client's outage buffer is full

Use this runbook when a device's outage buffer reached its limit and stopped keeping events.

## Detection

- The replay records an `outage.gap_recorded` entry, and the member sees the gap in `baton status`.
- The buffer keeps at most 10,000 events or 20 MiB per organization on a device.

## Impact

- Events after the limit were not kept: baton's record of that device's work has a gap, which is recorded as a
  gap, never filled in.
- Nothing on the server is lost or changed.

## Steps

1. Restore the device's connection to baton (see [baton is unreachable from clients](baton-unreachable.md)).
2. Run `baton replay` to send what the buffer holds.
3. Tell the member which period the gap covers; they add a note or a result for work the record misses.

## Verification

1. `baton status` shows an empty buffer.
2. The gap appears once in the journal, as `outage.gap_recorded`.

## See also

[A client's local state is corrupt](client-state-corrupt.md)
