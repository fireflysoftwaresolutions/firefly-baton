-- firefly baton: the member erasures a database's journal holds, one JSON line per erasure, for
-- `baton-server erasures reapply` after a restore (docs/operations/runbooks/restore.md). Run it as the superuser or
-- the administrator on a database that still holds the journal after the restored moment: the replaced database if
-- it still runs, or a copy of it restored to the end of the WAL archive. Never on the restored database alone, which
-- has lost the erasures that matter.
--
--   psql "host=… dbname=baton user=postgres sslmode=verify-full" -At -f deploy/postgres/erasures.sql > erasures.jsonl
--
-- Each line holds ids, the entry's place in its organization's chain and when it was recorded, never a name or an
-- email: {"org": "…", "member": "…", "seq": 1042, "recorded_at": "2026-12-22T09:00:00Z"}

SELECT json_build_object(
         'org', e.org_id,
         'member', e.subject_id,
         'seq', e.seq,
         'recorded_at', to_char(e.recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')
       )::text
  FROM baton.journal_entries e
 WHERE e.type = 'member.erased' AND e.subject_type = 'member'
 ORDER BY e.org_id, e.seq;
