# The DDL follows docs/architecture/data-model.md, "Journal", "Security-definer functions" and "Hot queries and their
# indexes".
"""A member's data export finds the journal entries whose payload names her on an index (D705, D708, D711, D714).

Phase: expand; nothing to contract. No row and no column changes.

1. **``journal_entries_payload_member_ix``** ``(org_id, (payload ->> 'member'), recorded_at) WHERE (payload ->>
   'member') IS NOT NULL``, built concurrently after the commit, partition by partition, so the journal stays
   writable while it builds: the entries that name a member in their payload rather than in their attribution, such
   as a refused sign-in journaled as ``system``, a role change, a deactivation, an unlinked identity, a suspension,
   an away period or a team membership. Most entries name no member in their payload and stay out of it.
2. **``baton.baton_member_payload_entries(p_member uuid)``**: ``baton.org_id``'s entries whose ``payload ->>
   'member'`` is the member and that neither ``member_id`` nor ``on_behalf_member_id`` names (the export reads those
   on their own indexes), with the export's columns, who made each entry, and each text reference's field and id
   (never its commitment: the export reads no hash). ``->>`` is not leakproof, so under the tenant policy the index
   would serve ``org_id`` only and the read would scan every populated partition (2.5 million entries at the NFR-6
   scale): as ``baton_imported_checks`` does (0054), the function is owned by ``baton_search``, which reads
   ``journal_entries`` through the ``search_read`` policy of ``true``, and filters the organization itself, so an
   unset setting reads nothing. ``baton_app`` alone may execute it.

The erasure's sweep reads a member's project grant entries by type (``journal_entries_type_ix``, whose columns are
leakproof) and filters them by the same expression after the policy; it needs neither.

Forward fix: an index or a function that proves wrong is replaced by a later revision (``drops`` of a replacement
index; ``CREATE OR REPLACE FUNCTION`` with the same columns). Nothing reads them but the export.

Revision ID: 0069
Revises: 0068
Create Date: 2026-12-23
"""

from baton_ddl import ConcurrentIndex, execute, forward_only

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None

PAYLOAD_ENTRIES = r"""
-- The export's entries that name a member in their payload, owned by baton_search: ->> is not leakproof, so under the
-- tenant policy the payload index would serve org_id only. The function filters the organization itself, reads
-- nothing when the setting is unset, and answers no hash.
SET LOCAL ROLE baton_search;
CREATE FUNCTION baton.baton_member_payload_entries(p_member uuid)
  RETURNS TABLE (id uuid, type text, subject_type text, subject_id text, project_id uuid, session_id uuid,
                 agent_id uuid, device_id uuid, on_behalf_member_id uuid, trust text, payload jsonb,
                 recorded_at timestamptz, member_id uuid, text_refs jsonb)
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT e.id, e.type, e.subject_type, e.subject_id, e.project_id, e.session_id, e.agent_id, e.device_id,
         e.on_behalf_member_id, e.trust, e.payload, e.recorded_at, e.member_id,
         (SELECT coalesce(jsonb_agg(jsonb_build_object('field', r ->> 'field', 'text_id', r ->> 'text_id')
                                    ORDER BY o), '[]'::jsonb)
            FROM jsonb_array_elements(e.text_refs) WITH ORDINALITY AS t (r, o))
    FROM baton.journal_entries e
   WHERE e.org_id = nullif(current_setting('baton.org_id', true), '')::uuid
     AND (e.payload ->> 'member') = p_member::text
     AND e.member_id IS DISTINCT FROM p_member
     AND e.on_behalf_member_id IS DISTINCT FROM p_member
$$;
REVOKE ALL ON FUNCTION baton.baton_member_payload_entries(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_member_payload_entries(uuid) TO baton_app;
RESET ROLE;
"""

CONCURRENT_INDEXES = (
    # the export's journal entries whose payload names the member, partition by partition
    ConcurrentIndex(
        "journal_entries_payload_member_ix",
        "journal_entries",
        "(org_id, (payload ->> 'member'), recorded_at)",
        "(payload ->> 'member') IS NOT NULL",
    ),
)


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input. The index
    # is built by env.py after the revision commits.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(PAYLOAD_ENTRIES)


def downgrade() -> None:
    forward_only()
