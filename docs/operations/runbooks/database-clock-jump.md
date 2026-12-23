# The database clock jumps

Use this runbook when the database host's clock jumps forward or back, for example after NTP was off.

## Detection

- Your host monitoring's clock check against NTP (`chronyc tracking` or `timedatectl timesync-status`).
- Leases end too early or too late by the size of the jump; baton decides every lease on the database's clock.

## Impact

- Journal positions stay in commit order whatever the clock does; recorded times may be off during the jump.
- Claims may expire early (a jump forward) or late (a jump back) in that window.

## Steps

1. Fix time synchronization on the database host.
2. Find the claims decided in the window, as an admin:

   ```sql
   SELECT type, count(*) FROM baton.journal_entries
    WHERE type IN ('claim.expired', 'claim.granted') AND recorded_at BETWEEN '<start>' AND '<end>' GROUP BY type;
   ```

3. Tell the leads of the projects concerned: members whose claims expired early claim again.

## Verification

1. The clock check shows the host in sync.
2. New claims expire at their lease end (the sweeper check in [The sweeper stopped](sweeper-stopped.md) returns 0).

## See also

[ADR 0035: determinism and state verification](../../adr/0035-determinism-and-state-verification.md)
