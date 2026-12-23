# The outbox backlog grows

Use this runbook when integration events are written faster than the relay delivers them.

## Detection

- Not built yet: the outbox (pyfly's PostgreSQL outbox tables) and its relay are not in the server, so no relay lag
  metric exists. Integration events are not delivered today; the live stream uses `live_events`, which this
  runbook does not cover.

## Impact

- Once the outbox exists: consumers receive events late. Events are kept and delivered at least once, each with its
  journal entry id, so consumers remove duplicates.

## Steps

1. Check the consumers the relay delivers to: an endpoint that is down or slow holds the backlog.
2. Fix or pause the consumer; the relay delivers what waits once it answers again.
3. Never delete outbox rows by hand to clear the backlog.

## Verification

1. The relay lag goes back below its alert threshold.

## See also

[ADR 0037: resilience and recovery](../../adr/0037-resilience-and-recovery.md)
