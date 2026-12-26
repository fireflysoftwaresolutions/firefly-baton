-- firefly baton: the data requests a database's journal holds open, asked from an hour before a moment, one JSON line
-- each, for `baton-server data-requests reapply` after a restore and its erasures (docs/operations/runbooks/restore.md,
-- ADR 0037 decision 11). Run it as the superuser or the administrator on a database that still holds the journal after
-- the restored moment: the replaced database if it still runs, or a copy of it restored to the end of the WAL archive.
-- Never on the restored database alone, which has lost the requests that matter. The variable `since` is the restored
-- moment, the time of the newest journal entry of the restored database, as for revocations.sql:
--
--   since=$(psql "host=new-db… dbname=baton user=postgres sslmode=verify-full" -At \
--     -c "SELECT max(recorded_at) FROM baton.journal_entries")
--   (umask 077; psql "host=old-db… dbname=baton user=postgres sslmode=verify-full" -At -v ON_ERROR_STOP=1 \
--     -v since="$since" -f deploy/postgres/data-requests.sql > data-requests.jsonl)
--
-- The first line is that database's newest journal entry, its place in its chain and its time: no request the restore
-- lost was asked after it, and the command answers `out of window` for a line that says otherwise.
--
--   {"kind" : "head", "seq" : 98211, "recorded_at" : "2026-12-22T09:14:00.000000Z"}
--
-- Then one line per request created from an hour before that moment on (an entry's time is its transaction's start, so
-- one committed after the restored moment can carry an earlier time) whose last entry is data_request.created or
-- data_request.approved: still open, waiting for the job or for an admin. Its seq and recorded_at are those of its
-- creation, the time it was asked, which keeps its deadline; "approved" is true when an admin had approved it. A
-- request the restored database holds already only answers `present`. Ids only, never a name or an email:
--
--   {"kind" : "data_request", "org" : "…", "id" : "…", "seq" : 1042, "recorded_at" : "…", "request_kind" : "erasure",
--    "member" : "…", "approved" : true}
--
-- It reads each chain's head on journal_heads and its entry on the journal's primary key, each organization's
-- creations on journal_entries_type_ix, and each request's last entry on journal_entries_subject_ix.

WITH bound AS (
  SELECT (:'since')::timestamptz - interval '1 hour' AS since
), head AS (
  SELECT e.seq, e.recorded_at
    FROM baton.journal_heads h
   CROSS JOIN LATERAL (SELECT x.seq, x.recorded_at
                         FROM baton.journal_entries x
                        WHERE x.org_id = h.org_id AND x.chain_id = h.chain_id AND x.seq = h.seq) e
   WHERE h.seq > 0
   ORDER BY e.recorded_at DESC, e.seq DESC
   LIMIT 1
), asked AS (
  SELECT c.org_id, c.seq, c.recorded_at, c.subject_id, c.payload, l.type AS last
    FROM baton.organizations o
   CROSS JOIN bound b
   CROSS JOIN LATERAL (SELECT x.org_id, x.seq, x.recorded_at, x.subject_id, x.payload
                         FROM baton.journal_entries x
                        WHERE x.org_id = o.id AND x.type = 'data_request.created'
                          AND x.recorded_at >= b.since) c
   CROSS JOIN LATERAL (SELECT y.type
                         FROM baton.journal_entries y
                        WHERE y.org_id = c.org_id AND y.subject_type = 'data_request'
                          AND y.subject_id = c.subject_id
                        ORDER BY y.recorded_at DESC, y.seq DESC
                        LIMIT 1) l
), lines AS (
  SELECT 0 AS part, NULL::uuid AS org_id, seq,
         json_build_object('kind', 'head', 'seq', seq,
                           'recorded_at', to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))
           AS line
    FROM head
  UNION ALL
  SELECT 1, org_id, seq,
         json_build_object('kind', 'data_request', 'org', org_id, 'id', subject_id, 'seq', seq,
                           'recorded_at', to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                           'request_kind', payload ->> 'kind', 'member', payload ->> 'member',
                           'approved', last = 'data_request.approved')
    FROM asked
   WHERE last IN ('data_request.created', 'data_request.approved')
)
SELECT line::text
  FROM lines
 ORDER BY part, org_id, seq;
