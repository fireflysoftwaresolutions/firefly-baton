-- The data set of NFR-6's v1 scale, for the plan checks of test_query_plans.py (data-model.md, "Hot queries and their
-- indexes"). Loaded by the superuser with triggers off, as a bulk restore is; foreign keys are not checked here, the
-- schema tests check them. One large organization (A) and a small second one (B).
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

-- organizations
INSERT INTO organizations (id, slug, name) VALUES
  ('0193f000-0000-7000-8000-00000000000a', 'acme', 'Acme'), ('0193f000-0000-7000-8000-00000000000b', 'other', 'Other');

-- teams, members (200 + 5), agents, devices
CREATE TEMP TABLE orgs AS SELECT * FROM (VALUES ('0193f000-0000-7000-8000-00000000000a'::uuid, 200, 60), ('0193f000-0000-7000-8000-00000000000b'::uuid, 5, 2)) v(org_id, n_members, n_projects);
INSERT INTO teams (org_id, id, name) SELECT o.org_id, pg_temp.u7(now() - interval '400 days'), 'team ' || g FROM orgs o, generate_series(1, 10) g;
INSERT INTO members (org_id, id, kind, status, display_name, email, created_at)
SELECT o.org_id, pg_temp.u7(now() - interval '400 days' + g * interval '1 hour'), 'person', 'active', 'Member ' || g, 'm' || g || '@' || o.org_id || '.test', now() - interval '400 days'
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
                      started_at, last_heartbeat_at, last_activity_at, lease_end, ended_at, end_reason)
SELECT m.org_id, pg_temp.u7(now() - interval '1 hour'), m.id, a.id, d.id, p.id, s.id, 'claude-code', 'h' || g, 'heartbeat', 'device_hook', 'main',
       CASE WHEN g % 10 = 0 THEN 'idle' ELSE 'active' END, now() - interval '1 hour', now() - (g % 30) * interval '1 second', now(),
       now() + interval '10 minutes', NULL, NULL
  FROM generate_series(1, 300) g
  JOIN m ON m.org_id = '0193f000-0000-7000-8000-00000000000a' AND m.n = 1 + (g % 200)
  JOIN LATERAL (SELECT id FROM agents a WHERE a.org_id = m.org_id AND a.member_id = m.id LIMIT 1) a ON true
  JOIN LATERAL (SELECT id FROM devices d WHERE d.org_id = m.org_id AND d.member_id = m.id LIMIT 1) d ON true
  JOIN prj p ON p.org_id = m.org_id AND p.n = 1 + (g % 60)
  JOIN src s ON s.org_id = m.org_id AND s.n = p.n;
INSERT INTO sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, host_session_id, liveness, trust, branch, state,
                      started_at, last_heartbeat_at, last_activity_at, lease_end, ended_at, end_reason)
SELECT m.org_id, pg_temp.u7(t), m.id, a.id, d.id, p.id, s.id, 'claude-code', 'e' || g, 'heartbeat', 'device_hook', 'main', 'ended',
       t, t + interval '2 hours', t + interval '2 hours', t + interval '2 hours', t + interval '2 hours', 'host_end'
  FROM (SELECT g, now() - interval '365 days' + g * interval '262 seconds' AS t FROM generate_series(1, 120000) g) x
  JOIN m ON m.org_id = '0193f000-0000-7000-8000-00000000000a' AND m.n = 1 + (g % 200)
  JOIN LATERAL (SELECT id FROM agents a WHERE a.org_id = m.org_id AND a.member_id = m.id LIMIT 1) a ON true
  JOIN LATERAL (SELECT id FROM devices d WHERE d.org_id = m.org_id AND d.member_id = m.id LIMIT 1) d ON true
  JOIN prj p ON p.org_id = m.org_id AND p.n = 1 + (g % 60)
  JOIN src s ON s.org_id = m.org_id AND s.n = p.n;
-- org B: 3 live sessions
INSERT INTO sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, liveness, trust, state, lease_end)
SELECT m.org_id, pg_temp.u7(now()), m.id, (SELECT id FROM agents a WHERE a.member_id = m.id LIMIT 1), (SELECT id FROM devices d WHERE d.member_id = m.id LIMIT 1),
       (SELECT id FROM prj WHERE prj.org_id = m.org_id AND n = 1), (SELECT id FROM src WHERE src.org_id = m.org_id AND n = 1), 'codex', 'heartbeat', 'device_hook', 'active', now() + interval '10 minutes'
  FROM m WHERE m.org_id = '0193f000-0000-7000-8000-00000000000b' AND m.n <= 3;
CREATE TEMP TABLE live_s AS SELECT org_id, id, member_id, project_id, source_id, row_number() OVER (ORDER BY id) AS n
  FROM sessions WHERE state <> 'ended' AND org_id = '0193f000-0000-7000-8000-00000000000a';

-- work items: 200,000 in A (70 % closed)
INSERT INTO work_items (org_id, id, human_id, type, project_id, title, state, bucket, priority, assignee_member_id, closed_at, created_at, updated_at)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(now() - interval '700 days' + g * interval '300 seconds'),
       'T-' || lpad(to_hex(g), 12, '0'), 'task', p.id, 'Item ' || g || ' ' || (ARRAY['refund', 'export', 'login', 'billing', 'search', 'cache'])[1 + g % 6],
       CASE WHEN g % 10 < 7 THEN 'done' ELSE (ARRAY['backlog', 'ready', 'in_progress', 'blocked', 'in_review'])[1 + g % 5] END,
       (ARRAY['now', 'next', 'later'])[1 + g % 3], (ARRAY['high', 'normal', 'low'])[1 + g % 3], m.id,
       CASE WHEN g % 10 < 7 THEN now() - interval '1 day' END, now() - interval '700 days' + g * interval '300 seconds', now() - (g % 1000) * interval '1 hour'
  FROM generate_series(1, 200000) g
  JOIN prj p ON p.org_id = '0193f000-0000-7000-8000-00000000000a' AND p.n = 1 + (g % 60)
  JOIN m ON m.org_id = '0193f000-0000-7000-8000-00000000000a' AND m.n = 1 + (g % 200);

-- live claims: 50,000 in A. One monorepo source (project 1) holds 20,000; the rest spread over 59 sources.
-- 90 % literal file claims, 9 % directory patterns, 1 % root-like patterns; 2 % waiting.
CREATE TEMP TABLE c_live AS
SELECT g, pg_temp.u7(now() - interval '2 hours' + g * interval '100 ms') AS id, s.id AS session_id, s.member_id,
       CASE WHEN g <= 20000 THEN 1 ELSE 2 + (g % 59) END AS src_n,
       CASE WHEN g % 100 = 0 THEN 'root' WHEN g % 100 < 10 THEN 'dir' ELSE 'file' END AS shape,
       'src/m' || (g % 40) || '/s' || (g % 23) || '/f' || g || '.py' AS file_path,
       'src/m' || (g % 40) || '/s' || (g % 23) AS dir_path,
       CASE WHEN g % 50 = 0 THEN 'waiting' ELSE 'granted' END AS state
  FROM generate_series(1, 50000) g JOIN live_s s ON s.n = 1 + (g % 300);
INSERT INTO claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id, holder_member_id, mode, state, source_id,
                    created_via, auto, fencing_token, requested_at, queued_at, wait_until, granted_at, hold_until)
SELECT '0193f000-0000-7000-8000-00000000000a', c.id, 'path', 'path:' || s.id, hashtextextended('baton:claim-scope:0193f000-0000-7000-8000-00000000000a:path:' || s.id, 0),
       p.id, 'session', c.session_id, c.member_id, CASE WHEN c.g % 7 = 0 THEN 'shared' ELSE 'exclusive' END, c.state, s.id, 'hook', true,
       CASE WHEN c.state = 'granted' THEN 1000000 + c.g END, now() - interval '1 hour',
       CASE WHEN c.state = 'waiting' THEN now() - interval '5 minutes' END, CASE WHEN c.state = 'waiting' THEN now() + interval '25 minutes' END,
       CASE WHEN c.state = 'granted' THEN now() - interval '1 hour' END, CASE WHEN c.state = 'granted' THEN now() + interval '7 hours' END
  FROM c_live c JOIN src s ON s.org_id = '0193f000-0000-7000-8000-00000000000a' AND s.n = c.src_n
  JOIN prj p ON p.org_id = s.org_id AND p.n = s.n;
INSERT INTO claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, is_literal, live)
SELECT '0193f000-0000-7000-8000-00000000000a', c.id, 0, s.id,
       CASE c.shape WHEN 'file' THEN c.file_path WHEN 'dir' THEN c.dir_path || '/**' ELSE '**/*.sql' END,
       CASE c.shape WHEN 'file' THEN c.file_path || '/**' WHEN 'dir' THEN c.dir_path || '/**' ELSE '**/*.sql/**' END,
       CASE c.shape WHEN 'file' THEN c.file_path WHEN 'dir' THEN c.dir_path ELSE '' END,
       c.shape = 'file', true
  FROM c_live c JOIN src s ON s.org_id = '0193f000-0000-7000-8000-00000000000a' AND s.n = c.src_n;
-- a second pattern on a third of the claims
INSERT INTO claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, is_literal, live)
SELECT '0193f000-0000-7000-8000-00000000000a', c.id, 1, s.id, c.file_path || '.bak', c.file_path || '.bak/**', c.file_path || '.bak', true, true
  FROM c_live c JOIN src s ON s.org_id = '0193f000-0000-7000-8000-00000000000a' AND s.n = c.src_n WHERE c.g % 3 = 0;

CREATE TEMP TABLE ended_s AS SELECT id, member_id, row_number() OVER (ORDER BY id) AS n FROM sessions
 WHERE state = 'ended' AND org_id = '0193f000-0000-7000-8000-00000000000a';
ANALYZE ended_s;
-- terminal claims of the last 30 days: 600,000 (patterns kept with live = false)
INSERT INTO claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id, holder_member_id, mode, state, source_id,
                    created_via, auto, fencing_token, requested_at, granted_at, hold_until, ended_at, ended_reason)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(t), 'path', 'path:' || s.id, hashtextextended('baton:claim-scope:0193f000-0000-7000-8000-00000000000a:path:' || s.id, 0),
       p.id, 'session', es.id, es.member_id, 'exclusive', (ARRAY['released', 'expired', 'denied'])[1 + g % 3], s.id, 'hook', true,
       g, t, t, t + interval '8 hours', t + interval '20 minutes', (ARRAY['released', 'lease', 'denied'])[1 + g % 3]
  FROM (SELECT g, now() - interval '30 days' + g * interval '4320 ms' AS t FROM generate_series(1, 600000) g) x
  JOIN src s ON s.org_id = '0193f000-0000-7000-8000-00000000000a' AND s.n = 1 + (g % 60)
  JOIN prj p ON p.org_id = s.org_id AND p.n = s.n
  JOIN ended_s es ON es.n = 1 + (g % 120000);
INSERT INTO claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, is_literal, live)
SELECT c.org_id, c.id, 0, c.source_id, 'src/m' || (abs(hashtext(c.id::text)) % 40) || '/x.py', 'src/m' || (abs(hashtext(c.id::text)) % 40) || '/x.py/**',
       'src/m' || (abs(hashtext(c.id::text)) % 40) || '/x.py', true, false
  FROM claims c WHERE c.state NOT IN ('granted', 'waiting');

-- handoffs, decisions, inbox, requests
INSERT INTO handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, receiver_member_id, state, context, expires_at, decided_at, created_at)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(now() - interval '365 days' + g * interval '1 hour'), p.id, 'member', m1.id, 'member', m2.id,
       CASE WHEN g % 50 = 0 THEN 'proposed' ELSE 'accepted' END, '{}', now() + interval '2 days', CASE WHEN g % 50 <> 0 THEN now() - interval '1 day' END,
       now() - interval '365 days' + g * interval '1 hour'
  FROM generate_series(1, 8000) g JOIN prj p ON p.org_id = '0193f000-0000-7000-8000-00000000000a' AND p.n = 1 + g % 60
  JOIN m m1 ON m1.org_id = p.org_id AND m1.n = 1 + g % 200 JOIN m m2 ON m2.org_id = p.org_id AND m2.n = 1 + (g * 7) % 200;
INSERT INTO texts (org_id, id, field, author_member_id, body, salt, commitment)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(now() - interval '365 days' + g * interval '25 minutes'), 'question', NULL, 'question ' || g, substring(uuid_send(gen_random_uuid()) FROM 1 FOR 16), sha256(convert_to('q' || g, 'UTF8'))
  FROM generate_series(1, 20000) g;
INSERT INTO decisions (org_id, id, project_id, question_text_id, options, recommended, mode, state, chosen, automatic, decided_at, created_at)
SELECT t.org_id, t.id, p.id, t.id, '[{"letter":"A"},{"letter":"B"}]', 'A', 'auto', 'taken', 'A', true, t.created_at, t.created_at
  FROM (SELECT org_id, id, created_at, row_number() OVER (ORDER BY id) n FROM texts WHERE field = 'question') t
  JOIN prj p ON p.org_id = t.org_id AND p.n = 1 + t.n % 60;
INSERT INTO inbox_items (org_id, id, member_id, kind, ref_type, ref_id, summary, created_at, done_at)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(now() - interval '365 days' + g * interval '157 seconds'), m.id, 'notice', 'claim', 'clm_' || g, 'summary ' || g,
       now() - interval '365 days' + g * interval '157 seconds', CASE WHEN g % 20 <> 0 THEN now() END
  FROM generate_series(1, 200000) g JOIN m ON m.org_id = '0193f000-0000-7000-8000-00000000000a' AND m.n = 1 + g % 200;

-- trace edges: 1,000,000 (item → result → session chains)
INSERT INTO trace_edges (org_id, id, from_type, from_id, relation, to_type, to_id, entry_id, created_at)
SELECT '0193f000-0000-7000-8000-00000000000a', pg_temp.u7(now() - interval '365 days' + g * interval '31 seconds'),
       (ARRAY['result', 'activity', 'item', 'session'])[1 + g % 4], 'n' || (g / 4), (ARRAY['wasGeneratedBy', 'used', 'baton:implements', 'wasAssociatedWith'])[1 + g % 4],
       (ARRAY['activity', 'item', 'plan', 'member'])[1 + g % 4], 'n' || (g / 4 + 1 + g % 3), gen_random_uuid(), now() - interval '365 days' + g * interval '31 seconds'
  FROM generate_series(1, 1000000) g;

-- progress runs (calibration)
INSERT INTO texts (org_id, id, field, body, salt, commitment)
SELECT '0193f000-0000-7000-8000-00000000000a', '0193f000-0000-7000-8000-0000000000e1', 'goal', 'goal', substring(uuid_send(gen_random_uuid()) FROM 1 FOR 16), sha256('goal');
INSERT INTO progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, kind_of_work, estimate_minutes, state, started_at, ended_at)
SELECT es.org_id, pg_temp.u7(es.started_at), es.id, es.member_id, es.project_id, '0193f000-0000-7000-8000-0000000000e1',
       (ARRAY['backend', 'database', 'frontend', 'docs'])[1 + (abs(hashtext(es.id::text)) % 4)], 60, 'done', es.started_at, es.ended_at
  FROM sessions es WHERE es.state = 'ended' AND abs(hashtext(es.id::text)) % 4 = 0;

-- search documents: 200,000 items plus 60 x 4 notes
INSERT INTO search_documents (org_id, kind, record_id, project_id, title, body, author_member_id, updated_at)
SELECT w.org_id, 'item', w.id, w.project_id, w.title, 'Context for ' || w.title || ' with words ' || md5(w.id::text) || ' añadir exportación ' || (w.human_id),
       w.assignee_member_id, w.updated_at
  FROM work_items w;

-- live events of the last two hours
INSERT INTO live_events (id, org_id, project_id, audience, type, event, created_at)
SELECT nextval('live_event_seq'), '0193f000-0000-7000-8000-00000000000a', p.id, 'project:' || p.id, 'claim.granted', '{}', now() - interval '2 hours' + g * interval '144 ms'
  FROM generate_series(1, 50000) g JOIN prj p ON p.org_id = '0193f000-0000-7000-8000-00000000000a' AND p.n = 1 + g % 60;

-- journal: one chain per project, one month of entries (2.5 million) and their paths
INSERT INTO journal_chains (org_id, id, kind, project_id) SELECT org_id, pg_temp.u7(now() - interval '390 days'), 'project', id FROM projects;
INSERT INTO journal_heads (org_id, chain_id) SELECT org_id, id FROM journal_chains;
SET session_replication_role = replica;
DO $$
DECLARE m date := date_trunc('month', now() - interval '1 month')::date; part text;
BEGIN
  FOREACH part IN ARRAY ARRAY['journal_entries', 'journal_paths'] LOOP
    EXECUTE format('CREATE TABLE IF NOT EXISTS baton.%I PARTITION OF baton.%I FOR VALUES FROM (%L) TO (%L)',
                   part || '_y' || to_char(m, 'YYYY') || 'm' || to_char(m, 'MM'), part, m, (m + interval '1 month')::date);
    EXECUTE format('ALTER TABLE baton.%I OWNER TO baton_owner', part || '_y' || to_char(m, 'YYYY') || 'm' || to_char(m, 'MM'));
  END LOOP;
END $$;
CREATE TEMP TABLE ch AS SELECT c.org_id, c.id AS chain_id, c.project_id, s.id AS source_id, row_number() OVER (ORDER BY c.id) AS n
  FROM journal_chains c JOIN prj p ON p.org_id = c.org_id AND p.id = c.project_id JOIN src s ON s.org_id = p.org_id AND s.n = p.n
 WHERE c.org_id = '0193f000-0000-7000-8000-00000000000a';
INSERT INTO journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, project_id, trust, member_id, agent_id, device_id, session_id,
                             item_id, payload, prev_hash, hash, txn_id)
SELECT ch.org_id, ch.chain_id, x.seq, x.t, pg_temp.u7(x.t), (ARRAY['claim.granted', 'claim.released', 'edit.done', 'item.transitioned'])[1 + x.g % 4],
       'claim', 'clm_' || x.g, ch.project_id, 'device_hook', ls.member_id, NULL, NULL, ls.id, NULL, '{"k":1}',
       sha256(convert_to(ch.chain_id::text || (x.seq - 1), 'UTF8')), sha256(convert_to(ch.chain_id::text || x.seq, 'UTF8')), pg_temp.u7(x.t)
  FROM (SELECT g, now() - interval '30 days' + g * interval '1036 ms' AS t, 1 + g % 60 AS chn, (g / 60) + 1 AS seq FROM generate_series(1, 2500000) g) x
  JOIN ch ON ch.n = x.chn
  JOIN live_s ls ON ls.n = 1 + x.g % 300;
INSERT INTO journal_paths (org_id, recorded_at, chain_id, seq, source_id, path, path_key, role)
SELECT e.org_id, e.recorded_at, e.chain_id, e.seq, ch.source_id, 'src/m' || (e.seq % 40) || '/s' || (e.seq % 23) || '/f' || (e.seq % 5000) || '.py',
       'src/m' || (e.seq % 40) || '/s' || (e.seq % 23) || '/f' || (e.seq % 5000) || '.py', 'edited'
  FROM journal_entries e JOIN ch ON ch.chain_id = e.chain_id;
UPDATE journal_heads h SET seq = x.seq, hash = sha256(convert_to(h.chain_id::text || x.seq, 'UTF8'))
  FROM (SELECT chain_id, max(seq) seq FROM journal_entries GROUP BY chain_id) x WHERE x.chain_id = h.chain_id;
-- one writing transaction per entry, committed 20 ms after it began, positions in commit order (ADR 0036)
INSERT INTO journal_transactions (org_id, position, txn_id, committed_at)
SELECT org_id, row_number() OVER (ORDER BY recorded_at, chain_id, seq), txn_id, recorded_at + interval '20 milliseconds'
  FROM journal_entries WHERE txn_id IS NOT NULL;
SELECT setval('baton.journal_position_seq', (SELECT max(position) FROM journal_transactions));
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
