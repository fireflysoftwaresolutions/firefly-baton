-- firefly baton: the revocations a database's journal holds after a moment, one JSON line per revocation, for
-- `baton-server revocations reapply` after a restore (docs/operations/runbooks/restore.md). Run it as the superuser or
-- the administrator on a database that still holds the journal after the restored moment: the replaced database if
-- it still runs, or a copy of it restored to the end of the WAL archive. Never on the restored database alone, which
-- has lost the revocations that matter. The variable `since` is the restored moment: the time of the newest journal
-- entry of the restored database.
--
--   since=$(psql "host=new-db… dbname=baton user=postgres sslmode=verify-full" -At \
--     -c "SELECT max(recorded_at) FROM baton.journal_entries")
--   (umask 077; psql "host=old-db… dbname=baton user=postgres sslmode=verify-full" -At -v ON_ERROR_STOP=1 \
--     -v since="$since" -f deploy/postgres/revocations.sql > revocations.jsonl)
--
-- It lists what was recorded from an hour before that moment on: an entry's time is its transaction's start, so one
-- that committed after the restored moment can carry an earlier time, and a revocation the restored database holds
-- already only answers `already revoked`. Each line holds ids, the entry's place in its organization's chain and when
-- it was recorded, never a name or an email:
--
--   token       token.revoked, with its reason, and token.rotated, the token a rotation replaced (reason "rotated")
--   device      device.revoked, "lost" true for a device reported lost
--   delegation  delegation.revoked
--   member      each member's last member.deactivated that no member.reactivated follows, with its successor
--   role        each member's last member.role_changed, with the role it set (the command never raises a role)
--   watermark   each OAuth connector client's revocation watermark (connector_revocations, C-SE-04) from that hour on
--   provider    each sign-in provider's last identity_provider.disabled or .removed that no .enabled follows,
--               "removed" true for a removal (the command never turns a provider on)
--   identity_link  identity_link.revoked
--   domain      domain.removed
--   service_account  each service account's last service_account.disabled that no service_account.enabled follows
--               (an account enabled again after it stays as the restored database holds it)
--   legal_hold  each organization's last org.legal_hold_set or org.legal_hold_released, "legal_hold" true for a hold
--               set; the subject is the organization (the command applies it first, before the erasures of the
--               restore runbook's next step look at the hold)
--   grant       each member's last project.grant_set or project.grant_removed on each project (the subject), with the
--               "member", the "project_role" it left (null: removed) and the "receiver" of the handoff it named, from
--               that handoff's handoff.proposed (null when nothing was handed over); the command never raises a grant
--   team        each member's last team.member_added, .role_changed or .member_removed in each team (the subject),
--               with the "member", the "team_role" it left (null: removed) and the "receiver", as for a grant
--
-- {"kind": "token", "org": "…", "id": "…", "seq": 1042, "recorded_at": "2026-12-22T09:00:00.000000Z", "reason": "…"}
--
-- It reads each organization's entries of these types on journal_entries_type_ix, from that hour on only, and each
-- receiver on journal_entries_subject_ix. A grant's seq is its project's chain's, every other line's its
-- organization's.

WITH bound AS (
  SELECT (:'since')::timestamptz - interval '1 hour' AS since
), later AS (
  SELECT x.org_id, x.seq, x.recorded_at, x.type, x.subject_id, x.payload
    FROM baton.organizations o
   CROSS JOIN bound b
   CROSS JOIN LATERAL (SELECT e.org_id, e.seq, e.recorded_at, e.type, e.subject_id, e.payload
                         FROM baton.journal_entries e
                        WHERE e.org_id = o.id
                          AND e.type IN ('token.revoked', 'token.rotated', 'device.revoked', 'delegation.revoked',
                                         'member.deactivated', 'member.reactivated', 'member.role_changed',
                                         'identity_provider.enabled', 'identity_provider.disabled',
                                         'identity_provider.removed', 'identity_link.revoked', 'domain.removed',
                                         'service_account.disabled', 'service_account.enabled', 'org.legal_hold_set',
                                         'org.legal_hold_released', 'project.grant_set', 'project.grant_removed',
                                         'team.member_added', 'team.role_changed', 'team.member_removed')
                          AND e.recorded_at >= b.since) x
), last_status AS (
  SELECT DISTINCT ON (org_id, subject_id) org_id, seq, recorded_at, type, subject_id, payload
    FROM later
   WHERE type IN ('member.deactivated', 'member.reactivated')
   ORDER BY org_id, subject_id, recorded_at DESC, seq DESC
), last_role AS (
  SELECT DISTINCT ON (org_id, subject_id) org_id, seq, recorded_at, subject_id, payload
    FROM later
   WHERE type = 'member.role_changed'
   ORDER BY org_id, subject_id, recorded_at DESC, seq DESC
), last_provider AS (
  SELECT DISTINCT ON (org_id, subject_id) org_id, seq, recorded_at, type, subject_id
    FROM later
   WHERE type IN ('identity_provider.enabled', 'identity_provider.disabled', 'identity_provider.removed')
   ORDER BY org_id, subject_id, recorded_at DESC, seq DESC
), last_account AS (
  SELECT DISTINCT ON (org_id, subject_id) org_id, seq, recorded_at, type, subject_id
    FROM later
   WHERE type IN ('service_account.disabled', 'service_account.enabled')
   ORDER BY org_id, subject_id, recorded_at DESC, seq DESC
), last_hold AS (
  SELECT DISTINCT ON (org_id) org_id, seq, recorded_at, type, subject_id
    FROM later
   WHERE type IN ('org.legal_hold_set', 'org.legal_hold_released')
   ORDER BY org_id, recorded_at DESC, seq DESC
), last_access AS (
  SELECT DISTINCT ON (org_id, kind, subject_id, payload ->> 'member') org_id, seq, recorded_at, kind, subject_id,
         payload ->> 'member' AS member, payload ->> 'role' AS role, payload ->> 'handoff' AS handoff
    FROM (SELECT l.*, CASE WHEN l.type LIKE 'project.%' THEN 'grant' ELSE 'team' END AS kind
            FROM later l
           WHERE l.type IN ('project.grant_set', 'project.grant_removed', 'team.member_added', 'team.role_changed',
                            'team.member_removed')) a
   ORDER BY org_id, kind, subject_id, payload ->> 'member', recorded_at DESC, seq DESC
), lines AS (
  SELECT org_id, seq,
         json_build_object('kind', 'token', 'org', org_id, 'id', subject_id, 'seq', seq,
                           'recorded_at', to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                           'reason', CASE WHEN type = 'token.rotated' THEN 'rotated' ELSE payload ->> 'reason' END) AS line
    FROM later
   WHERE type IN ('token.revoked', 'token.rotated')
  UNION ALL
  SELECT org_id, seq,
         json_build_object('kind', 'device', 'org', org_id, 'id', subject_id, 'seq', seq,
                           'recorded_at', to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                           'lost', payload ->> 'reason' = 'lost')
    FROM later
   WHERE type = 'device.revoked'
  UNION ALL
  SELECT org_id, seq,
         json_build_object('kind', 'delegation', 'org', org_id, 'id', subject_id, 'seq', seq,
                           'recorded_at', to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))
    FROM later
   WHERE type = 'delegation.revoked'
  UNION ALL
  SELECT org_id, seq,
         json_build_object('kind', 'member', 'org', org_id, 'id', subject_id, 'seq', seq,
                           'recorded_at', to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                           'successor', payload ->> 'successor')
    FROM last_status
   WHERE type = 'member.deactivated'
  UNION ALL
  SELECT org_id, seq,
         json_build_object('kind', 'role', 'org', org_id, 'id', subject_id, 'seq', seq,
                           'recorded_at', to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                           'org_role', payload ->> 'org_role')
    FROM last_role
  UNION ALL
  SELECT org_id, seq,
         json_build_object('kind', 'provider', 'org', org_id, 'id', subject_id, 'seq', seq,
                           'recorded_at', to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                           'removed', type = 'identity_provider.removed')
    FROM last_provider
   WHERE type <> 'identity_provider.enabled'
  UNION ALL
  SELECT org_id, seq,
         json_build_object('kind', CASE WHEN type = 'domain.removed' THEN 'domain' ELSE 'identity_link' END,
                           'org', org_id, 'id', subject_id, 'seq', seq,
                           'recorded_at', to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))
    FROM later
   WHERE type IN ('identity_link.revoked', 'domain.removed')
  UNION ALL
  SELECT org_id, seq,
         json_build_object('kind', 'service_account', 'org', org_id, 'id', subject_id, 'seq', seq,
                           'recorded_at', to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))
    FROM last_account
   WHERE type = 'service_account.disabled'
  UNION ALL
  SELECT org_id, seq,
         json_build_object('kind', 'legal_hold', 'org', org_id, 'id', subject_id, 'seq', seq,
                           'recorded_at', to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                           'legal_hold', type = 'org.legal_hold_set')
    FROM last_hold
  UNION ALL
  SELECT a.org_id, a.seq,
         json_build_object('kind', a.kind, 'org', a.org_id, 'id', a.subject_id, 'seq', a.seq,
                           'recorded_at', to_char(a.recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                           'member', a.member, CASE WHEN a.kind = 'grant' THEN 'project_role' ELSE 'team_role' END,
                           a.role,
                           'receiver', (SELECT h.payload ->> 'receiver'
                                          FROM baton.journal_entries h
                                         WHERE h.org_id = a.org_id AND h.subject_type = 'handoff'
                                           AND h.subject_id = a.handoff AND h.type = 'handoff.proposed'
                                         ORDER BY h.recorded_at DESC, h.seq DESC
                                         LIMIT 1))
    FROM last_access a
  UNION ALL
  SELECT w.org_id, NULL,
         json_build_object('kind', 'watermark', 'org', w.org_id, 'member', w.member_id, 'client', w.mcp_client_id,
                           'not_before', to_char(w.not_before AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))
    FROM baton.connector_revocations w
   CROSS JOIN bound b
   WHERE w.not_before >= b.since
)
SELECT line::text
  FROM lines
 ORDER BY org_id, seq NULLS LAST, line::text;
