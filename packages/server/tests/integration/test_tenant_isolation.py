# ruff: noqa: E501, S608
# The seed is one SQL statement per line.
# The SQL names tables and roles from the catalog or the test itself, never from input.
"""Row-level security on every tenant table, proven with rows in each of them.

The seed writes at least one row into every tenant table for two organizations, as baton_app with the organization
set (so the grants, checks and foreign keys of each table are exercised too). Then each table is read as the
runtime and the read-only role: with the setting unset or empty no row is visible, with an organization set only its
own rows are, and no row can be written into another organization.
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import pytest

SEED = r"""
DO $seed$
DECLARE
  o uuid := current_setting('baton.org_id')::uuid;
  tag text := left(replace(o::text, '-', ''), 12);
  zero bytea := '\x0000000000000000000000000000000000000000000000000000000000000000'::bytea;
  team uuid := gen_random_uuid(); m1 uuid := gen_random_uuid(); sa uuid := gen_random_uuid();
  agent uuid := gen_random_uuid(); agent_sa uuid := gen_random_uuid(); renv uuid := gen_random_uuid();
  device uuid := gen_random_uuid(); deleg uuid := gen_random_uuid(); token uuid := gen_random_uuid();
  t1 uuid := gen_random_uuid(); src uuid := gen_random_uuid(); prj uuid := gen_random_uuid();
  ini uuid := gen_random_uuid(); chain uuid := gen_random_uuid(); wi uuid := gen_random_uuid();
  wi2 uuid := gen_random_uuid(); lbl uuid := gen_random_uuid(); cmt uuid := gen_random_uuid();
  pl uuid := gen_random_uuid(); sess uuid := gen_random_uuid(); lane uuid := gen_random_uuid();
  act uuid := gen_random_uuid(); run uuid := gen_random_uuid(); step uuid := gen_random_uuid();
  step2 uuid := gen_random_uuid(); clm uuid := gen_random_uuid(); res uuid := gen_random_uuid();
  h uuid := gen_random_uuid(); req uuid := gen_random_uuid(); les uuid := gen_random_uuid();
  imp uuid := gen_random_uuid(); entry_hash bytea := sha256(convert_to(o::text || 'entry', 'UTF8'));
  chk uuid := gen_random_uuid(); cit uuid := gen_random_uuid(); fnd uuid := gen_random_uuid();
  corpus uuid := gen_random_uuid(); idp uuid := gen_random_uuid(); ident uuid := gen_random_uuid();
BEGIN
  INSERT INTO organizations (id, slug, name, default_team_id) VALUES (o, 'seed-' || tag, 'Seed', team);
  INSERT INTO teams (org_id, id, name) VALUES (o, team, 'Core');
  INSERT INTO members (org_id, id, kind, status, display_name, email) VALUES (o, m1, 'person', 'active', 'Ana', tag || '@seed.test');
  INSERT INTO team_members (org_id, team_id, member_id, role) VALUES (o, team, m1, 'lead');
  INSERT INTO invitations (org_id, id, email, invited_by, expires_at) VALUES (o, gen_random_uuid(), 'new@seed.test', m1, now() + interval '7 days');
  INSERT INTO service_accounts (org_id, id, name, created_by) VALUES (o, sa, 'ci', m1);
  INSERT INTO agents (org_id, id, member_id, host_kind) VALUES (o, agent, m1, 'claude-code');
  INSERT INTO agents (org_id, id, service_account_id, host_kind) VALUES (o, agent_sa, sa, 'direct');
  INSERT INTO runner_environments (org_id, id, platform, name, issuer, audience, jwks_uri, environment_claim, environment_value, created_by_member_id)
    VALUES (o, renv, 'codex-cloud', 'cloud', 'https://issuer.test', 'baton', 'https://issuer.test/jwks', 'env', 'prod', m1);
  INSERT INTO runner_member_subjects (org_id, environment_id, subject, member_id) VALUES (o, renv, 'subject-1', m1);
  INSERT INTO runner_token_uses (org_id, environment_id, jti_hash, used_until) VALUES (o, renv, sha256('jti'::bytea), now() + interval '1 hour');
  INSERT INTO devices (org_id, id, member_id, kind, name, platform) VALUES (o, device, m1, 'local', 'laptop', 'macos');
  INSERT INTO connector_revocations (org_id, member_id, mcp_client_id, not_before) VALUES (o, m1, 'client-1', now());
  INSERT INTO delegations (org_id, id, member_id, service_account_id, scopes, project_ids, expires_at)
    VALUES (o, deleg, m1, sa, ARRAY['claims:read'], ARRAY[gen_random_uuid()], now() + interval '1 day');
  INSERT INTO tokens (org_id, id, kind, token_hash, subject_member_id, actor_agent_id, device_id, scopes, family_id, expires_at)
    VALUES (o, token, 'device', sha256(convert_to(o::text || 'token', 'UTF8')), m1, agent, device, ARRAY['claims:write'], token, now() + interval '1 day');
  INSERT INTO console_sessions (org_id, id, session_hash, csrf_hash, member_id, baton_session_id, expires_at, idle_expires_at, auth_time)
    VALUES (o, gen_random_uuid(), sha256(convert_to(o::text || 'console', 'UTF8')), sha256(convert_to(o::text || 'csrf', 'UTF8')), m1, sess,
            now() + interval '12 hours', now() + interval '8 hours', now());
  INSERT INTO texts (org_id, id, field, author_member_id, body, salt, commitment)
    VALUES (o, t1, 'note', m1, 'seed text', substring(sha256('salt'::bytea) FROM 1 FOR 16), sha256('commitment'::bytea));
  INSERT INTO identity_providers (org_id, id, kind, name, issuer, client_id, secret_ciphertext, secret_nonce, secret_key_id, secret_last4, secret_set_at, groups_from, created_by_member_id)
    VALUES (o, idp, 'oidc', 'Company sign-in', 'https://login.' || tag || '.test', 'baton', '\x00'::bytea, substring(zero FROM 1 FOR 12), 'k1', 'wxyz', now(), 'none', m1);
  INSERT INTO identity_provider_tests (org_id, id, provider_id, of_settings, provider_version, started_by_member_id) VALUES (o, gen_random_uuid(), idp, 'live', 1, m1);
  INSERT INTO identity_group_mappings (org_id, id, provider_id, group_value, team_id, team_role) VALUES (o, gen_random_uuid(), idp, 'research', team, 'member');
  INSERT INTO verified_domains (org_id, id, domain, challenge) VALUES (o, gen_random_uuid(), tag || '.seed.test', repeat('c', 43));
  INSERT INTO member_identities (org_id, id, member_id, issuer, subject, subject_hash, linked_via) VALUES (o, ident, m1, 'https://sign-in.seed.test', tag, sha256(convert_to(tag, 'UTF8')), 'sign_in');
  INSERT INTO identity_links (org_id, id, member_id, provider_id, created_by_member_id, reason_text_id, expires_at, state, used_at, identity_id)
    VALUES (o, gen_random_uuid(), m1, idp, m1, t1, now() + interval '7 days', 'used', now(), ident);
  INSERT INTO break_glass_admins (org_id, member_id) VALUES (o, m1);
  INSERT INTO sign_in_refusal_counts (org_id, hour, reason, provider_id, count) VALUES (o, date_trunc('hour', now(), 'UTC'), 'signature', idp, 3), (o, date_trunc('hour', now(), 'UTC'), 'not_a_member', NULL, 1);
  INSERT INTO sign_in_notices_sent (org_id, kind, member_id, provider_id, day) VALUES (o, 'email_of_member', m1, idp, current_date);

  INSERT INTO sources (org_id, id, kind, normalized_url, display_url) VALUES (o, src, 'git', 'github.com/seed/' || tag, 'https://github.com/seed/' || tag);
  INSERT INTO projects (org_id, id, key, name, team_id) VALUES (o, prj, 'seed-' || tag || '/repo', 'Repo', team);
  INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range) VALUES (o, gen_random_uuid(), prj, src, '', '(,)');
  INSERT INTO project_grants (org_id, project_id, member_id, role, granted_by) VALUES (o, prj, m1, 'maintainer', m1);
  INSERT INTO note_sections (org_id, project_id, section, text_id) VALUES (o, prj, 'purpose', t1);
  INSERT INTO initiatives (org_id, id, slug, name) VALUES (o, ini, 'seed-' || tag, 'Initiative');
  INSERT INTO initiative_projects (org_id, initiative_id, project_id) VALUES (o, ini, prj);
  INSERT INTO initiative_contracts (org_id, id, initiative_id, kind, name, version_label, owner_project_id) VALUES (o, gen_random_uuid(), ini, 'api', 'API', 'v1', prj);
  INSERT INTO initiative_risks (org_id, id, initiative_id, title, likelihood, impact) VALUES (o, gen_random_uuid(), ini, 'Risk', 'low', 'low');
  INSERT INTO policies (org_id, id, project_id, version, document, reason_text_id, created_by_member_id) VALUES (o, gen_random_uuid(), prj, 1, '{}', t1, m1);
  INSERT INTO delivery_policies (org_id, id, project_id, version, document, reason_text_id) VALUES (o, gen_random_uuid(), prj, 1, '{}', t1);

  INSERT INTO journal_chains (org_id, id, kind) VALUES (o, chain, 'organization');
  INSERT INTO journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, trust, payload, prev_hash, hash)
    VALUES (o, chain, 1, now(), gen_random_uuid(), 'seed.created', 'organization', o::text, 'system', '{}', zero, entry_hash);
  INSERT INTO journal_paths (org_id, recorded_at, chain_id, seq, source_id, path, path_key, role) VALUES (o, now(), chain, 1, src, 'a.txt', 'a.txt', 'edited');
  INSERT INTO journal_checkpoints (org_id, id, chain_id, reason, first_seq, last_seq, last_hash, first_prev_hash, body, digest)
    VALUES (o, gen_random_uuid(), chain, 'hourly', 1, 1, entry_hash, zero, '{}', sha256('digest'::bytea));

  INSERT INTO work_items (org_id, id, human_id, type, project_id, title, state) VALUES (o, wi, 'T-' || left(md5(wi::text), 12), 'task', prj, 'Item', 'ready');
  INSERT INTO work_items (org_id, id, human_id, type, project_id, title, state) VALUES (o, wi2, 'T-' || left(md5(wi2::text), 12), 'task', prj, 'Item 2', 'ready');
  INSERT INTO work_item_dependencies (org_id, blocker_id, blocked_id) VALUES (o, wi, wi2);
  INSERT INTO labels (org_id, id, name) VALUES (o, lbl, 'backend');
  INSERT INTO work_item_labels (org_id, item_id, label_id) VALUES (o, wi, lbl);
  INSERT INTO comments (org_id, id, item_id, author_member_id, text_id) VALUES (o, cmt, wi, m1, t1);
  INSERT INTO mentions (org_id, id, source_type, source_id, member_id) VALUES (o, gen_random_uuid(), 'comment', cmt, m1);
  INSERT INTO watchers (org_id, item_id, member_id) VALUES (o, wi, m1);
  INSERT INTO plans (org_id, id, human_id, kind, project_id, title, state, body_sha256) VALUES (o, pl, 'P-' || left(md5(pl::text), 12), 'plan', prj, 'Plan', 'draft', sha256('plan'::bytea));
  INSERT INTO plan_revisions (org_id, plan_id, version, body_text_id, body_sha256, body_changed, reason_text_id) VALUES (o, pl, 1, t1, sha256('plan'::bytea), true, t1);
  INSERT INTO plan_anchors (org_id, plan_id, anchor, first_version) VALUES (o, pl, 'R1', 1);

  INSERT INTO sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, liveness, trust, lease_end)
    VALUES (o, sess, m1, agent, device, prj, src, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes');
  INSERT INTO lanes (org_id, id, session_id, label) VALUES (o, lane, sess, 'main');
  INSERT INTO status_blocks (org_id, id, session_id, project_id, text_id) VALUES (o, gen_random_uuid(), sess, prj, t1);
  INSERT INTO session_log_lines (org_id, id, project_id, session_id, outcome_text_id, at) VALUES (o, gen_random_uuid(), prj, sess, t1, now());
  INSERT INTO activities (org_id, id, session_id, item_id, title) VALUES (o, act, sess, wi, 'Work');
  INSERT INTO progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id) VALUES (o, run, sess, m1, prj, t1);
  INSERT INTO run_steps (org_id, id, run_id, number, name) VALUES (o, step, run, 1, 'one'), (o, step2, run, 2, 'two');
  INSERT INTO step_dependencies (org_id, step_id, depends_on) VALUES (o, step2, step);
  INSERT INTO decisions (org_id, id, run_id, project_id, question_text_id, options, recommended, mode)
    VALUES (o, gen_random_uuid(), run, prj, t1, '[{"letter": "A"}, {"letter": "B"}]', 'A', 'auto');
  INSERT INTO run_messages (org_id, id, run_id, kind, text_id) VALUES (o, gen_random_uuid(), run, 'question', t1);
  INSERT INTO client_events (org_id, session_id, client_seq, kind) VALUES (o, sess, 1, 'edit.done');

  INSERT INTO claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id, holder_member_id, mode, state,
                      source_id, created_via, fencing_token, granted_at, hold_until)
    VALUES (o, clm, 'path', 'path:' || src, hashtextextended('baton:claim-scope:' || o::text || ':path:' || src::text, 0), prj, 'session',
            sess, m1, 'exclusive', 'granted', src, 'hook', nextval('fencing_token_seq'), now(), now() + interval '8 hours');
  INSERT INTO claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, is_literal) VALUES (o, clm, 0, src, 'src/**', 'src/**', 'src', false);

  INSERT INTO results (org_id, id, kind, natural_key, source, project_id, details) VALUES (o, res, 'commit', 'commit:' || src || ':abc', 'observed', prj, '{}');
  INSERT INTO checks (org_id, id, result_id, command_safe, outcome) VALUES (o, chk, res, 'pytest', 'passed');
  INSERT INTO results (org_id, id, kind, natural_key, source, project_id, details) VALUES (o, fnd, 'finding', 'finding:' || fnd, 'reported', prj, '{}');
  INSERT INTO findings (org_id, result_id, statement_text_id, confidence, project_id) VALUES (o, fnd, t1, 'high', prj);
  INSERT INTO citations (org_id, id, finding_result_id, ordinal, target_uri, target_key, client_retrieved_at, quote_sha256)
    VALUES (o, cit, fnd, 1, 'https://example.org/report', 'example.org/report', now(), sha256('quote'::bytea));
  INSERT INTO check_citation_outcomes (org_id, check_id, citation_id, outcome) VALUES (o, chk, cit, 'unchanged');
  INSERT INTO run_step_checkpoints (org_id, id, run_id, step_id, cause, note_text_id, session_id) VALUES (o, gen_random_uuid(), run, step, 'resume_note', t1, sess);
  INSERT INTO schema_documents (org_id, ref, namespace, kind, name, version, title, document, digest)
    VALUES (o, 'baton:item-type/research@1', 'baton', 'item-type', 'research', 1, 'Research', '{}', sha256('{}'::bytea));
  INSERT INTO item_types (org_id, key, name, prefix, built_in, template_ref) VALUES (o, 'research', 'Research', 'RS', true, 'baton:item-type/research@1');
  INSERT INTO sources (org_id, id, kind, normalized_url, display_url, corpus_version) VALUES (o, corpus, 'corpus', 'urn:baton:corpus:' || tag, 'Corpus', 1);
  INSERT INTO corpus_entries (org_id, id, source_id, uri, title, client_retrieved_at, added_in_version, added_by_member_id)
    VALUES (o, gen_random_uuid(), corpus, 'https://example.org/paper', 'Paper', now(), 1, m1);
  INSERT INTO document_aliases (org_id, id, source_id, uri_key, provider_id, reported_by_member_id)
    VALUES (o, gen_random_uuid(), src, 'sharepoint.example/report.docx', 'sharepoint:01ABC', m1);
  INSERT INTO agent_capabilities (org_id, agent_id, capability) VALUES (o, agent, 'research');
  INSERT INTO member_capabilities (org_id, member_id, capability) VALUES (o, m1, 'research');
  INSERT INTO member_away_periods (org_id, id, member_id, starts_on, ends_on, note_text_id) VALUES (o, gen_random_uuid(), m1, current_date, current_date + 3, t1);
  INSERT INTO milestones (org_id, id, project_id, name, due_date) VALUES (o, gen_random_uuid(), prj, 'Beta', current_date + 30);
  INSERT INTO work_item_roles (org_id, item_id, role, member_id, created_by_member_id) VALUES (o, wi, 'consulted', m1, m1);
  INSERT INTO board_wip_limits (org_id, project_id, state, column_limit) VALUES (o, prj, 'in_progress', 3);
  INSERT INTO run_step_roles (org_id, step_id, role, team_id, created_by_member_id) VALUES (o, step, 'informed', team, m1);
  INSERT INTO person_confirmations (org_id, id, member_id, device_id, operation, method, path, query_sha256, body_sha256,
                                    summary_text_id, expires_at)
    VALUES (o, gen_random_uuid(), m1, device, 'putBoardLimits', 'PUT', '/v1/projects/' || prj || '/board/limits',
            sha256(''::bytea), sha256('{}'::bytea), t1, now() + interval '5 minutes');
  INSERT INTO watch_client_events (org_id, device_id, client_seq) VALUES (o, device, 1);
  INSERT INTO replay_counts (org_id, device_id, day, events) VALUES (o, device, current_date, 1);
  INSERT INTO initiative_sections (org_id, initiative_id, section, text_id) VALUES (o, ini, 'links', t1);
  INSERT INTO approvals (org_id, id, target_kind, target_id, verdict, approver_member_id) VALUES (o, gen_random_uuid(), 'result', res, 'approved', m1);
  INSERT INTO trace_edges (org_id, id, from_type, from_id, relation, to_type, to_id, entry_id)
    VALUES (o, gen_random_uuid(), 'result', res::text, 'wasGeneratedBy', 'activity', act::text, gen_random_uuid());
  INSERT INTO active_intervals (org_id, id, session_id, agent_id, period, last_event_at)
    VALUES (o, gen_random_uuid(), sess, agent, tstzrange(now() - interval '1 hour', now()), now());
  INSERT INTO activity_retention_floors (org_id, cutoff) VALUES (o, now() - interval '13 months');
  INSERT INTO pushed_commits (org_id, source_id, sha, project_id, branch, pushed_by)
    VALUES (o, src, repeat('a', 40), prj, 'main', '{}');

  INSERT INTO handoffs (org_id, id, sender_kind, sender_session_id, sender_member_id, receiver_kind, receiver_member_id, context, expires_at)
    VALUES (o, h, 'session', sess, m1, 'member', m1, '{}', now() + interval '1 day');
  INSERT INTO handoff_items (org_id, handoff_id, kind, ref_id) VALUES (o, h, 'claim', clm);
  INSERT INTO requests (org_id, id, kind, from_member_id, to_member_id, text_id, due_at) VALUES (o, req, 'question', m1, m1, t1, now() + interval '1 day');
  INSERT INTO inbox_items (org_id, id, member_id, kind, ref_type, ref_id, summary) VALUES (o, gen_random_uuid(), m1, 'request', 'request', req::text, 'question');

  INSERT INTO lessons (org_id, id, human_id, scope_kind, title, kind, severity, first_seen, last_seen, recorded_trust)
    VALUES (o, les, 'L-' || left(md5(les::text), 12), 'global', 'Lesson', 'pitfall', 'low', current_date, current_date, 'console');
  INSERT INTO lesson_recall_marks (org_id, session_id, lesson_id, last_at) VALUES (o, sess, les, now());

  INSERT INTO live_events (id, org_id, audience, type, event) VALUES (nextval('live_event_seq'), o, 'org:', 'seed', '{}');
  INSERT INTO session_notices (org_id, id, session_id, kind, payload) VALUES (o, gen_random_uuid(), sess, 'message', '{}');
  INSERT INTO idempotency_keys (org_id, principal_id, key, method, route, body_sha256) VALUES (o, token, 'k1', 'POST', '/v1/claims', sha256('body'::bytea));

  INSERT INTO search_documents (org_id, kind, record_id, project_id, title) VALUES (o, 'item', wi, prj, 'Seed item');

  INSERT INTO imports (org_id, id, source_system, source_ref, dry_run, started_by_member_id) VALUES (o, imp, 'devkit', 'fingerprint', false, m1);
  INSERT INTO import_records (org_id, source_system, source_id, source_version, record_kind, target_id, import_id, content_sha256)
    VALUES (o, 'devkit', 'T-1', 1, 'item', wi, imp, sha256('content'::bytea));
  INSERT INTO data_requests (org_id, id, kind, member_id, requested_by_member_id, due_at) VALUES (o, gen_random_uuid(), 'export', m1, m1, now() + interval '30 days');
  -- only the history retention writes its mark: a batch that finds nothing past the cutoff still makes it
  PERFORM baton_history_apply_retention(o, 1);
END
$seed$;
"""

ROLES = ("baton_app", "baton_readonly")


async def seed(baton: Any) -> uuid.UUID:
    org = uuid.uuid4()
    async with baton.transaction("baton_app", org) as connection:
        await connection.execute(SEED)
    return org


async def seed_two(baton: Any) -> tuple[uuid.UUID, uuid.UUID, list[str]]:
    """Two seeded organizations and every tenant table but the history tables, which only triggers write
    (test_time_travel proves their isolation with versions of each organization's rows)."""
    first, second = await seed(baton), await seed(baton)
    async with baton.connect() as connection:
        rows = await connection.fetch(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'baton' AND c.relkind IN ('r', 'p') AND NOT c.relispartition AND c.relrowsecurity "
            "AND c.relname NOT LIKE '%\\_history' ORDER BY 1"
        )
    return first, second, [row["relname"] for row in rows]


@pytest.fixture(scope="module")
def seeded(baton: Any) -> tuple[uuid.UUID, uuid.UUID, list[str]]:
    return baton.run(seed_two(baton))


def key(table: str) -> str:
    return "id" if table == "organizations" else "org_id"


async def test_the_seed_puts_rows_of_both_organizations_in_every_tenant_table(baton: Any, seeded: Any) -> None:
    first, second, tables = seeded
    assert len(tables) >= 73
    async with baton.connect() as connection:  # the superuser bypasses the policy
        for table in tables:
            counts = await connection.fetchrow(
                f"SELECT count(*) FILTER (WHERE {key(table)} = $1) AS a, count(*) FILTER (WHERE {key(table)} = $2) AS b "
                f"FROM baton.{table}",
                first,
                second,
            )
            assert counts["a"] >= 1, f"the seed misses {table}"
            assert counts["b"] >= 1, f"the seed misses {table}"


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("setting", [None, ""])
async def test_nothing_is_visible_without_an_organization(baton: Any, seeded: Any, role: str, setting: Any) -> None:
    _, _, tables = seeded
    async with baton.connect(role) as connection, connection.transaction():
        if setting is not None:
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", setting)
        for table in tables:
            assert await connection.fetchval(f"SELECT count(*) FROM baton.{table}") == 0, table


@pytest.mark.parametrize("role", ROLES)
async def test_an_organization_sees_only_its_own_rows(baton: Any, seeded: Any, role: str) -> None:
    first, second, tables = seeded
    async with baton.transaction(role, first) as connection:
        for table in tables:
            counts = await connection.fetchrow(
                f"SELECT count(*) AS visible, count(*) FILTER (WHERE {key(table)} <> $1) AS foreign_rows "
                f"FROM baton.{table}",
                first,
            )
            assert counts["visible"] >= 1, table
            assert counts["foreign_rows"] == 0, table
        hidden = await connection.fetchval("SELECT count(*) FROM baton.members WHERE org_id = $1", second)
        assert hidden == 0


async def test_rows_cannot_be_written_into_another_organization(baton: Any, seeded: Any) -> None:
    first, second, _ = seeded
    async with baton.transaction("baton_app", first) as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security"):
            await connection.execute(
                "INSERT INTO baton.labels (org_id, id, name) VALUES ($1, $2, 'intruder')", second, uuid.uuid4()
            )
    async with baton.transaction("baton_app", first) as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security"):
            await connection.execute("UPDATE baton.labels SET org_id = $1 WHERE org_id = $2", second, first)


async def test_a_lookup_function_reads_no_other_table(baton: Any, seeded: Any) -> None:
    """baton_resolver reads only the tables it was given a policy on; everything else stays hidden from it."""
    assert seeded
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_resolver")
        assert await connection.fetchval("SELECT count(*) FROM baton.tokens") >= 2
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.fetchval("SELECT count(*) FROM baton.texts")
