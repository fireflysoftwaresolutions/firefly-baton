-- firefly baton: the member erasures a database's journal holds, one JSON line per erasure, for
-- `baton-server erasures reapply` after a restore (docs/operations/runbooks/restore.md). Run it as the superuser or
-- the administrator on a database that still holds the journal after the restored moment: the replaced database if
-- it still runs, or a copy of it restored to the end of the WAL archive. Never on the restored database alone, which
-- has lost the erasures that matter.
--
--   psql "host=… dbname=baton user=postgres sslmode=verify-full" -At -f deploy/postgres/erasures.sql > erasures.jsonl
--
-- Each line holds ids, the entry's place in its organization's chain and when it was recorded, and the successor the
-- member's last deactivation before it named (null when the journal holds none), never a name or an email:
-- {"org": "…", "member": "…", "seq": 1042, "recorded_at": "2026-12-22T09:00:00.000000Z", "successor": "…"}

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
  FROM baton.journal_entries e
 WHERE e.type = 'member.erased' AND e.subject_type = 'member'
 ORDER BY e.org_id, e.seq;
