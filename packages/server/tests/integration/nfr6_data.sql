-- The data set of NFR-6's v1 scale, for the plan checks of test_query_plans.py (data-model.md, "Hot queries and their
-- indexes"), the performance runs against a real server, and the restore drill (tools/restore_drill.py, which loads
-- it scaled). Loaded by the superuser with triggers off, as a bulk restore is; foreign keys are not checked here, the
-- schema tests check them. One large organization (A) and a small second one (B).
--
-- What its users rely on (test_nfr6_data_set.py loads it and checks each):
-- - Every claim, work item, handoff and run has journal entries whose latest `after` is the verified fields its state
--   row holds, so verifyState agrees on every family of both organizations; earlier entries hold earlier states.
-- - Each organization has an active auditor and an admin, the members a verification is attributed to.
-- - A server starts sessions on it and grants claims: decisions carry their options' text, and the fencing token
--   sequence continues after the data set's tokens.
-- - Live claims are granted or wait behind a granted claim of the same file; root-like claims are top-level globs
--   held shared, so a path nobody claimed is free in every source.
-- - The live sessions heartbeated and were last active at the load and hold the default 10-minute lease: a run on a
--   real server renews them with perf/keep_live.sql (once before the server starts, then every 20 to 60 seconds),
--   which knows them by their host session ids (nfr6-live-…).
-- - A year of history (as_of reads, ADR 0036): every changed claim, work item, handoff, run and session of A has its
--   earlier versions in its history table, the claims the 30-day cleanup deleted over the year have all theirs, and
--   every minute of the year has a journal position; a version names its minute's transaction.
-- - The trace graph's nodes are named as the API names them (TypeIDs, item ids), so a walk can start at any of them.
SET search_path = baton, extensions, pg_catalog;
SET session_replication_role = replica;
SELECT setseed(0.42);

-- With the triggers off, the history stamp does not run: every tracked row gets a version that began long before
-- the data set's first journal position (removed again at the end, as revision 0027 leaves the columns).
DO $$
DECLARE t record;
BEGIN
  FOR t IN SELECT c.relname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
             JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'baton' AND a.attname = 'sys_from_txn' AND NOT a.attisdropped
              AND c.relkind IN ('r', 'p') AND c.relname NOT LIKE '%\_history' AND c.relname !~ '_y[0-9]{4}m[0-9]{2}$'
  LOOP
    EXECUTE format('ALTER TABLE baton.%I ALTER COLUMN sys_from_txn SET DEFAULT %L, '
                   'ALTER COLUMN sys_from_at SET DEFAULT %L', t.relname, '00000000-0000-0000-0000-000000000000',
                   now() - interval '400 days');
  END LOOP;
END $$;

CREATE OR REPLACE FUNCTION pg_temp.u7(ts timestamptz) RETURNS uuid LANGUAGE sql VOLATILE AS $$
  SELECT encode(overlay(uuid_send(gen_random_uuid()) PLACING substring(int8send((extract(epoch FROM ts) * 1000)::bigint) FROM 3) FROM 1 FOR 6), 'hex')::uuid
$$;
-- A TypeID (baton_protocol.ids.encode): the prefix and the UUID's 128 bits, padded to 130, in Crockford base32.
CREATE OR REPLACE FUNCTION pg_temp.typeid(prefix text, id uuid) RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT prefix || '_' || string_agg(substr('0123456789abcdefghjkmnpqrstvwxyz', 1 + substring(b FROM 1 + 5 * i FOR 5)::bit(5)::int, 1), '' ORDER BY i)
    FROM (SELECT B'00' || ('x' || encode(uuid_send(id), 'hex'))::bit(128) AS b) x, generate_series(0, 25) i
$$;

-- A year of history (ADR 0036): every claim, work item, handoff, run and session of organization A that changed has
-- its earlier versions in its history table, and the claims the 30-day cleanup deleted over the year have all theirs.
-- Each minute of the year is one writing transaction of A (htxn), with a journal position in commit order among the
-- journal's own; a version that began or ended in a minute names that minute's transaction and its start (hat).
CREATE OR REPLACE FUNCTION pg_temp.hat(ts timestamptz) RETURNS timestamptz LANGUAGE sql IMMUTABLE AS $$
  SELECT to_timestamp(floor(extract(epoch FROM ts) / 60) * 60)
$$;
CREATE OR REPLACE FUNCTION pg_temp.htxn(ts timestamptz) RETURNS uuid LANGUAGE sql IMMUTABLE AS $$
  SELECT (lpad(to_hex((floor(extract(epoch FROM ts) / 60) * 60000)::bigint), 12, '0') || '7000b00000000000a157')::uuid
$$;
-- Copies rows into <table>_history as the history trigger does, every column by name: p_set pairs a column with the
-- expression it takes instead (the version's own values, its sys_to_txn and sys_to_at).
CREATE OR REPLACE FUNCTION pg_temp.to_history(p_table text, p_from text, p_set text[]) RETURNS void LANGUAGE plpgsql AS $$
DECLARE names text; exprs text;
BEGIN
  SELECT string_agg(quote_ident(h.attname), ', ' ORDER BY h.attnum), string_agg(coalesce(o.expr, quote_ident(h.attname)), ', ' ORDER BY h.attnum)
    INTO names, exprs
    FROM pg_attribute h
    LEFT JOIN (SELECT p_set[2 * i - 1] AS col, p_set[2 * i] AS expr FROM generate_series(1, cardinality(p_set) / 2) i) o ON o.col = h.attname
   WHERE h.attrelid = format('baton.%I', p_table || '_history')::regclass AND h.attnum > 0 AND NOT h.attisdropped;
  EXECUTE format('INSERT INTO baton.%I (%s) SELECT %s FROM %s', p_table || '_history', names, exprs, p_from);
END $$;
DO $$
DECLARE m date; parent text; part text;
BEGIN
  FOR m IN SELECT d::date FROM generate_series(date_trunc('month', now() - interval '366 days'), date_trunc('month', now()), interval '1 month') d LOOP
    FOREACH parent IN ARRAY ARRAY['sessions_history', 'claims_history', 'claim_patterns_history', 'work_items_history', 'handoffs_history', 'progress_runs_history'] LOOP
      part := parent || '_y' || to_char(m, 'YYYY') || 'm' || to_char(m, 'MM');
      CONTINUE WHEN to_regclass('baton.' || part) IS NOT NULL;
      EXECUTE format('CREATE TABLE baton.%I PARTITION OF baton.%I FOR VALUES FROM (%L) TO (%L)', part, parent, m, (m + interval '1 month')::date);
      EXECUTE format('ALTER TABLE baton.%I OWNER TO baton_owner', part);
    END LOOP;
  END LOOP;
END $$;

-- organizations
INSERT INTO organizations (id, slug, name) VALUES
  ('0193f000-0000-7000-8000-00000000000a', 'acme', 'Acme'), ('0193f000-0000-7000-8000-00000000000b', 'other', 'Other');

-- teams, members (200 + 5: the first of each organization an admin, the second an auditor), agents, devices
CREATE TEMP TABLE orgs AS SELECT * FROM (VALUES ('0193f000-0000-7000-8000-00000000000a'::uuid, 200, 60), ('0193f000-0000-7000-8000-00000000000b'::uuid, 5, 2)) v(org_id, n_members, n_projects);
INSERT INTO teams (org_id, id, name) SELECT o.org_id, pg_temp.u7(now() - interval '400 days'), 'team ' || g FROM orgs o, generate_series(1, 10) g;
INSERT INTO members (org_id, id, kind, status, org_role, display_name, email, created_at)
SELECT o.org_id, pg_temp.u7(now() - interval '400 days' + g * interval '1 hour'), 'person', 'active',
       CASE g WHEN 1 THEN 'admin' WHEN 2 THEN 'auditor' ELSE 'member' END, 'Member ' || g, 'm' || g || '@' || o.org_id || '.test', now() - interval '400 days'
  FROM orgs o, generate_series(1, o.n_members) g;
CREATE TEMP TABLE m AS SELECT org_id, id, row_number() OVER (PARTITION BY org_id ORDER BY id) AS n FROM members;
INSERT INTO team_members (org_id, team_id, member_id, role)
SELECT m.org_id, t.id, m.id, CASE WHEN m.n <= 10 THEN 'lead' ELSE 'member' END
  FROM m JOIN LATERAL (SELECT id FROM teams t WHERE t.org_id = m.org_id ORDER BY id OFFSET (m.n % 10) LIMIT 1) t ON true;
INSERT INTO agents (org_id, id, member_id, host_kind, label)
SELECT m.org_id, pg_temp.u7(now() - interval '300 days'), m.id, k, '' FROM m, unnest(ARRAY['claude-code', 'codex']) k;
INSERT INTO devices (org_id, id, member_id, kind, name, platform)
SELECT m.org_id, pg_temp.u7(now() - interval '300 days'), m.id, 'local', 'laptop ' || m.n, (ARRAY['macos', 'windows', 'linux'])[1 + m.n % 3] FROM m;

-- sources, projects, bindings (one source per project, whole source bound)
INSERT INTO sources (org_id, id, kind, normalized_url, display_url)
SELECT o.org_id, pg_temp.u7(now() - interval '390 days'), 'git', 'github.com/acme/repo' || g, 'https://github.com/acme/repo' || g FROM orgs o, generate_series(1, o.n_projects) g;
CREATE TEMP TABLE src AS SELECT org_id, id, row_number() OVER (PARTITION BY org_id ORDER BY id) AS n FROM sources;
INSERT INTO projects (org_id, id, key, name, team_id)
SELECT s.org_id, pg_temp.u7(now() - interval '390 days'), 'acme/repo' || s.n, 'Repo ' || s.n,
       (SELECT id FROM teams t WHERE t.org_id = s.org_id ORDER BY id OFFSET (s.n % 10) LIMIT 1) FROM src s;
CREATE TEMP TABLE prj AS SELECT org_id, id, row_number() OVER (PARTITION BY org_id ORDER BY id) AS n FROM projects;
INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range)
SELECT p.org_id, pg_temp.u7(now() - interval '390 days'), p.id, s.id, '', '(,)'::textrange FROM prj p JOIN src s USING (org_id, n);

-- texts for notes (4 sections per project)
INSERT INTO texts (org_id, id, field, author_member_id, body, salt, commitment)
SELECT p.org_id, pg_temp.u7(now() - interval '30 days'), 'note', (SELECT id FROM m WHERE m.org_id = p.org_id AND m.n = 1),
       repeat('note text ', 50), substring(uuid_send(gen_random_uuid()) FROM 1 FOR 16), sha256(convert_to('x' || p.id || sec, 'UTF8'))
  FROM prj p, unnest(ARRAY['purpose', 'current_state', 'decisions_gotchas', 'links']) sec;
INSERT INTO note_sections (org_id, project_id, section, text_id)
SELECT p.org_id, p.id, sec, (SELECT t.id FROM texts t WHERE t.org_id = p.org_id ORDER BY t.id OFFSET ((p.n - 1) * 4 + i - 1) LIMIT 1)
  FROM prj p, unnest(ARRAY['purpose', 'current_state', 'decisions_gotchas', 'links']) WITH ORDINALITY AS u(sec, i);

-- sessions: 300 live in A, plus 120,000 ended over a year
INSERT INTO sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, host_session_id, liveness, trust, branch, state,
                      started_at, last_heartbeat_at, last_activity_at, lease_end, ended_at, end_reason, sys_from_txn, sys_from_at)
SELECT m.org_id, pg_temp.u7(now() - interval '1 hour'), m.id, a.id, d.id, p.id, s.id, 'claude-code', 'nfr6-live-' || g, 'heartbeat', 'device_hook', 'main',
       CASE WHEN g % 10 = 0 THEN 'idle' ELSE 'active' END, now() - interval '1 hour', now() - (g % 30) * interval '1 second', now(),
       now() + interval '10 minutes', NULL, NULL, pg_temp.htxn(now() - interval '1 hour'), pg_temp.hat(now() - interval '1 hour')
  FROM generate_series(1, 300) g
  JOIN m ON m.org_id = '0193f000-0000-7000-8000-00000000000a' AND m.n = 1 + (g % 200)
  JOIN LATERAL (SELECT id FROM agents a WHERE a.org_id = m.org_id AND a.member_id = m.id LIMIT 1) a ON true
  JOIN LATERAL (SELECT id FROM devices d WHERE d.org_id = m.org_id AND d.member_id = m.id LIMIT 1) d ON true
  JOIN prj p ON p.org_id = m.org_id AND p.n = 1 + (g % 60)
  JOIN src s ON s.org_id = m.org_id AND s.n = p.n;
INSERT INTO sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, host_session_id, liveness, trust, branch, state,
                      started_at, last_heartbeat_at, last_activity_at, lease_end, ended_at, end_reason, version, sys_from_txn, sys_from_at)
SELECT m.org_id, pg_temp.u7(t), m.id, a.id, d.id, p.id, s.id, 'claude-code', 'e' || g, 'heartbeat', 'device_hook', 'main', 'ended',
       t, t + interval '2 hours', t + interval '2 hours', t + interval '2 hours', t + interval '2 hours', 'host_end', 2,
       pg_temp.htxn(t + interval '2 hours'), pg_temp.hat(t + interval '2 hours')
  FROM (SELECT g, now() - interval '365 days' + g * interval '262 seconds' AS t FROM generate_series(1, 120000) g) x
  JOIN m ON m.org_id = '0193f000-0000-7000-8000-00000000000a' AND m.n = 1 + (g % 200)
  JOIN LATERAL (SELECT id FROM agents a WHERE a.org_id = m.org_id AND a.member_id = m.id LIMIT 1) a ON true
  JOIN LATERAL (SELECT id FROM devices d WHERE d.org_id = m.org_id AND d.member_id = m.id LIMIT 1) d ON true
  JOIN prj p ON p.org_id = m.org_id AND p.n = 1 + (g % 60)
  JOIN src s ON s.org_id = m.org_id AND s.n = p.n;
-- org B: 3 live sessions
INSERT INTO sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, host_session_id, liveness, trust, state, lease_end)
SELECT m.org_id, pg_temp.u7(now()), m.id, (SELECT id FROM agents a WHERE a.member_id = m.id LIMIT 1), (SELECT id FROM devices d WHERE d.member_id = m.id LIMIT 1),
       (SELECT id FROM prj WHERE prj.org_id = m.org_id AND n = 1), (SELECT id FROM src WHERE src.org_id = m.org_id AND n = 1), 'codex', 'nfr6-live-b' || m.n,
       'heartbeat', 'device_hook', 'active', now() + interval '10 minutes'
  FROM m WHERE m.org_id = '0193f000-0000-7000-8000-00000000000b' AND m.n <= 3;
-- each ended session was active from its start to its end
SELECT pg_temp.to_history('sessions', 'sessions WHERE org_id = ''0193f000-0000-7000-8000-00000000000a'' AND state = ''ended''',
       ARRAY['state', '''active''', 'ended_at', 'NULL', 'end_reason', 'NULL', 'version', '1', 'sys_from_txn', 'pg_temp.htxn(started_at)',
             'sys_from_at', 'pg_temp.hat(started_at)', 'sys_to_txn', 'pg_temp.htxn(ended_at)', 'sys_to_at', 'pg_temp.hat(ended_at)']);
CREATE TEMP TABLE live_s AS SELECT org_id, id, member_id, project_id, source_id, row_number() OVER (ORDER BY id) AS n
  FROM sessions WHERE state <> 'ended' AND org_id = '0193f000-0000-7000-8000-00000000000a';

-- work items: 200,000 in A (70 % closed), each created in the backlog and then moved to its state (version 2)
INSERT INTO work_items (org_id, id, human_id, type, project_id, title, state, bucket, priority, assignee_member_id, closed_at, created_at, updated_at, version,
                        sys_from_txn, sys_from_at)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(now() - interval '700 days' + g * interval '300 seconds'),
       'T-' || lpad(to_hex(g), 12, '0'), 'task', p.id, 'Item ' || g || ' ' || (ARRAY['refund', 'export', 'login', 'billing', 'search', 'cache'])[1 + g % 6],
       CASE WHEN g % 10 < 7 THEN 'done' ELSE (ARRAY['backlog', 'ready', 'in_progress', 'blocked', 'in_review'])[1 + g % 5] END,
       (ARRAY['now', 'next', 'later'])[1 + g % 3], (ARRAY['high', 'normal', 'low'])[1 + g % 3], m.id,
       CASE WHEN g % 10 < 7 THEN now() - interval '1 day' END, now() - interval '700 days' + g * interval '300 seconds', now() - (g % 1000) * interval '1 hour', 2,
       pg_temp.htxn(greatest(now() - (g % 1000) * interval '1 hour', now() - interval '700 days' + g * interval '300 seconds' + interval '1 minute')),
       pg_temp.hat(greatest(now() - (g % 1000) * interval '1 hour', now() - interval '700 days' + g * interval '300 seconds' + interval '1 minute'))
  FROM generate_series(1, 200000) g
  JOIN prj p ON p.org_id = '0193f000-0000-7000-8000-00000000000a' AND p.n = 1 + (g % 60)
  JOIN m ON m.org_id = '0193f000-0000-7000-8000-00000000000a' AND m.n = 1 + (g % 200);
-- each was in the backlog from its creation to its transition
SELECT pg_temp.to_history('work_items', 'work_items', ARRAY['state', '''backlog''', 'closed_at', 'NULL', 'updated_at', 'created_at', 'version', '1',
       'sys_from_txn', 'pg_temp.htxn(created_at)', 'sys_from_at', 'pg_temp.hat(created_at)', 'sys_to_txn', 'sys_from_txn', 'sys_to_at', 'sys_from_at']);

-- live claims: 50,000 in A. One monorepo source (project 1) holds 20,000; the rest spread over 59 sources.
-- 90 % literal file claims, 9 % directory patterns, 1 % root-like patterns (top-level globs, held shared by the
-- maintainers who may claim them, R8.9); 98 % granted and 2 % waiting, each waiter queued behind a granted claim of
-- a file in its source (the latest before it, else the first after it), whose path it asks for.
CREATE TEMP TABLE c_live AS
SELECT g, pg_temp.u7(now() - interval '2 hours' + g * interval '100 ms') AS id, s.id AS session_id, s.member_id,
       CASE WHEN g <= 20000 THEN 1 ELSE 2 + (g % 59) END AS src_n,
       CASE WHEN g % 100 = 0 THEN 'root' WHEN g % 100 < 10 THEN 'dir' ELSE 'file' END AS shape,
       'src/m' || (g % 40) || '/s' || (g % 23) || '/f' || g || '.py' AS file_path,
       'src/m' || (g % 40) || '/s' || (g % 23) AS dir_path,
       (ARRAY['*.md', '*.toml', '*.json', '*.lock'])[1 + (g / 100) % 4] AS root_pattern,
       CASE WHEN g % 50 = 25 THEN 'waiting' ELSE 'granted' END AS state,
       CASE WHEN g % 50 = 25 THEN now() - interval '5 minutes' ELSE now() - interval '1 hour' END AS at,
       CASE WHEN g % 100 = 0 THEN 'shared' WHEN g % 50 = 25 THEN 'exclusive' WHEN g % 7 = 0 THEN 'shared' ELSE 'exclusive' END AS mode
  FROM generate_series(1, 50000) g JOIN live_s s ON s.n = 1 + (g % 300);
CREATE INDEX ON c_live (src_n, g);
ANALYZE c_live;
UPDATE c_live w SET file_path = coalesce(
         (SELECT o.file_path FROM c_live o WHERE o.src_n = w.src_n AND o.g < w.g AND o.state = 'granted' AND o.shape = 'file' ORDER BY o.g DESC LIMIT 1),
         (SELECT o.file_path FROM c_live o WHERE o.src_n = w.src_n AND o.g > w.g AND o.state = 'granted' AND o.shape = 'file' ORDER BY o.g LIMIT 1),
         w.file_path)
 WHERE w.state = 'waiting';
INSERT INTO claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id, holder_member_id, mode, state, source_id,
                    created_via, auto, fencing_token, requested_at, queued_at, wait_until, granted_at, hold_until, sys_from_txn, sys_from_at)
SELECT '0193f000-0000-7000-8000-00000000000a', c.id, 'path', 'path:' || s.id, hashtextextended('baton:claim-scope:0193f000-0000-7000-8000-00000000000a:path:' || s.id, 0),
       p.id, 'session', c.session_id, c.member_id, c.mode, c.state, s.id, 'hook', true,
       CASE WHEN c.state = 'granted' THEN 20000000 + c.g END, CASE WHEN c.state = 'waiting' THEN now() - interval '5 minutes' ELSE now() - interval '1 hour' END,
       CASE WHEN c.state = 'waiting' THEN now() - interval '5 minutes' END, CASE WHEN c.state = 'waiting' THEN now() + interval '25 minutes' END,
       CASE WHEN c.state = 'granted' THEN now() - interval '1 hour' END, CASE WHEN c.state = 'granted' THEN now() + interval '7 hours' END,
       pg_temp.htxn(c.at), pg_temp.hat(c.at)
  FROM c_live c JOIN src s ON s.org_id = '0193f000-0000-7000-8000-00000000000a' AND s.n = c.src_n
  JOIN prj p ON p.org_id = s.org_id AND p.n = s.n;
INSERT INTO claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, is_literal, live, sys_from_txn, sys_from_at)
SELECT '0193f000-0000-7000-8000-00000000000a', c.id, 0, s.id,
       CASE c.shape WHEN 'file' THEN c.file_path WHEN 'dir' THEN c.dir_path || '/**' ELSE c.root_pattern END,
       CASE c.shape WHEN 'file' THEN c.file_path || '/**' WHEN 'dir' THEN c.dir_path || '/**' ELSE c.root_pattern || '/**' END,
       CASE c.shape WHEN 'file' THEN c.file_path WHEN 'dir' THEN c.dir_path ELSE '' END,
       c.shape = 'file', true, pg_temp.htxn(c.at), pg_temp.hat(c.at)
  FROM c_live c JOIN src s ON s.org_id = '0193f000-0000-7000-8000-00000000000a' AND s.n = c.src_n;
-- a second pattern on a third of the claims
INSERT INTO claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, is_literal, live, sys_from_txn, sys_from_at)
SELECT '0193f000-0000-7000-8000-00000000000a', c.id, 1, s.id, c.file_path || '.bak', c.file_path || '.bak/**', c.file_path || '.bak', true, true,
       pg_temp.htxn(c.at), pg_temp.hat(c.at)
  FROM c_live c JOIN src s ON s.org_id = '0193f000-0000-7000-8000-00000000000a' AND s.n = c.src_n WHERE c.g % 3 = 0;

CREATE TEMP TABLE ended_s AS SELECT id, member_id, row_number() OVER (ORDER BY id) AS n FROM sessions
 WHERE state = 'ended' AND org_id = '0193f000-0000-7000-8000-00000000000a';
ANALYZE ended_s;
-- terminal claims of the last 30 days: 600,000, all ended before the load, held by the 9,900 latest ended sessions
-- (patterns kept with live = false):
-- 80 % released and 15 % expired after 20 minutes held (version 2), 5 % denied at their request (version 1)
INSERT INTO claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id, holder_member_id, mode, state, source_id,
                    created_via, auto, fencing_token, requested_at, granted_at, hold_until, ended_at, ended_reason, version, sys_from_txn, sys_from_at)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(t), 'path', 'path:' || s.id, hashtextextended('baton:claim-scope:0193f000-0000-7000-8000-00000000000a:path:' || s.id, 0),
       p.id, 'session', es.id, es.member_id, 'exclusive', x.state, s.id, 'hook', true,
       CASE WHEN x.state <> 'denied' THEN 10000000 + g END, t, CASE WHEN x.state <> 'denied' THEN t END, CASE WHEN x.state <> 'denied' THEN t + interval '8 hours' END,
       CASE WHEN x.state = 'denied' THEN t ELSE t + interval '20 minutes' END,
       CASE x.state WHEN 'released' THEN 'released' WHEN 'expired' THEN 'lease' ELSE 'denied' END, CASE WHEN x.state = 'denied' THEN 1 ELSE 2 END,
       pg_temp.htxn(CASE WHEN x.state = 'denied' THEN t ELSE t + interval '20 minutes' END), pg_temp.hat(CASE WHEN x.state = 'denied' THEN t ELSE t + interval '20 minutes' END)
  FROM (SELECT g, now() - interval '30 days 20 minutes' + g * interval '4320 ms' AS t,
               CASE WHEN g % 20 = 0 THEN 'denied' WHEN g % 20 < 4 THEN 'expired' ELSE 'released' END AS state FROM generate_series(1, 600000) g) x
  JOIN src s ON s.org_id = '0193f000-0000-7000-8000-00000000000a' AND s.n = 1 + (g % 60)
  JOIN prj p ON p.org_id = s.org_id AND p.n = s.n
  JOIN ended_s es ON es.n = (SELECT count(*) FROM ended_s) - g % 9900;   -- the sessions that ended in about the last 30 days
INSERT INTO claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, is_literal, live, sys_from_txn, sys_from_at)
SELECT c.org_id, c.id, 0, c.source_id, 'src/m' || (abs(hashtext(c.id::text)) % 40) || '/x.py', 'src/m' || (abs(hashtext(c.id::text)) % 40) || '/x.py/**',
       'src/m' || (abs(hashtext(c.id::text)) % 40) || '/x.py', true, false, pg_temp.htxn(c.requested_at), pg_temp.hat(c.requested_at)
  FROM claims c WHERE c.state NOT IN ('granted', 'waiting');
-- each that was granted was held from its request to its end
SELECT pg_temp.to_history('claims', 'claims WHERE state IN (''released'', ''expired'')',
       ARRAY['state', '''granted''', 'ended_at', 'NULL', 'ended_reason', 'NULL', 'version', '1', 'sys_from_txn', 'pg_temp.htxn(requested_at)',
             'sys_from_at', 'pg_temp.hat(requested_at)', 'sys_to_txn', 'sys_from_txn', 'sys_to_at', 'sys_from_at']);
-- the claims of the rest of the year, ended before the last 30 days and deleted by the daily cleanup at 03:00, 30 days
-- after their end (the first ones of the year's last day an hour before the load): 6,680,000 at the rate of the last
-- 30 days, each held 20 minutes by a session of the data set or denied at its request, with tokens below theirs
CREATE TEMP TABLE deleted_c (LIKE baton.claims INCLUDING DEFAULTS);
ALTER TABLE deleted_c ADD COLUMN deleted_at timestamptz;
INSERT INTO deleted_c (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id, holder_member_id, mode, state, source_id,
                       created_via, auto, fencing_token, requested_at, granted_at, hold_until, ended_at, ended_reason, version, sys_from_txn, sys_from_at, deleted_at)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(t), 'path', 'path:' || s.id, hashtextextended('baton:claim-scope:0193f000-0000-7000-8000-00000000000a:path:' || s.id, 0),
       p.id, 'session', es.id, es.member_id, 'exclusive', x.state, s.id, 'hook', true,
       CASE WHEN x.state <> 'denied' THEN 10000000 - g END, t, CASE WHEN x.state <> 'denied' THEN t END, CASE WHEN x.state <> 'denied' THEN t + interval '8 hours' END,
       x.ended, CASE x.state WHEN 'released' THEN 'released' WHEN 'expired' THEN 'lease' ELSE 'denied' END, CASE WHEN x.state = 'denied' THEN 1 ELSE 2 END,
       pg_temp.htxn(x.ended), pg_temp.hat(x.ended),
       least(date_trunc('day', x.ended + interval '30 days') + interval '1 day 3 hours', now() - interval '1 hour')
  FROM (SELECT g, t, CASE WHEN g % 20 = 0 THEN t ELSE t + interval '20 minutes' END AS ended,
               CASE WHEN g % 20 = 0 THEN 'denied' WHEN g % 20 < 4 THEN 'expired' ELSE 'released' END AS state
          FROM (SELECT g, now() - interval '31 days' - g * interval '4320 ms' AS t FROM generate_series(1, 6680000) g) y) x
  JOIN src s ON s.org_id = '0193f000-0000-7000-8000-00000000000a' AND s.n = 1 + (g / 20) % 60   -- every state in every source
  JOIN prj p ON p.org_id = s.org_id AND p.n = s.n
  JOIN ended_s es ON es.n = 1 + (g % 120000);
SELECT pg_temp.to_history('claims', 'deleted_c', ARRAY['sys_to_txn', 'pg_temp.htxn(deleted_at)', 'sys_to_at', 'pg_temp.hat(deleted_at)']);
SELECT pg_temp.to_history('claims', 'deleted_c WHERE state <> ''denied''',
       ARRAY['state', '''granted''', 'ended_at', 'NULL', 'ended_reason', 'NULL', 'version', '1', 'sys_from_txn', 'pg_temp.htxn(requested_at)',
             'sys_from_at', 'pg_temp.hat(requested_at)', 'sys_to_txn', 'sys_from_txn', 'sys_to_at', 'sys_from_at']);
SELECT pg_temp.to_history('claim_patterns', 'deleted_c',
       ARRAY['claim_id', 'id', 'ord', '0', 'pattern', '''src/m'' || (abs(hashtext(id::text)) % 40) || ''/x.py''',
             'pattern_key', '''src/m'' || (abs(hashtext(id::text)) % 40) || ''/x.py/**''', 'prefix_key', '''src/m'' || (abs(hashtext(id::text)) % 40) || ''/x.py''',
             'is_literal', 'true', 'exempt_exact', 'false', 'live', 'false', 'sys_from_txn', 'pg_temp.htxn(requested_at)', 'sys_from_at', 'pg_temp.hat(requested_at)',
             'sys_to_txn', 'pg_temp.htxn(deleted_at)', 'sys_to_at', 'pg_temp.hat(deleted_at)']);
DROP TABLE deleted_c;

-- handoffs, decisions, inbox, requests
INSERT INTO handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, receiver_member_id, state, context, expires_at, decided_at, created_at, version,
                      sys_from_txn, sys_from_at)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(now() - interval '365 days' + g * interval '1 hour'), p.id, 'member', m1.id, 'member', m2.id,
       CASE WHEN g % 50 = 0 THEN 'proposed' ELSE 'accepted' END, '{}', now() + interval '2 days', CASE WHEN g % 50 <> 0 THEN now() - interval '1 day' END,
       now() - interval '365 days' + g * interval '1 hour', CASE WHEN g % 50 = 0 THEN 1 ELSE 2 END,
       pg_temp.htxn(CASE WHEN g % 50 = 0 THEN now() - interval '365 days' + g * interval '1 hour' ELSE now() - interval '1 day' END),
       pg_temp.hat(CASE WHEN g % 50 = 0 THEN now() - interval '365 days' + g * interval '1 hour' ELSE now() - interval '1 day' END)
  FROM generate_series(1, 8000) g JOIN prj p ON p.org_id = '0193f000-0000-7000-8000-00000000000a' AND p.n = 1 + g % 60
  JOIN m m1 ON m1.org_id = p.org_id AND m1.n = 1 + g % 200 JOIN m m2 ON m2.org_id = p.org_id AND m2.n = 1 + (g * 7) % 200;
SELECT pg_temp.to_history('handoffs', 'handoffs WHERE state = ''accepted''',
       ARRAY['state', '''proposed''', 'decided_at', 'NULL', 'version', '1', 'sys_from_txn', 'pg_temp.htxn(created_at)', 'sys_from_at', 'pg_temp.hat(created_at)',
             'sys_to_txn', 'sys_from_txn', 'sys_to_at', 'sys_from_at']);
INSERT INTO texts (org_id, id, field, author_member_id, body, salt, commitment)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(now() - interval '365 days' + g * interval '25 minutes'), 'question', NULL, 'question ' || g, substring(uuid_send(gen_random_uuid()) FROM 1 FOR 16), sha256(convert_to('q' || g, 'UTF8'))
  FROM generate_series(1, 20000) g;
INSERT INTO decisions (org_id, id, project_id, question_text_id, options, recommended, mode, state, chosen, automatic, decided_at, created_at)
SELECT t.org_id, t.id, p.id, t.id, '[{"letter":"A","text":"Publish the summary this week"},{"letter":"B","text":"Wait for the second review"}]', 'A', 'auto', 'taken', 'A', true, t.created_at, t.created_at
  FROM (SELECT org_id, id, created_at, row_number() OVER (ORDER BY id) n FROM texts WHERE field = 'question') t
  JOIN prj p ON p.org_id = t.org_id AND p.n = 1 + t.n % 60;
INSERT INTO inbox_items (org_id, id, member_id, kind, ref_type, ref_id, summary, created_at, done_at)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(now() - interval '365 days' + g * interval '157 seconds'), m.id, 'notice', 'claim', 'clm_' || g, 'summary ' || g,
       now() - interval '365 days' + g * interval '157 seconds', CASE WHEN g % 20 <> 0 THEN now() END
  FROM generate_series(1, 200000) g JOIN m ON m.org_id = '0193f000-0000-7000-8000-00000000000a' AND m.n = 1 + g % 200;

-- trace edges: about 1,000,000, the ones the server writes, between nodes named as the API names them (TypeIDs and
-- item ids): each agent acts on behalf of its member; each session was associated with its agent and ran on its
-- device; 54,213 activities over the year each used a work item of their session's project and were associated with
-- the session's agent; 216,852 results were each generated by an activity and its session and attributed to the
-- session's member. Sessions, agents, devices, members and work items are rows of the data set; activities and
-- results are nodes only, as a graph of facts recorded by name is.
CREATE TEMP TABLE t_ses AS
SELECT s.org_id, s.id, s.member_id, s.agent_id, s.device_id, s.project_id, s.started_at, row_number() OVER (ORDER BY s.id) AS n
  FROM sessions s WHERE s.org_id = '0193f000-0000-7000-8000-00000000000a';
CREATE TEMP TABLE t_items AS
SELECT w.project_id, w.human_id, row_number() OVER (PARTITION BY w.project_id ORDER BY w.id) AS k, count(*) OVER (PARTITION BY w.project_id) AS of
  FROM work_items w WHERE w.org_id = '0193f000-0000-7000-8000-00000000000a';
CREATE INDEX ON t_ses (n);
CREATE INDEX ON t_items (project_id, k);
ANALYZE t_ses, t_items;
INSERT INTO trace_edges (org_id, id, from_type, from_id, relation, to_type, to_id, entry_id, created_at)
SELECT a.org_id, pg_temp.u7(now() - interval '300 days'), 'agent', pg_temp.typeid('agt', a.id), 'actedOnBehalfOf', 'member', pg_temp.typeid('mbr', a.member_id),
       gen_random_uuid(), now() - interval '300 days'
  FROM agents a;
INSERT INTO trace_edges (org_id, id, from_type, from_id, relation, to_type, to_id, project_id, entry_id, created_at)
SELECT s.org_id, pg_temp.u7(s.started_at), 'session', pg_temp.typeid('ses', s.id), r.relation, r.to_type, r.to_id, s.project_id, gen_random_uuid(), s.started_at
  FROM sessions s
 CROSS JOIN LATERAL (VALUES ('wasAssociatedWith', 'agent', pg_temp.typeid('agt', s.agent_id)), ('baton:ranOn', 'device', pg_temp.typeid('dev', s.device_id))) r(relation, to_type, to_id);
CREATE TEMP TABLE t_act AS
SELECT g AS n, pg_temp.typeid('act', pg_temp.u7(s.started_at + interval '10 minutes')) AS id, s.started_at + interval '10 minutes' + (g % 60) * interval '1 second' AS at,
       s.id AS session_id, s.agent_id, s.member_id, s.project_id, i.human_id
  FROM generate_series(1, 54213) g
  JOIN t_ses s ON s.n = 1 + (g % 120000)
  JOIN LATERAL (SELECT i.human_id FROM t_items i WHERE i.project_id = s.project_id AND i.k = 1 + g % i.of LIMIT 1) i ON true;
CREATE INDEX ON t_act (n);
ANALYZE t_act;
INSERT INTO trace_edges (org_id, id, from_type, from_id, relation, to_type, to_id, plan_ref, project_id, entry_id, created_at)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(a.at), 'activity', a.id, r.relation, r.to_type, r.to_id, r.plan_ref, a.project_id, gen_random_uuid(), a.at
  FROM t_act a
 CROSS JOIN LATERAL (VALUES ('used', 'item', a.human_id, NULL), ('wasAssociatedWith', 'agent', pg_temp.typeid('agt', a.agent_id), 'item:' || a.human_id)) r(relation, to_type, to_id, plan_ref);
INSERT INTO trace_edges (org_id, id, from_type, from_id, relation, to_type, to_id, project_id, entry_id, created_at)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(x.at), 'result', x.id, r.relation, r.to_type, r.to_id, a.project_id, gen_random_uuid(), x.at
  FROM (SELECT g, pg_temp.typeid('res', gen_random_uuid()) AS id FROM generate_series(1, 216852) g) y
  JOIN t_act a ON a.n = 1 + y.g % (SELECT count(*) FROM t_act)
 CROSS JOIN LATERAL (SELECT y.id, a.at + interval '30 minutes' + (y.g % 600) * interval '1 second' AS at) x
 CROSS JOIN LATERAL (VALUES ('wasGeneratedBy', 'activity', a.id), ('wasGeneratedBy', 'session', pg_temp.typeid('ses', a.session_id)),
                            ('wasAttributedTo', 'member', pg_temp.typeid('mbr', a.member_id))) r(relation, to_type, to_id);
DROP TABLE t_act, t_items, t_ses;

-- progress runs (calibration), each started and then done (version 2)
INSERT INTO texts (org_id, id, field, body, salt, commitment)
SELECT '0193f000-0000-7000-8000-00000000000a', '0193f000-0000-7000-8000-0000000000e1', 'goal', 'goal', substring(uuid_send(gen_random_uuid()) FROM 1 FOR 16), sha256('goal');
INSERT INTO progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, kind_of_work, estimate_minutes, state, started_at, ended_at, version,
                           sys_from_txn, sys_from_at)
SELECT es.org_id, pg_temp.u7(es.started_at), es.id, es.member_id, es.project_id, '0193f000-0000-7000-8000-0000000000e1',
       (ARRAY['backend', 'database', 'frontend', 'docs'])[1 + (abs(hashtext(es.id::text)) % 4)], 60, 'done', es.started_at, es.ended_at, 2,
       pg_temp.htxn(es.ended_at), pg_temp.hat(es.ended_at)
  FROM sessions es WHERE es.state = 'ended' AND abs(hashtext(es.id::text)) % 4 = 0;
SELECT pg_temp.to_history('progress_runs', 'progress_runs', ARRAY['state', '''running''', 'ended_at', 'NULL', 'version', '1',
       'sys_from_txn', 'pg_temp.htxn(started_at)', 'sys_from_at', 'pg_temp.hat(started_at)', 'sys_to_txn', 'sys_from_txn', 'sys_to_at', 'sys_from_at']);

-- search documents: 200,000 items plus 60 x 4 notes
INSERT INTO search_documents (org_id, kind, record_id, project_id, title, body, author_member_id, updated_at)
SELECT w.org_id, 'item', w.id, w.project_id, w.title, 'Context for ' || w.title || ' with words ' || md5(w.id::text) || ' añadir exportación ' || (w.human_id),
       w.assignee_member_id, w.updated_at
  FROM work_items w;

-- live events of the last two hours
INSERT INTO live_events (id, org_id, project_id, audience, type, event, created_at)
SELECT nextval('live_event_seq'), '0193f000-0000-7000-8000-00000000000a', p.id, 'project:' || p.id, 'claim.granted', '{}', now() - interval '2 hours' + g * interval '144 ms'
  FROM generate_series(1, 50000) g JOIN prj p ON p.org_id = '0193f000-0000-7000-8000-00000000000a' AND p.n = 1 + g % 60;

-- journal: one chain per project, one month of entries (2.5 million) and their paths. Every change of a claim, work
-- item, handoff and run above is an entry whose `after` holds the subject's verified fields after the change
-- (events.md, "The verified state"), the last one the fields its state row holds, so the after fold of the journal
-- agrees with the state (verifyState). The changes take four of every five entries, in the order they happened;
-- the fifth, and any left over, are tools a live session ran on a file of a project's source (tool.recorded).
INSERT INTO journal_chains (org_id, id, kind, project_id) SELECT org_id, pg_temp.u7(now() - interval '390 days'), 'project', id FROM projects;
INSERT INTO journal_heads (org_id, chain_id) SELECT org_id, id FROM journal_chains;
SET session_replication_role = replica;
DO $$
DECLARE m date; part text;
BEGIN
  -- the monthly partitions the month of entries falls in that maintenance has not made yet
  FOR m IN SELECT d::date FROM generate_series(date_trunc('month', now() - interval '31 days'), date_trunc('month', now()), interval '1 month') d LOOP
    FOREACH part IN ARRAY ARRAY['journal_entries', 'journal_paths'] LOOP
      CONTINUE WHEN to_regclass(format('baton.%I', part || '_y' || to_char(m, 'YYYY') || 'm' || to_char(m, 'MM'))) IS NOT NULL;
      EXECUTE format('CREATE TABLE baton.%I PARTITION OF baton.%I FOR VALUES FROM (%L) TO (%L)',
                     part || '_y' || to_char(m, 'YYYY') || 'm' || to_char(m, 'MM'), part, m, (m + interval '1 month')::date);
      EXECUTE format('ALTER TABLE baton.%I OWNER TO baton_owner', part || '_y' || to_char(m, 'YYYY') || 'm' || to_char(m, 'MM'));
    END LOOP;
  END LOOP;
END $$;
CREATE TEMP TABLE pch AS SELECT org_id, project_id, id AS chain_id FROM journal_chains WHERE kind = 'project';
CREATE TEMP TABLE ch AS SELECT c.org_id, c.id AS chain_id, c.project_id, s.id AS source_id, row_number() OVER (ORDER BY c.id) AS n
  FROM journal_chains c JOIN prj p ON p.org_id = c.org_id AND p.id = c.project_id JOIN src s ON s.org_id = p.org_id AND s.n = p.n
 WHERE c.org_id = '0193f000-0000-7000-8000-00000000000a';
-- the changes, numbered in the order they happened (k); a claim's resource key names its source as a TypeID, its
-- branch and its first pattern, as claims.md's verified fields do
CREATE TEMP TABLE ev AS
SELECT row_number() OVER (ORDER BY tau, subject_id, version) AS k, * FROM (
  SELECT c.org_id, CASE WHEN v.n = c.version AND c.state NOT IN ('granted', 'waiting') THEN c.ended_at WHEN c.state = 'waiting' THEN c.queued_at ELSE c.granted_at END AS tau,
         v.n AS version, c.project_id, c.holder_member_id AS member_id, c.holder_session_id AS session_id, NULL::uuid AS item_id, 'claim' AS subject_type, c.id::text AS subject_id,
         CASE WHEN v.n < c.version OR c.state = 'granted' THEN 'claim.granted' WHEN c.state = 'waiting' THEN 'claim.queued' ELSE 'claim.' || c.state END AS type,
         jsonb_build_object('state', CASE WHEN v.n = c.version THEN c.state ELSE 'granted' END, 'mode', c.mode, 'lease_class', c.lease_class,
                            'holder_session', c.holder_session_id, 'holder_member', c.holder_member_id, 'fencing_token', c.fencing_token,
                            'resource_key', 'path:' || k.typeid || '@' || CASE WHEN c.branch_key = '**' THEN '**' ELSE c.branch_scope END || ':' || p.pattern,
                            'carried_by', c.carried_by_handoff_id, 'parked_from_handoff', c.parked_from_handoff_id,
                            'ended_reason', CASE WHEN v.n = c.version THEN c.ended_reason END, 'successor', c.successor_claim_id, 'version', v.n) AS after,
         c.source_id AS path_source, CASE WHEN p.is_literal THEN p.pattern WHEN p.prefix_key <> '' THEN p.prefix_key END AS path
    FROM claims c
    JOIN claim_patterns p ON p.org_id = c.org_id AND p.claim_id = c.id AND p.ord = 0
    JOIN (SELECT org_id, id, pg_temp.typeid('src', id) AS typeid FROM sources) k ON k.org_id = c.org_id AND k.id = c.source_id
    CROSS JOIN LATERAL generate_series(1, c.version) v(n)
  UNION ALL
  SELECT w.org_id, CASE WHEN v.n = 1 THEN w.created_at ELSE greatest(w.updated_at, w.created_at + interval '1 minute') END, v.n, w.project_id,
         w.assignee_member_id, NULL, w.id, 'item', w.id::text, CASE WHEN v.n = 1 THEN 'item.created' ELSE 'item.transitioned' END,
         jsonb_build_object('state', CASE WHEN v.n = w.version THEN w.state ELSE 'backlog' END, 'type', w.type, 'template', w.template_ref,
                            'bucket', w.bucket, 'priority', w.priority, 'assignee_member', w.assignee_member_id, 'assignee_team', w.assignee_team_id,
                            'assignee_agent', w.assignee_agent_id, 'parent', w.parent_id, 'lock_claim', NULL, 'version', v.n),
         NULL, NULL
    FROM work_items w CROSS JOIN LATERAL generate_series(1, w.version) v(n)
  UNION ALL
  SELECT h.org_id, CASE WHEN v.n = 1 THEN h.created_at ELSE h.decided_at END, v.n, h.project_id, h.sender_member_id, h.sender_session_id, NULL,
         'handoff', h.id::text, CASE WHEN v.n = 1 THEN 'handoff.proposed' ELSE 'handoff.' || h.state END,
         jsonb_build_object('state', CASE WHEN v.n = h.version THEN h.state ELSE 'proposed' END, 'sender_session', h.sender_session_id,
                            'receiver_member', h.receiver_member_id, 'receiver_team', h.receiver_team_id, 'accepting_session', h.accepting_session_id,
                            'claims', '[]'::jsonb, 'items', '[]'::jsonb,
                            'claims_parked_until', to_char(h.claims_parked_until AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'), 'version', v.n),
         NULL, NULL
    FROM handoffs h CROSS JOIN LATERAL generate_series(1, h.version) v(n)
  UNION ALL
  SELECT r.org_id, CASE WHEN v.n = 1 THEN r.started_at ELSE r.ended_at END, v.n, r.project_id, r.owner_member_id, r.session_id, r.item_id,
         'run', r.id::text, CASE WHEN v.n = 1 THEN 'run.started' ELSE 'run.ended' END,
         jsonb_build_object('state', CASE WHEN v.n = r.version THEN r.state ELSE 'running' END, 'owner', r.owner_member_id, 'session', r.session_id,
                            'playbook', r.playbook_ref, 'item', r.item_id, 'version', v.n),
         NULL, NULL
    FROM progress_runs r CROSS JOIN LATERAL generate_series(1, r.version) v(n)
) changes;
ANALYZE ev;
-- the entries' places: change k takes the k-th of the entries whose number is not a multiple of five
CREATE TEMP TABLE jslot AS
SELECT y.*, row_number() OVER (PARTITION BY y.chain_id ORDER BY y.g) AS seq FROM (
  SELECT x.g, x.t, e.k, coalesce(pe.org_id, pf.org_id) AS org_id, coalesce(pe.chain_id, pf.chain_id) AS chain_id,
         CASE WHEN e.k IS NULL THEN pf.project_id ELSE e.project_id END AS project_id, pf.source_id AS filler_source,
         ls.id AS filler_session, ls.member_id AS filler_member
    FROM (SELECT g, now() - interval '30 days' + g * interval '1036 ms' AS t FROM generate_series(1, 2500000) g) x
    LEFT JOIN ev e ON x.g % 5 <> 0 AND e.k = x.g - x.g / 5
    LEFT JOIN pch pe ON pe.org_id = e.org_id AND pe.project_id = e.project_id
    LEFT JOIN ch pf ON e.k IS NULL AND pf.n = 1 + x.g % 60
    JOIN live_s ls ON ls.n = 1 + x.g % 300) y;
ANALYZE jslot;
DO $$
DECLARE changes bigint := (SELECT count(*) FROM ev); placed bigint := (SELECT count(k) FROM jslot);
BEGIN
  IF placed <> changes THEN
    RAISE EXCEPTION 'the journal holds % of the data set''s % changes of state: give the changes more of its entries', placed, changes;
  END IF;
END $$;
INSERT INTO journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, project_id, trust, member_id, agent_id, device_id, session_id,
                             item_id, payload, prev_hash, hash, txn_id)
SELECT s.org_id, s.chain_id, s.seq, s.t, pg_temp.u7(s.t), coalesce(e.type, 'tool.recorded'), coalesce(e.subject_type, 'session'),
       coalesce(e.subject_id, s.filler_session::text), s.project_id, 'device_hook',
       CASE WHEN e.k IS NULL THEN s.filler_member ELSE e.member_id END, NULL, NULL, CASE WHEN e.k IS NULL THEN s.filler_session ELSE e.session_id END,
       e.item_id,
       CASE WHEN e.k IS NULL
            THEN jsonb_build_object('tool', 'Edit', 'paths', jsonb_build_array('src/m' || (s.seq % 40) || '/s' || (s.seq % 23) || '/f' || (s.seq % 5000) || '.py'),
                                    'outcome', 'ok', 'duration_ms', 20 + s.g % 400)
            ELSE jsonb_build_object('after', e.after) END,
       sha256(convert_to(s.chain_id::text || (s.seq - 1), 'UTF8')), sha256(convert_to(s.chain_id::text || s.seq, 'UTF8')), pg_temp.u7(s.t)
  FROM jslot s LEFT JOIN ev e ON e.k = s.k;
-- the file a tool ran on (edited), and a claim's file or folder (claimed)
INSERT INTO journal_paths (org_id, recorded_at, chain_id, seq, source_id, path, path_key, role)
SELECT s.org_id, s.t, s.chain_id, s.seq, coalesce(e.path_source, s.filler_source), f.path, f.path, CASE WHEN e.k IS NULL THEN 'edited' ELSE 'claimed' END
  FROM jslot s LEFT JOIN ev e ON e.k = s.k
  CROSS JOIN LATERAL (SELECT CASE WHEN e.k IS NULL THEN 'src/m' || (s.seq % 40) || '/s' || (s.seq % 23) || '/f' || (s.seq % 5000) || '.py' ELSE e.path END AS path) f
 WHERE f.path IS NOT NULL;
UPDATE journal_heads h SET seq = x.seq, hash = sha256(convert_to(h.chain_id::text || x.seq, 'UTF8'))
  FROM (SELECT chain_id, max(seq) seq FROM journal_entries GROUP BY chain_id) x WHERE x.chain_id = h.chain_id;
-- one writing transaction per entry, and one per minute of the year that wrote A's history (htxn), each committed
-- 20 ms after it began; positions in commit order (ADR 0036)
INSERT INTO journal_transactions (org_id, position, txn_id, committed_at)
SELECT org_id, row_number() OVER (ORDER BY committed_at, ord, txn_id), txn_id, committed_at FROM (
  SELECT org_id, txn_id, recorded_at + interval '20 milliseconds' AS committed_at, 1 AS ord FROM journal_entries WHERE txn_id IS NOT NULL
  UNION ALL
  SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.htxn(m), m + interval '20 milliseconds', 0
    FROM generate_series(pg_temp.hat(now() - interval '366 days'), pg_temp.hat(now()), interval '1 minute') m) t;
SELECT setval('baton.journal_position_seq', (SELECT max(position) FROM journal_transactions));
-- a server's next fencing token comes after every token of the data set (claims_fencing_uq)
SELECT setval('baton.fencing_token_seq', (SELECT max(fencing_token) FROM claims));
DROP TABLE jslot, ev;
RESET session_replication_role;

DO $$
DECLARE t record;
BEGIN
  FOR t IN SELECT c.relname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
             JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'baton' AND a.attname = 'sys_from_txn' AND NOT a.attisdropped AND a.atthasdef
              AND c.relkind IN ('r', 'p') AND c.relname NOT LIKE '%\_history' AND c.relname !~ '_y[0-9]{4}m[0-9]{2}$'
  LOOP
    EXECUTE format('ALTER TABLE baton.%I ALTER COLUMN sys_from_txn DROP DEFAULT, ALTER COLUMN sys_from_at DROP DEFAULT',
                   t.relname);
  END LOOP;
END $$;
