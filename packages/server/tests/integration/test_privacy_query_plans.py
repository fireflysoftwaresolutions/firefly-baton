# ruff: noqa: E501
# The data set is SQL, written as data-model.md writes the tables.
"""The export's reads of a member's records and the erasure's statements stay index probes at the NFR-6 scale, as
``baton_app`` with the tenant policy on.

The NFR-6 data set (nfr6_data.sql) holds none of these tables' rows, so this one gives them that scale: one
organization of 200 people (NFR-6's) among 49 more of 100, with 3 identity links (2 in the others), 20 away periods,
2 runner subjects, 3 delegations, 5 capabilities, 2 connector watermarks, 2 data requests, 2 project grants of 5
versions each, 5 earlier versions of the member and 2 devices (one revoked) of 3 earlier names each per
person; 300 invitations per organization; the login attempts' cap of 1,000 rows; and in the large
organization 250,000 texts, 200,000 inbox items (NFR-6's) and 300,000 journal entries of this month, beside 100,000
of the others. The work that names people is there at NFR-6's scale where it has one: 200,000 work items, 8,000
handoffs, 20,000 decisions, 30,000 runs of 3 steps each; beside 100,000 item roles, watchers and comments, 30,000
step roles, 20,000 requests, 3,000 plans of 3 revisions, 6,000 lessons, 60 projects of 10 teams with their notes,
and 102,000 mentions (500 of each person); 20 journal entries about each person and 2 refused sign-ins.

Each statement is the one its adapter sends, prepared with typed parameters and explained as its generic plan (the
plan a prepared statement keeps whatever the member), then run once with Ana's values in a transaction that is
rolled back, with auto_explain logging the plans of the statements it runs inside (a security-definer function's):
none may scan a table or partition of more than 10,000 rows, and each must probe the index written for it.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import TextClause, text
from sqlalchemy.dialects.postgresql import asyncpg as asyncpg_dialect

from baton_protocol.ids import encode
from baton_server.identity.adapters.persistence.identity import (
    SqlConnectorRevocations,
    SqlInvitations,
    SqlMembers,
    SqlRunnerSubjects,
)
from baton_server.identity.adapters.persistence.sign_in import SqlIdentityLinks
from baton_server.privacy.adapters.persistence.sources import (
    CAPABILITIES,
    CoordinationRecords,
    DataRequestRecords,
    DeviceRecords,
    IdentityRecords,
    InboxRecords,
    NamedInWorkRecords,
    SignInRecords,
    TextRecords,
    TokenRecords,
)
from baton_server.privacy.adapters.persistence.sweep import (
    DEVICE_PSEUDONYMS,
    OTHERS,
    OTHERS_TEXTS,
    WORDED,
    SqlErasureSweep,
)
from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization
from packages.server.tests.integration.test_board_query_plans import walk

LARGE = 10_000
"""A table or partition with more rows than this is large: a sequential scan of it fails the check."""

DATA = r"""
DO $data$
DECLARE
  t record;
  nil uuid := '00000000-0000-0000-0000-000000000000';
  began timestamptz := now() - interval '90 days';
  month timestamptz := date_trunc('month', now());
BEGIN
  -- with the triggers off the history stamp does not run: tracked rows get a version that began long ago
  FOR t IN SELECT c.relname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
             JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'baton' AND a.attname = 'sys_from_txn' AND NOT a.attisdropped
              AND c.relkind IN ('r', 'p') AND c.relname NOT LIKE '%\_history' AND c.relname !~ '_y[0-9]{4}m[0-9]{2}$'
  LOOP
    EXECUTE format('ALTER TABLE baton.%I ALTER COLUMN sys_from_txn SET DEFAULT %L, ALTER COLUMN sys_from_at SET DEFAULT %L',
                   t.relname, nil, began);
  END LOOP;

  INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email)
  SELECT '@ORG@', md5('plan-member' || n)::uuid, 'person', 'active', 'member', 'Member ' || n, 'member' || n || '@plans.test'
    FROM generate_series(1, 199) n;
  INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email)
  SELECT md5('plan-org' || o)::uuid, md5('plan-person' || o || ':' || p)::uuid, 'person', 'active', 'member',
         'Person ' || p, 'person' || p || '@org' || o || '.test'
    FROM generate_series(1, 49) o, generate_series(1, 100) p;
  CREATE TEMP TABLE people ON COMMIT DROP AS
    SELECT '@ORG@'::uuid AS org_id, m.id AS member_id, row_number() OVER (ORDER BY m.id) AS n, true AS large
      FROM baton.members m WHERE m.org_id = '@ORG@'
    UNION ALL
    SELECT md5('plan-org' || o)::uuid, md5('plan-person' || o || ':' || p)::uuid, 1000 * o + p, false
      FROM generate_series(1, 49) o, generate_series(1, 100) p;

  INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment)
  SELECT '@ORG@', md5('plan-text' || g)::uuid, 'reason', '@ANA@', 'reason ' || g,
         substring(sha256(int8send(g)) FROM 1 FOR 16), sha256(int8send(g))
    FROM generate_series(1, 250000) g;

  INSERT INTO baton.identity_links (org_id, id, member_id, provider_id, state, created_by_member_id, reason_text_id,
                                    created_at, expires_at)
  SELECT p.org_id, gen_random_uuid(), p.member_id, md5('plan-provider' || p.org_id)::uuid, 'expired', p.member_id,
         CASE WHEN p.large THEN md5('plan-text' || (p.n * 3 + k))::uuid ELSE md5('plan-other-text')::uuid END,
         began + k * interval '1 day', began + k * interval '1 day' + interval '7 days'
    FROM people p CROSS JOIN LATERAL generate_series(1, CASE WHEN p.large THEN 3 ELSE 2 END) k;

  INSERT INTO baton.console_login_attempts (state_hash, nonce, code_verifier, purpose, org_id, login_hint, created_at)
  SELECT sha256(int8send(g)), repeat('n', 22), repeat('v', 43), 'sign_in',
         CASE WHEN g % 10 = 0 THEN '@ORG@'::uuid ELSE md5('plan-org' || (1 + g % 49))::uuid END,
         'member' || g || '@plans.test', now() - g * interval '300 ms'
    FROM generate_series(1, 1000) g;

  INSERT INTO baton.identity_provider_tests (org_id, id, provider_id, of_settings, provider_version, state,
                                             started_by_member_id, started_at, ended_at)
  SELECT p.org_id, gen_random_uuid(), md5('plan-provider' || p.org_id)::uuid, 'live', 1, 'passed', p.member_id,
         now() - interval '1 hour', now() - interval '50 minutes'
    FROM people p WHERE p.n % 10 = 0;

  INSERT INTO baton.member_away_periods (org_id, id, member_id, starts_on, ends_on, note_text_id, created_at)
  SELECT p.org_id, gen_random_uuid(), p.member_id, current_date + 7 * k, current_date + 7 * k + 2,
         CASE WHEN p.large THEN md5('plan-text' || (1000 + p.n * 20 + k))::uuid END, began + k * interval '1 day'
    FROM people p CROSS JOIN generate_series(1, 20) k;

  INSERT INTO baton.runner_environments (org_id, id, platform, name, issuer, audience, jwks_uri, environment_claim,
                                         environment_value, member_claim, created_by_member_id)
  SELECT DISTINCT p.org_id, md5('plan-environment' || p.org_id)::uuid, 'codex-cloud', 'Field research runners',
         'https://issuer.example/' || p.org_id, 'baton', 'https://issuer.example/jwks', 'env', 'research', 'sub',
         '@ANA@'::uuid
    FROM people p;
  INSERT INTO baton.runner_member_subjects (org_id, environment_id, subject, member_id)
  SELECT p.org_id, md5('plan-environment' || p.org_id)::uuid, 'workload-' || p.n || '-' || k, p.member_id
    FROM people p CROSS JOIN generate_series(1, 2) k;

  INSERT INTO baton.delegations (org_id, id, member_id, service_account_id, scopes, project_ids, expires_at, created_at)
  SELECT p.org_id, gen_random_uuid(), p.member_id, md5('plan-account' || p.org_id)::uuid, ARRAY['read'],
         ARRAY[md5('plan-project' || p.org_id)::uuid], now() + interval '1 day', now() - k * interval '1 day'
    FROM people p CROSS JOIN generate_series(1, 3) k;

  INSERT INTO baton.member_capabilities (org_id, member_id, capability)
  SELECT p.org_id, p.member_id, 'skill_' || k FROM people p CROSS JOIN generate_series(1, 5) k;

  INSERT INTO baton.connector_revocations (org_id, member_id, mcp_client_id, not_before)
  SELECT p.org_id, p.member_id, 'client-' || k, now() FROM people p CROSS JOIN generate_series(1, 2) k;

  INSERT INTO baton.invitations (org_id, id, email, invited_by, expires_at)
  SELECT o.org_id, gen_random_uuid(), 'invitee' || k || '@' || o.org_id || '.test', '@ANA@'::uuid, now() + interval '7 days'
    FROM (SELECT DISTINCT org_id FROM people) o CROSS JOIN generate_series(1, 300) k;

  INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, state, due_at, completed_at,
                                   refusal_text_id, created_at)
  SELECT p.org_id, md5('plan-request' || p.org_id || ':' || p.member_id || ':' || k)::uuid,
         CASE WHEN k = 1 THEN 'export' ELSE 'erasure' END, p.member_id, p.member_id,
         CASE WHEN k = 1 THEN 'completed' ELSE 'refused' END, began + interval '1 hour',
         CASE WHEN k = 1 THEN began + interval '10 minutes' END,
         CASE WHEN k = 2 AND p.large THEN md5('plan-text' || (6000 + p.n))::uuid END, began
    FROM people p CROSS JOIN generate_series(1, 2) k;

  INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, summary, created_at, reason_text_id)
  SELECT '@ORG@', gen_random_uuid(), p.member_id, 'notice', CASE WHEN g % 100 = 0 THEN 'data_request' ELSE 'work_item' END,
         'ref:' || g, 'A notice', began + g * interval '30 seconds',
         CASE WHEN g % 100 = 0 THEN md5('plan-text' || (7000 + g / 100))::uuid END
    FROM people p CROSS JOIN generate_series(1, 1000) g WHERE p.large;

  INSERT INTO baton.project_grants (org_id, project_id, member_id, role, granted_by, granted_at, reason_text_id)
  SELECT p.org_id, md5('plan-project' || p.org_id || ':' || k)::uuid, p.member_id, 'contributor', '@ANA@'::uuid, began,
         CASE WHEN p.large THEN md5('plan-text' || (10000 + p.n * 2 + k))::uuid END
    FROM people p CROSS JOIN generate_series(1, 2) k;
  INSERT INTO baton.project_grants_history (org_id, project_id, member_id, role, granted_by, granted_at, reason_text_id,
                                            sys_from_txn, sys_from_at, sys_to_txn, sys_to_at)
  SELECT p.org_id, md5('plan-project' || p.org_id || ':' || k)::uuid, p.member_id, 'viewer', '@ANA@'::uuid, began,
         CASE WHEN p.large THEN md5('plan-text' || (20000 + p.n * 10 + k * 5 + v))::uuid END,
         gen_random_uuid(), month + v * interval '1 minute', gen_random_uuid(), month + (v + 1) * interval '1 minute'
    FROM people p CROSS JOIN generate_series(1, 2) k CROSS JOIN generate_series(1, 5) v;
  -- five earlier names of each person, in this month's partition of their history
  INSERT INTO baton.members_history (org_id, id, kind, status, org_role, display_name, version,
                                     sys_from_txn, sys_from_at, sys_to_txn, sys_to_at)
  SELECT p.org_id, p.member_id, 'person', 'active', 'member', 'Earlier name ' || p.n || '.' || v, v,
         gen_random_uuid(), month + v * interval '1 minute', gen_random_uuid(), month + (v + 1) * interval '1 minute'
    FROM people p CROSS JOIN generate_series(1, 5) v;
  -- two devices of each person, one revoked, each with three earlier names
  INSERT INTO baton.devices (org_id, id, member_id, kind, name, platform, status, revoked_at, created_at)
  SELECT p.org_id, md5('plan-device' || p.member_id || ':' || k)::uuid, p.member_id, 'local', 'device ' || p.n || '.' || k,
         'macos', CASE WHEN k = 1 THEN 'revoked' ELSE 'active' END, CASE WHEN k = 1 THEN began END, began
    FROM people p CROSS JOIN generate_series(1, 2) k;
  INSERT INTO baton.devices_history (org_id, id, member_id, kind, name, platform, status, created_at, version,
                                     sys_from_txn, sys_from_at, sys_to_txn, sys_to_at)
  SELECT p.org_id, md5('plan-device' || p.member_id || ':' || k)::uuid, p.member_id, 'local',
         'earlier device ' || p.n || '.' || k || '.' || v, 'macos', 'active', began, v,
         gen_random_uuid(), month + v * interval '1 minute', gen_random_uuid(), month + (v + 1) * interval '1 minute'
    FROM people p CROSS JOIN generate_series(1, 2) k CROSS JOIN generate_series(1, 3) v;

  INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, trust,
                                     payload, prev_hash, hash, member_id)
  SELECT '@ORG@', md5('plan-chain')::uuid, g, month + g * interval '1 second', gen_random_uuid(),
         CASE WHEN g % 100 = 0 THEN 'member.role_changed' ELSE 'claim.granted' END, 'claim', gen_random_uuid()::text,
         'device_hook',
         CASE WHEN g % 100 = 0 THEN jsonb_build_object('member', md5('plan-member' || (g / 100 % 199 + 1))::uuid::text)
              ELSE '{}'::jsonb END,
         sha256(int8send(g - 1)), sha256(int8send(g)), md5('plan-member' || (g % 199 + 1))::uuid
    FROM generate_series(1, 300000) g;
  INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, trust,
                                     payload, prev_hash, hash, text_refs)
  SELECT r.org_id, md5('plan-chain')::uuid, 300000 + row_number() OVER (ORDER BY r.id), month + interval '4 days',
         gen_random_uuid(), 'data_request.refused', 'data_request', r.id::text, 'console',
         jsonb_build_object('kind', r.kind, 'member', r.member_id::text), sha256('x'::bytea), sha256('y'::bytea),
         jsonb_build_array(jsonb_build_object('field', 'reason', 'text_id', r.refusal_text_id::text, 'commitment', repeat('ab', 32)))
    FROM baton.data_requests r WHERE r.org_id = '@ORG@' AND r.refusal_text_id IS NOT NULL;
  INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, trust,
                                     payload, prev_hash, hash, text_refs)
  SELECT g.org_id, md5('plan-project-chain')::uuid, row_number() OVER (ORDER BY g.project_id, g.member_id),
         month + interval '4 days', gen_random_uuid(), 'project.grant_set', 'project', g.project_id::text, 'console',
         jsonb_build_object('member', g.member_id::text, 'role', g.role), sha256('x'::bytea), sha256('y'::bytea),
         jsonb_build_array(jsonb_build_object('field', 'reason', 'text_id', g.reason_text_id::text, 'commitment', repeat('ab', 32)))
    FROM baton.project_grants g WHERE g.org_id = '@ORG@';
  INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, trust,
                                     payload, prev_hash, hash)
  SELECT md5('plan-org' || (1 + g % 49))::uuid, md5('plan-other-chain' || (1 + g % 49))::uuid, g,
         month + g * interval '1 second', gen_random_uuid(), 'claim.granted', 'claim', gen_random_uuid()::text,
         'device_hook', '{}'::jsonb, sha256(int8send(g - 1)), sha256(int8send(g))
    FROM generate_series(1, 100000) g;

  -- the work that names people, at NFR-6's scale where it has one (200,000 items, 8,000 handoffs, 20,000 decisions,
  -- a run per fourth ended session), the board data set's 20,000 requests, and in the large organization: Ana is a
  -- plain member (the mentions' project rule reads her teams and grants), in one of ten teams that own 60 projects
  UPDATE baton.members SET org_role = 'member' WHERE org_id = '@ORG@' AND id = '@ANA@';
  INSERT INTO baton.break_glass_admins (org_id, member_id, named_at)
  SELECT p.org_id, p.member_id, began FROM people p WHERE p.n % 100 = 1;
  INSERT INTO baton.teams (org_id, id, name) SELECT '@ORG@', md5('plan-team' || k)::uuid, 'Team ' || k FROM generate_series(1, 9) k;
  CREATE TEMP TABLE crew ON COMMIT DROP AS
    SELECT p.n, p.member_id, CASE WHEN p.n % 10 = 0 THEN '@TEAM@'::uuid ELSE md5('plan-team' || p.n % 10)::uuid END AS team_id
      FROM people p WHERE p.large;
  INSERT INTO baton.team_members (org_id, team_id, member_id, role) SELECT '@ORG@', c.team_id, c.member_id, 'member' FROM crew c;
  INSERT INTO baton.projects (org_id, id, key, name, team_id, visibility)
  SELECT '@ORG@', md5('plan-project' || '@ORG@' || ':' || k)::uuid, 'plans/project-' || k, 'Project ' || k,
         CASE WHEN k % 10 = 0 THEN '@TEAM@'::uuid ELSE md5('plan-team' || k % 10)::uuid END,
         CASE WHEN k % 3 = 0 THEN 'organization' ELSE 'team' END
    FROM generate_series(1, 60) k;
  INSERT INTO baton.note_sections (org_id, project_id, section, text_id)
  SELECT '@ORG@', md5('plan-project' || '@ORG@' || ':' || k)::uuid, s.section, md5('plan-text' || (160000 + k * 4 + s.i))::uuid
    FROM generate_series(1, 60) k
   CROSS JOIN unnest(ARRAY['purpose', 'current_state', 'decisions_gotchas', 'links']) WITH ORDINALITY AS s (section, i);

  INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, bucket, priority,
                                assignee_member_id, accountable_member_id, description, closed_at, created_at,
                                updated_at, board_rank)
  SELECT '@ORG@', md5('plan-item' || g)::uuid, 'I-' || lpad(to_hex(g), 11, '0'), 'task',
         md5('plan-project' || '@ORG@' || ':' || (1 + g % 60))::uuid, 'Item ' || g,
         CASE WHEN g % 5 < 3 THEN 'done' WHEN g % 5 = 3 THEN 'ready' ELSE 'in_progress' END, 'now', 'normal',
         r.member_id, CASE WHEN g % 4 = 0 THEN a.member_id END,
         CASE WHEN g % 10 = 0 THEN jsonb_build_object('body', md5('plan-text' || (30000 + g / 10))::uuid::text)
              ELSE '{}'::jsonb END,
         CASE WHEN g % 5 < 3 THEN began + g * interval '30 seconds' END, began + g * interval '20 seconds',
         began + g * interval '30 seconds', 'a' || lpad(g::text, 7, '0')
    FROM generate_series(1, 200000) g JOIN crew r ON r.n = 1 + g % 200 JOIN crew a ON a.n = 1 + g * 7 % 200;
  INSERT INTO baton.work_item_roles (org_id, item_id, role, member_id, created_at)
  SELECT '@ORG@', md5('plan-item' || (1 + g * 11 % 200000))::uuid, CASE WHEN g % 2 = 0 THEN 'consulted' ELSE 'informed' END,
         c.member_id, began + g * interval '40 seconds'
    FROM generate_series(1, 100000) g JOIN crew c ON c.n = 1 + g % 200;
  INSERT INTO baton.watchers (org_id, item_id, member_id, created_at)
  SELECT '@ORG@', md5('plan-item' || (1 + g * 13 % 200000))::uuid, c.member_id, began + g * interval '40 seconds'
    FROM generate_series(1, 100000) g JOIN crew c ON c.n = 1 + g % 200;
  INSERT INTO baton.comments (org_id, id, item_id, author_member_id, text_id, created_at)
  SELECT '@ORG@', md5('plan-comment' || g)::uuid, md5('plan-item' || (1 + g * 3 % 200000))::uuid, c.member_id,
         md5('plan-text' || (50000 + g))::uuid, began + g * interval '50 seconds'
    FROM generate_series(1, 100000) g JOIN crew c ON c.n = 1 + g % 200;

  INSERT INTO baton.plans (org_id, id, human_id, kind, project_id, title, state, current_version, body_sha256,
                           owner_member_id, default_accountable_member_id, created_at, updated_at)
  SELECT '@ORG@', md5('plan-plan' || g)::uuid, 'P-' || lpad(to_hex(g), 11, '0'), 'plan',
         md5('plan-project' || '@ORG@' || ':' || (1 + g % 60))::uuid, 'Plan ' || g, 'draft', 3, sha256(int8send(g)),
         o.member_id, CASE WHEN g % 3 = 0 THEN a.member_id END, began + g * interval '10 minutes', began + g * interval '10 minutes'
    FROM generate_series(1, 3000) g JOIN crew o ON o.n = 1 + g % 200 JOIN crew a ON a.n = 1 + g * 7 % 200;
  INSERT INTO baton.plan_revisions (org_id, plan_id, version, body_text_id, body_sha256, body_changed, created_at)
  SELECT '@ORG@', md5('plan-plan' || g)::uuid, v, md5('plan-text' || (150000 + g * 3 + v))::uuid, sha256(int8send(g * 3 + v)),
         v = 1, began + g * interval '10 minutes' + v * interval '1 minute'
    FROM generate_series(1, 3000) g CROSS JOIN generate_series(1, 3) v;

  INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, receiver_member_id,
                              state, context, expires_at, decided_at, created_at)
  SELECT '@ORG@', md5('plan-handoff' || g)::uuid, md5('plan-project' || '@ORG@' || ':' || (1 + g % 60))::uuid, 'member',
         s.member_id, 'member', r.member_id, CASE WHEN g % 50 = 0 THEN 'proposed' ELSE 'accepted' END,
         jsonb_build_object('summary', md5('plan-text' || (161000 + g))::uuid::text), now() + interval '2 days',
         CASE WHEN g % 50 <> 0 THEN began + g * interval '15 minutes' END, began + g * interval '15 minutes'
    FROM generate_series(1, 8000) g JOIN crew s ON s.n = 1 + g % 200 JOIN crew r ON r.n = 1 + g * 7 % 200;
  INSERT INTO baton.requests (org_id, id, kind, project_id, from_member_id, to_member_id, to_team_id, text_id, due_at,
                              state, created_at)
  SELECT '@ORG@', md5('plan-ask' || g)::uuid, 'question', md5('plan-project' || '@ORG@' || ':' || (1 + g % 60))::uuid,
         f.member_id, CASE WHEN g % 10 <> 0 THEN q.member_id END, CASE WHEN g % 10 = 0 THEN q.team_id END,
         md5('plan-text' || 1)::uuid, began + g * interval '6 minutes' + interval '1 day',
         CASE WHEN g % 4 = 0 THEN 'open' ELSE 'answered' END, began + g * interval '6 minutes'
    FROM generate_series(1, 20000) g JOIN crew f ON f.n = 1 + g % 200 JOIN crew q ON q.n = 1 + g * 7 % 200;
  INSERT INTO baton.decisions (org_id, id, project_id, question_text_id, options, recommended, mode,
                               addressee_member_id, state, chosen, automatic, created_at)
  SELECT '@ORG@', md5('plan-decision' || g)::uuid, md5('plan-project' || '@ORG@' || ':' || (1 + g % 60))::uuid,
         md5('plan-text' || 1)::uuid, '[{"letter":"A","text":"Publish"},{"letter":"B","text":"Wait"}]', 'A',
         CASE WHEN g % 2 = 0 THEN 'guided' ELSE 'auto' END, CASE WHEN g % 2 = 0 THEN d.member_id END,
         CASE WHEN g % 20 = 0 THEN 'open' ELSE 'taken' END, CASE WHEN g % 20 <> 0 THEN 'A' END, g % 2 = 1,
         began + g * interval '6 minutes'
    FROM generate_series(1, 20000) g JOIN crew d ON d.n = 1 + g % 200;

  INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, mode, state,
                                   started_at, ended_at, ended_by_member_id)
  SELECT '@ORG@', md5('plan-run' || g)::uuid, gen_random_uuid(), o.member_id,
         md5('plan-project' || '@ORG@' || ':' || (1 + g % 60))::uuid, md5('plan-text' || 1)::uuid, 'auto',
         CASE WHEN g % 3 = 0 THEN 'ended' ELSE 'done' END, began + g * interval '4 minutes',
         began + g * interval '4 minutes' + interval '1 hour', CASE WHEN g % 3 = 0 THEN e.member_id END
    FROM generate_series(1, 30000) g JOIN crew o ON o.n = 1 + g % 200 JOIN crew e ON e.n = 1 + g * 7 % 200;
  INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, evidence, assignee_member_id,
                               accountable_member_id)
  SELECT '@ORG@', md5('plan-step' || g)::uuid, md5('plan-run' || (1 + (g - 1) / 3))::uuid, 1 + (g - 1) % 3, 'Step ' || g,
         CASE WHEN g % 10 = 0 THEN 'pending' ELSE 'done' END, CASE WHEN g % 10 <> 0 THEN '{}'::jsonb END,
         CASE WHEN g % 5 <> 0 THEN r.member_id END, CASE WHEN g % 3 = 0 THEN a.member_id END
    FROM generate_series(1, 90000) g JOIN crew r ON r.n = 1 + g % 200 JOIN crew a ON a.n = 1 + g * 7 % 200;
  INSERT INTO baton.run_step_roles (org_id, step_id, role, member_id, created_at)
  SELECT '@ORG@', md5('plan-step' || (1 + g * 7 % 90000))::uuid, CASE WHEN g % 2 = 0 THEN 'consulted' ELSE 'informed' END,
         c.member_id, began + g * interval '2 minutes'
    FROM generate_series(1, 30000) g JOIN crew c ON c.n = 1 + g % 200;

  INSERT INTO baton.initiatives (org_id, id, slug, name) SELECT '@ORG@', md5('plan-initiative' || k)::uuid, 'initiative-' || k, 'Initiative ' || k
    FROM generate_series(1, 5) k;
  INSERT INTO baton.initiative_projects (org_id, initiative_id, project_id, workstream_owner_member_id, workstream_state, joined_at)
  SELECT '@ORG@', md5('plan-initiative' || (1 + k % 5))::uuid, md5('plan-project' || '@ORG@' || ':' || k)::uuid, c.member_id,
         'active', began
    FROM generate_series(1, 60) k JOIN crew c ON c.n = 1 + k * 3 % 200;
  INSERT INTO baton.lessons (org_id, id, human_id, scope_kind, project_id, title, kind, severity, status, first_seen,
                             last_seen, recorded_trust, confirmed_by_member_id, confirmed_at, created_at)
  SELECT '@ORG@', md5('plan-lesson' || g)::uuid, 'L-' || lpad(to_hex(g), 11, '0'), 'project',
         md5('plan-project' || '@ORG@' || ':' || (1 + g % 60))::uuid, 'Lesson ' || g, 'bug', 'low', 'open',
         current_date - 30, current_date, 'device_cli', CASE WHEN g % 4 = 0 THEN c.member_id END,
         CASE WHEN g % 4 = 0 THEN began + g * interval '20 minutes' END, began + g * interval '20 minutes'
    FROM generate_series(1, 6000) g JOIN crew c ON c.n = 1 + g % 200;

  -- 500 mentions of each person (and 2,000 of teams): in comments, item descriptions, plans, notes and handoffs
  INSERT INTO baton.mentions (org_id, id, source_type, source_id, member_id, team_id, created_at)
  SELECT '@ORG@', md5('plan-mention' || g)::uuid,
         CASE WHEN g % 10 < 4 THEN 'comment' WHEN g % 10 < 7 THEN 'item' WHEN g % 10 = 7 THEN 'plan_revision'
              WHEN g % 10 = 8 THEN 'note_section' ELSE 'handoff' END,
         CASE WHEN g % 10 < 4 THEN md5('plan-comment' || (1 + g % 100000))::uuid
              WHEN g % 10 < 7 THEN md5('plan-item' || (10 * (1 + g % 20000)))::uuid
              WHEN g % 10 = 7 THEN md5('plan-plan' || (1 + g % 3000))::uuid
              WHEN g % 10 = 8 THEN md5('plan-project' || '@ORG@' || ':' || (1 + g % 60))::uuid
              ELSE md5('plan-handoff' || (1 + g % 8000))::uuid END,
         CASE WHEN g <= 100000 THEN c.member_id END, CASE WHEN g > 100000 THEN c.team_id END,
         began + g * interval '40 seconds'
    FROM generate_series(1, 102000) g JOIN crew c ON c.n = 1 + (g / 10) % 200;

  -- 20 entries about each person that someone else made (their subject is her member record, five of them name her in
  -- the payload too, every other one with a note), and two refused sign-ins of each, journaled by the system
  INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, trust,
                                     payload, prev_hash, hash, member_id, text_refs)
  SELECT '@ORG@', md5('plan-member-chain')::uuid, row_number() OVER (ORDER BY c.n, k), month + interval '5 days' + (c.n * 20 + k) * interval '1 second',
         gen_random_uuid(), CASE WHEN k <= 5 THEN 'member.role_changed' ELSE 'member.away_set' END, 'member',
         c.member_id::text, 'console',
         CASE WHEN k <= 5 THEN jsonb_build_object('member', c.member_id::text) ELSE '{}'::jsonb END,
         sha256('x'::bytea), sha256('y'::bytea), l.member_id,
         CASE WHEN k % 2 = 0 THEN jsonb_build_array(jsonb_build_object('field', 'note', 'text_id',
                                    md5('plan-text' || (170000 + c.n * 20 + k))::uuid::text, 'commitment', repeat('ab', 32)))
              ELSE '[]'::jsonb END
    FROM crew c CROSS JOIN generate_series(1, 20) k JOIN crew l ON l.n = 1 + c.n % 200;
  INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, trust,
                                     payload, prev_hash, hash)
  SELECT '@ORG@', md5('plan-refusal-chain')::uuid, row_number() OVER (ORDER BY c.n, k), month + interval '6 days' + (c.n * 2 + k) * interval '1 second',
         gen_random_uuid(), 'sign_in.refused', 'login_attempt', gen_random_uuid()::text, 'system',
         jsonb_build_object('member', c.member_id::text, 'attempt', gen_random_uuid()::text, 'purpose', 'sign_in',
                            'provider', md5('plan-provider' || '@ORG@')::uuid::text, 'reason', 'subject_mismatch'),
         sha256('x'::bytea), sha256('y'::bytea)
    FROM crew c CROSS JOIN generate_series(1, 2) k;
END
$data$;
"""
"""Loaded by the superuser with triggers and keys off, as a restore loads it."""


@dataclass(frozen=True)
class Loaded:
    database: BatonDatabase
    org: Organization
    large: frozenset[str]
    parents: dict[str, str]
    """Each partition's index by the partitioned index it belongs to: a plan names the partition's."""


@pytest.fixture(scope="module")
def loaded(database_factory: Callable[..., BatonDatabase]) -> Loaded:
    database = database_factory("baton_privacy_plans")

    async def load() -> tuple[Organization, frozenset[str], dict[str, str]]:
        org = await create_organization(database)
        script = (
            DATA.replace("@ORG@", str(org.id)).replace("@ANA@", str(org.member_id)).replace("@TEAM@", str(org.team_id))
        )
        async with database.connect() as connection:
            async with connection.transaction():
                await connection.execute("SET LOCAL session_replication_role = replica")
                await connection.execute(script, timeout=600)
            await connection.execute("VACUUM ANALYZE", timeout=600)
            rows = await connection.fetch(
                "SELECT c.relname FROM pg_class c WHERE c.relnamespace = 'baton'::regnamespace "
                "AND c.relkind = 'r' AND c.reltuples > $1",
                LARGE,
            )
            partitions = await connection.fetch(
                "SELECT c.relname, r.relname AS root FROM pg_class c JOIN pg_class r ON r.oid = pg_partition_root(c.oid) "
                "WHERE c.relnamespace = 'baton'::regnamespace AND c.relkind = 'i' AND c.relispartition"
            )
        return org, frozenset(row["relname"] for row in rows), {row["relname"]: row["root"] for row in partitions}

    org, large, parents = database.run(load())
    return Loaded(database, org, large, parents)


class Answer:
    """What the recording session answers: no rows, none changed."""

    rowcount = 0

    def __iter__(self) -> Any:
        return iter(())

    def mappings(self) -> Answer:
        return self

    def all(self) -> list[Any]:
        return []

    def first(self) -> None:
        return None


class Recording:
    """A session that keeps every statement an adapter sends, with its parameters, and answers no rows."""

    def __init__(self) -> None:
        self.sent: list[Any] = []

    async def execute(self, statement: Any, parameters: dict[str, Any] | None = None, **_: Any) -> Answer:
        if isinstance(statement, TextClause) and parameters:
            # as the session does, a statement takes the parameters it names and leaves the rest
            named = set(NAMED.findall(statement.text))
            statement = statement.bindparams(**{name: value for name, value in parameters.items() if name in named})
        self.sent.append(statement)
        return Answer()

    async def scalar(self, statement: Any, parameters: dict[str, Any] | None = None, **_: Any) -> None:
        await self.execute(statement, parameters)

    async def scalars(self, statement: Any, parameters: dict[str, Any] | None = None, **_: Any) -> Answer:
        return await self.execute(statement, parameters)


NAMED = re.compile(r"(?<![:\w]):(\w+)")
"""A bound parameter's name in a text() statement (``::uuid`` is a cast, not one)."""


async def sent(repository: type[Any], call: Callable[[Any], Awaitable[Any]]) -> list[Any]:
    session = Recording()
    await call(repository(session=session))
    return session.sent


SQL_TYPES = {uuid.UUID: "uuid", str: "text", int: "bigint"}


def prepared(statement: Any) -> tuple[str, list[str], list[Any]]:
    """The statement as asyncpg receives it: its SQL, each positional parameter's type, and their values; a list of
    values is an array, written as PostgreSQL's literal of it."""
    query = statement.compile(dialect=asyncpg_dialect.dialect(), compile_kwargs={"render_postcompile": True})
    names = getattr(query, "positiontup", None) or []
    values = [query.params[name] for name in names]
    types = [
        SQL_TYPES[type(value[0])] + "[]" if isinstance(value, list) else SQL_TYPES[type(value)] for value in values
    ]
    literals = ["{" + ",".join(map(str, value)) + "}" if isinstance(value, list) else value for value in values]
    return str(query), types, literals


@dataclass(frozen=True)
class Planned:
    name: str
    statement: Callable[[Organization], Awaitable[Any]]
    uses: frozenset[str]
    """Every index the plan must probe; empty for a table too small for any (it must still read no large one)."""
    budget_ms: float = 50
    """The time the statement may take on this data set; more only for a range the design reads on purpose."""


async def export_read(source: type[Any], kind: str, org: Organization) -> Any:
    (statement,) = [
        one for one in await sent(source, lambda read: read.records(org.id, org.member_id)) if kind in str(one)
    ]
    return statement


async def first_sent(repository: type[Any], call: Callable[[Any], Awaitable[Any]], marker: str) -> Any:
    (statement,) = [one for one in await sent(repository, call) if marker in str(one)]
    return statement


async def of_her_devices(statement: TextClause, org: Organization) -> Any:
    """A statement of Ana's two devices of the data set."""
    devices = [
        uuid.UUID(hashlib.md5(f"plan-device{org.member_id}:{k}".encode(), usedforsecurity=False).hexdigest())
        for k in (1, 2)
    ]
    return statement.bindparams(org_id=org.id, ids=devices)


async def worded(org: Organization) -> Any:
    """The sweep's read of the inbox items that word a name of Ana's or are about one of her two devices."""
    devices = (await of_her_devices(DEVICE_PSEUDONYMS, org)).compile().params["ids"]
    return WORDED.bindparams(
        org_id=org.id, names=["Ana Ruiz", "Ana Ruiz\u2026"], devices=[encode("dev", device) for device in devices]
    )


async def of_ana(statement: TextClause, org: Organization) -> Any:
    """A statement an adapter sends only past a read this data set answers with no rows, with Ana's values."""
    return statement.bindparams(org_id=org.id, member_id=org.member_id)


def capabilities(org: Organization) -> Any:
    return text(CAPABILITIES).bindparams(org_id=org.id, member_id=org.member_id)


def source_statement(source: type[Any], kind: str, org: Organization, **more: Any) -> Any:
    """The statement of ``source`` that reads records of ``kind``, bound as ``records`` binds it (``more`` is what
    its ``bound`` reads first, such as her email's key)."""
    (sql,) = [sql for record, _, sql in source.statements if record == kind]
    values = {"org_id": org.id, "member_id": org.member_id, "member_text": str(org.member_id), **more}
    return text(sql).bindparams(**{name: values[name] for name in sorted(set(NAMED.findall(sql)))})


def nested_plans(messages: list[str]) -> list[dict[str, Any]]:
    """The plans auto_explain logged: a security-definer function's own statement is planned and run inside the
    statement that calls it, so only these show what it reads."""
    logged = [json.loads(message[message.index("{") :]) for message in messages if "plan:" in message]
    return [plan["Plan"] for plan in logged if not plan["Query Text"].lstrip().startswith("EXPLAIN")]


async def immediate(value: Any) -> Any:
    return value


PLANNED = [
    Planned(
        "export: login attempts that name her or carry her email",
        lambda org: immediate(source_statement(SignInRecords, "login_attempt", org, email_key=f"ana@{org.slug}.test")),
        frozenset(),
    ),
    Planned(
        "export: identity links that move her or that she made",
        lambda org: export_read(SignInRecords, "identity_links", org),
        # the organization's links, on its key or its list index (both lead with org_id; the planner takes the
        # smaller, and random ids make either one smaller), never a scan of the table: it is large
        frozenset({"texts_pkey"}),
    ),
    Planned(
        "export: provider tests she ran",
        lambda org: export_read(SignInRecords, "identity_provider_tests", org),
        frozenset(),
    ),
    Planned(
        "export: away periods with their notes",
        lambda org: export_read(IdentityRecords, "member_away_periods", org),
        frozenset({"member_away_periods_member_ix", "texts_pkey"}),
    ),
    Planned(
        "export: runner subjects",
        lambda org: export_read(IdentityRecords, "runner_member_subjects", org),
        frozenset({"runner_member_subjects_pkey"}),
    ),
    Planned(
        "export: delegations",
        lambda org: export_read(TokenRecords, "delegations", org),
        frozenset({"delegations_pkey"}),
    ),
    Planned("export: capabilities", lambda org: immediate(capabilities(org)), frozenset({"member_capabilities_pkey"})),
    Planned(
        "export: invitations she accepted or that may carry her email",
        lambda org: immediate(source_statement(IdentityRecords, "invitation", org, email_key=f"ana@{org.slug}.test")),
        frozenset({"invitations_pkey"}),
    ),
    Planned(
        "export: her break-glass naming",
        lambda org: immediate(source_statement(IdentityRecords, "break_glass_admin", org)),
        frozenset(),
    ),
    Planned(
        "export: her project grants with their reasons",
        lambda org: immediate(source_statement(IdentityRecords, "project_grant", org)),
        frozenset({"project_grants_member_ix", "texts_pkey"}),
    ),
    Planned(
        "export: her connector revocations",
        lambda org: immediate(source_statement(DeviceRecords, "connector_revocation", org)),
        frozenset({"connector_revocations_pkey"}),
    ),
    Planned(
        "export: journal entries about her, by subject and by payload",
        lambda org: immediate(source_statement(CoordinationRecords, "journal_entry_about", org)),
        frozenset({"journal_entries_subject_ix", "journal_entries_payload_member_ix", "texts_pkey"}),
    ),
    Planned(
        "export: mentions of her with their sources' texts",
        lambda org: immediate(source_statement(TextRecords, "mention", org)),
        frozenset(
            {
                "mentions_member_ix",
                "comments_pkey",
                "work_items_pkey",
                "plans_pkey",
                "plan_revisions_pkey",
                "handoffs_pkey",
                "texts_pkey",
                "members_pkey",
                "projects_pkey",
                "team_members_member_ix",
                "project_grants_member_ix",
            }
        ),
    ),
    Planned(
        "export: her inbox items with the reasons people gave",
        lambda org: immediate(source_statement(InboxRecords, "inbox_item", org)),
        frozenset({"inbox_items_member_ix", "texts_pkey"}),
    ),
    Planned(
        "export: her refused sign-ins",
        lambda org: immediate(source_statement(SignInRecords, "refused_sign_in", org)),
        frozenset({"journal_entries_payload_member_ix"}),
    ),
    Planned(
        "export: her data requests",
        lambda org: immediate(source_statement(DataRequestRecords, "data_request", org)),
        frozenset({"data_requests_member_ix", "texts_pkey"}),
    ),
    Planned(
        "export: the work that names her",
        lambda org: immediate(source_statement(NamedInWorkRecords, "named_record", org)),
        frozenset(
            {
                "work_items_board_member_ix",
                "work_items_accountable_ix",
                "work_item_roles_holder_ix",
                "watchers_member_ix",
                "run_steps_member_ix",
                "run_steps_accountable_ix",
                "run_step_roles_holder_ix",
                "handoffs_receiver_ix",
                "requests_addressee_ix",
                "decisions_addressee_ix",
                "progress_runs_owner_ix",
                "progress_runs_ended_by_ix",
            }
        ),
    ),
    Planned(
        "erasure: the reasons of the links that move her",
        lambda org: first_sent(
            SqlIdentityLinks, lambda links: links.erase_reasons_for_member(org.id, org.member_id), "texts"
        ),
        frozenset({"texts_pkey"}),
    ),
    Planned(
        "erasure: her runner subjects",
        lambda org: first_sent(
            SqlRunnerSubjects, lambda store: store.delete_for_member(org.id, org.member_id), "runner"
        ),
        frozenset({"runner_member_subjects_pkey"}),
    ),
    Planned(
        "erasure: her connector watermarks",
        lambda org: first_sent(
            SqlConnectorRevocations, lambda store: store.delete_for_member(org.id, org.member_id), "connector"
        ),
        frozenset({"connector_revocations_pkey"}),
    ),
    Planned(
        "erasure: the invitations that may name her email",
        lambda org: first_sent(
            SqlInvitations,
            lambda store: store.delete_for_member(org.id, org.member_id, f"ana@{org.slug}.test"),
            "SELECT",
        ),
        frozenset({"invitations_pkey"}),
    ),
    Planned(
        "erasure: every name she had, now and in her history",
        lambda org: first_sent(SqlErasureSweep, lambda sweep: sweep.names(org.id, org.member_id), "members_history"),
        frozenset({"members_pkey", "members_history_pkey"}),
    ),
    Planned(
        "erasure: the invitations she accepted or that name her email",
        lambda org: first_sent(
            SqlInvitations,
            lambda store: store.delete_for_member(org.id, org.member_id, f"ana@{org.slug}.test"),
            "DELETE",
        ),
        frozenset({"invitations_pkey"}),
    ),
    Planned(
        "erasure: the placeholders merged into her, locked",
        lambda org: first_sent(
            SqlMembers, lambda members: members.lock_merged_into(org.id, org.member_id), "FOR UPDATE"
        ),
        frozenset({"members_pkey"}),
    ),
    Planned(
        "erasure: the identities of the placeholders merged into her",
        lambda org: first_sent(
            SqlErasureSweep, lambda sweep: sweep.merged_identities(org.id, org.member_id), "placeholder_identity"
        ),
        frozenset({"members_pkey"}),
    ),
    Planned(
        "erasure: every name each of her devices had, now and in its history",
        lambda org: first_sent(
            SqlErasureSweep, lambda sweep: sweep.device_names(org.id, org.member_id), "devices_history"
        ),
        frozenset({"devices_pkey", "devices_history_member_id_ix"}),
    ),
    Planned(
        "erasure sweep: the pseudonyms identity gave her devices",
        lambda org: of_her_devices(DEVICE_PSEUDONYMS, org),
        frozenset({"devices_pkey"}),
    ),
    Planned(
        "erasure sweep: the inbox items that word a name of hers or are about one of her devices",
        worded,
        frozenset({"inbox_items_pkey"}),
        # Once per erasure, the organization's range of inbox_items_pkey and no other's: a summary keeps words, so no
        # index finds a name in it (data-model.md); the data set's 200,000 notices in about 240 ms
        budget_ms=500,
    ),
    Planned(
        "erasure sweep: the other members' names, which a name of hers may stand inside",
        lambda org: of_ana(OTHERS, org),
        frozenset({"members_pkey"}),
    ),
    Planned(
        "erasure sweep: what others wrote on her data requests, notices, grants and entries about her",
        lambda org: first_sent(
            SqlErasureSweep, lambda sweep: sweep.sweep(org.id, org.member_id, "former member 1"), OTHERS_TEXTS[:40]
        ),
        frozenset(
            {
                "texts_pkey",
                "data_requests_member_ix",
                "inbox_items_member_ix",
                "inbox_items_reason_ix",
                "project_grants_member_ix",
                "journal_entries_subject_ix",
                "journal_entries_payload_member_ix",
            }
        ),
    ),
]


@pytest.mark.parametrize("planned", PLANNED, ids=[planned.name for planned in PLANNED])
async def test_each_statement_probes_its_index_and_reads_no_large_table(
    loaded: Loaded, planned: Planned, record_property: Callable[[str, object], None]
) -> None:
    sql, types, values = prepared(await planned.statement(loaded.org))
    logged: list[str] = []
    async with loaded.database.connect() as connection:
        transaction = connection.transaction()
        await transaction.start()
        try:
            await connection.execute("LOAD 'auto_explain'")  # the superuser's, before the role changes
            await connection.execute("SET LOCAL ROLE baton_app")
            await connection.execute("SET LOCAL jit = off")
            await connection.execute("SET LOCAL plan_cache_mode = force_generic_plan")
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(loaded.org.id))
            await connection.execute(f"PREPARE planned ({', '.join(types)}) AS {sql}")
            unknown = ", ".join("NULL" for _ in types)
            generic = json.loads(str(await connection.fetchval(f"EXPLAIN (FORMAT JSON) EXECUTE planned ({unknown})")))
            literals = ", ".join(
                "'" + str(value).replace("'", "''") + f"'::{kind}" for value, kind in zip(values, types, strict=True)
            )
            await connection.execute("RESET ROLE")
            await connection.execute(
                "SET LOCAL auto_explain.log_min_duration = 0; SET LOCAL auto_explain.log_nested_statements = on; "
                "SET LOCAL auto_explain.log_format = 'json'; SET LOCAL auto_explain.log_level = 'notice'"
            )
            await connection.execute("SET LOCAL ROLE baton_app")
            connection.add_log_listener(lambda _, message: logged.append(message.message))
            measured = json.loads(
                str(await connection.fetchval(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) EXECUTE planned ({literals})"))
            )
        finally:
            await transaction.rollback()  # the erasure's statements change nothing the next one reads
    nodes = [node for plan in [generic[0]["Plan"], *nested_plans(logged)] for node in walk(plan)]
    used = {loaded.parents.get(node["Index Name"], node["Index Name"]) for node in nodes if "Index Name" in node}
    scanned = {node["Relation Name"] for node in nodes if node["Node Type"] in {"Seq Scan", "Parallel Seq Scan"}}
    described = [
        f"{node['Node Type']} {node.get('Index Name') or node.get('Relation Name') or ''}".strip() for node in nodes
    ]
    record_property("execution_ms", round(measured[0]["Execution Time"], 2))
    record_property("plan", "; ".join(described))

    assert not scanned & loaded.large, described
    assert planned.uses <= used, described
    assert measured[0]["Execution Time"] < planned.budget_ms, (measured[0]["Execution Time"], described)
