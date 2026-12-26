-- firefly baton: the member erasures a database's journal holds, one JSON line per erasure, for
-- `baton-server erasures reapply` after a restore (docs/operations/runbooks/restore.md). Run it as the superuser or
-- the administrator on a database that still holds the journal after the restored moment: the replaced database if
-- it still runs, or a copy of it restored to the end of the WAL archive. Never on the restored database alone, which
-- has lost the erasures that matter. The variable `since` is the restored moment, the time of the newest journal entry
-- of the restored database, as for revocations.sql:
--
--   since=$(psql "host=new-db… dbname=baton user=postgres sslmode=verify-full" -At \
--     -c "SELECT max(recorded_at) FROM baton.journal_entries")
--   (umask 077; psql "host=old-db… dbname=baton user=postgres sslmode=verify-full" -At -v ON_ERROR_STOP=1 \
--     -v since="$since" -f deploy/postgres/erasures.sql > erasures.jsonl)
--
-- It lists the erasures recorded from an hour before that moment on: an entry's time is its transaction's start, so
-- one that committed after the restored moment can carry an earlier time, and an erasure the restored database holds
-- already only answers `already erased`. Older erasures are in the restored database, and the list leaves them out.
--
-- Each line holds ids, the entry's place in its organization's chain and when it was recorded, and the successor the
-- member's last deactivation before it named (null when the journal holds none), never a name or an email:
-- {"org": "…", "member": "…", "seq": 1042, "recorded_at": "2026-12-22T09:00:00.000000Z", "successor": "…"}
--
-- It reads each organization's erasures on journal_entries_type_ix and each successor on journal_entries_subject_ix,
-- so it never scans the journal, whatever its size.

WITH bound AS (
  SELECT (:'since')::timestamptz - interval '1 hour' AS since
)
SELECT json_build_object(
         'org', e.org_id,
         'member', e.subject_id,
         'seq', e.seq,
         'recorded_at', to_char(e.recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
         'successor', (SELECT d.payload ->> 'successor'
                         FROM baton.journal_entries d
                        WHERE d.org_id = e.org_id AND d.type = 'member.deactivated' AND d.subject_type = 'member'
                          AND d.subject_id = e.subject_id AND d.recorded_at <= e.recorded_at
                        ORDER BY d.recorded_at DESC, d.seq DESC
                        LIMIT 1)
       )::text
  FROM baton.organizations o
 CROSS JOIN bound b
 CROSS JOIN LATERAL (SELECT x.org_id, x.subject_id, x.seq, x.recorded_at
                       FROM baton.journal_entries x
                      WHERE x.org_id = o.id AND x.type = 'member.erased' AND x.subject_type = 'member'
                        AND x.recorded_at >= b.since) e
 ORDER BY e.org_id, e.seq;
