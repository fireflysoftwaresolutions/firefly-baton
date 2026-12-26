-- Stands in for the clients of the NFR-6 data set (../nfr6_data.sql) during a measurement run on a real server.
--
-- The data set is a moment: its live sessions last heartbeated and were last active at the load, and their leases
-- end 10 minutes after it (the default lease time); its waiting claims wait 25 minutes. A server's sweeper then turns
-- the active sessions idle 15 minutes after the load, marks every session stale 90 seconds after it, expires their
-- claims once the leases end, and denies the waiting claims. Run this as the superuser once before the server starts
-- and then every 20 to 60 seconds until the run ends: each run is the heartbeat and the activity every live session
-- of the data set would send (its last heartbeat and activity now, its lease 10 minutes on and never shorter), keeps
-- every waiting claim of the data set waiting, and keeps every claim they hold within its longest hold (7 hours on,
-- as at the load, and never shorter), so a pause between runs longer than the hold expires none of them.
--
-- It picks the data set's rows by who they are, whatever the server wrote to them since: the live sessions whose
-- host session id starts with nfr6-live-, as the data set names them, and the waiting and held claims they hold. The sessions
-- and claims a measurement creates keep their own clients' timing. It writes as the load does, with the triggers off,
-- and changes no tracked column (a heartbeat's columns are excluded from history, a claim's wait is no field a state
-- verification compares).
--
-- Locks: one row per transaction, and a row a server transaction holds is skipped until the next run. The server
-- takes its locks in its own order (a grant locks the waiting claim, then its session's row to extend the lease),
-- so a keeper that held one row while it waited for another would deadlock with it; one that holds a single row and
-- never waits cannot. It is one statement, so psql -f and a driver's simple query both run it outside a transaction
-- block, where it may commit.
DO $keep_live$
DECLARE
  r record;
BEGIN
  FOR r IN
    SELECT c.org_id, c.id
      FROM baton.sessions s
      JOIN baton.claims c ON c.org_id = s.org_id AND c.holder_session_id = s.id AND c.state = 'waiting'
     WHERE s.state IN ('active', 'idle') AND s.liveness = 'heartbeat' AND s.host_session_id LIKE 'nfr6-live-%'
     ORDER BY c.org_id, c.id
  LOOP
    PERFORM set_config('session_replication_role', 'replica', true);
    PERFORM set_config('synchronous_commit', 'off', true);
    UPDATE baton.claims c
       SET wait_until = greatest(c.wait_until, now() + interval '25 minutes')
      FROM (SELECT org_id, id FROM baton.claims
             WHERE org_id = r.org_id AND id = r.id AND state = 'waiting' FOR UPDATE SKIP LOCKED) mine
     WHERE c.org_id = mine.org_id AND c.id = mine.id;
    COMMIT;
  END LOOP;
  FOR r IN
    SELECT c.org_id, c.id
      FROM baton.sessions s
      JOIN baton.claims c ON c.org_id = s.org_id AND c.holder_session_id = s.id AND c.state = 'granted'
                         AND c.lease_class = 'session'
     WHERE s.state IN ('active', 'idle') AND s.liveness = 'heartbeat' AND s.host_session_id LIKE 'nfr6-live-%'
     ORDER BY c.org_id, c.id
  LOOP
    PERFORM set_config('session_replication_role', 'replica', true);
    PERFORM set_config('synchronous_commit', 'off', true);
    UPDATE baton.claims c
       SET hold_until = greatest(c.hold_until, now() + interval '7 hours')
      FROM (SELECT org_id, id FROM baton.claims
             WHERE org_id = r.org_id AND id = r.id AND state = 'granted' FOR UPDATE SKIP LOCKED) mine
     WHERE c.org_id = mine.org_id AND c.id = mine.id;
    COMMIT;
  END LOOP;
  FOR r IN
    SELECT s.org_id, s.id
      FROM baton.sessions s
     WHERE s.state IN ('active', 'idle') AND s.liveness = 'heartbeat' AND s.host_session_id LIKE 'nfr6-live-%'
     ORDER BY s.org_id, s.id
  LOOP
    PERFORM set_config('session_replication_role', 'replica', true);
    PERFORM set_config('synchronous_commit', 'off', true);
    UPDATE baton.sessions s
       SET last_heartbeat_at = now(), last_activity_at = now(),
           lease_end = greatest(s.lease_end, now() + interval '10 minutes')
      FROM (SELECT org_id, id FROM baton.sessions
             WHERE org_id = r.org_id AND id = r.id AND state IN ('active', 'idle') FOR UPDATE SKIP LOCKED) mine
     WHERE s.org_id = mine.org_id AND s.id = mine.id;
    COMMIT;
  END LOOP;
END $keep_live$;
