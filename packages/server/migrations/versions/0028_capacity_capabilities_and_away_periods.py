# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Plans, assignment, the board, projects and teams".
"""People's capacity, capabilities and away periods, and the organization's time zone and work limits (ADR 0044,
ADR 0045).

Phase: expand; nothing to contract. New columns are added with constant defaults (no table rewrite) to the tracked
tables ``organizations``, ``members`` and ``agents``, and to their history tables without constraints, so the
trigger that copies an ended version keeps them; their checks are added ``NOT VALID`` (no scan under the table's
lock) and validated after the commit. ``member_capabilities`` (the agents' vocabulary for people, D158)
and ``member_away_periods`` (R59.7: dates here, the note in ``texts``) are tenant tables with the tenant policy and
history tracking.

Away periods are personal data. ``baton_erase_member_history`` now also erases the notes of the member's away
periods, current and past, and removes the past versions of those periods and of the member's capabilities: the
erasure deletes the member's current ``member_away_periods`` rows and empties their capabilities first (their
versions then reach the history tables), then calls it.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-21
"""

from baton_ddl import (
    Column,
    ValidatedLater,
    app_grants,
    execute,
    forward_only,
    tenant_tables,
    tracked_tables,
)

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

COLUMNS = (
    LATER.columns(
        "organizations",
        [
            Column(
                "time_zone",
                "text",
                "CONSTRAINT organizations_time_zone_ck CHECK (char_length(time_zone) BETWEEN 1 AND 60)",
            ),
            Column(
                "take_requests_per_person",
                "smallint",
                "NOT NULL DEFAULT 10 CONSTRAINT organizations_take_requests_per_person_ck CHECK (take_requests_per_person BETWEEN 1 AND 100)",
            ),
            Column(
                "take_requests_per_agent",
                "smallint",
                "NOT NULL DEFAULT 3 CONSTRAINT organizations_take_requests_per_agent_ck CHECK (take_requests_per_agent BETWEEN 1 AND 50)",
            ),
            Column(
                "distribution_units",
                "smallint",
                "NOT NULL DEFAULT 500 CONSTRAINT organizations_distribution_units_ck CHECK (distribution_units BETWEEN 10 AND 2000)",
            ),
        ],
    )
    + LATER.columns(
        "members",
        [
            Column(
                "capacity",
                "smallint",
                "NOT NULL DEFAULT 5 CONSTRAINT members_capacity_ck CHECK (capacity BETWEEN 1 AND 50)",
            )
        ],
    )
    + LATER.columns(
        "agents",
        [
            Column(
                "capacity",
                "smallint",
                "NOT NULL DEFAULT 3 CONSTRAINT agents_capacity_ck CHECK (capacity BETWEEN 1 AND 20)",
            )
        ],
    )
)

TABLES = r"""
CREATE TABLE baton.member_capabilities (       -- D158; the agents' vocabulary, set by the person only
  org_id      uuid NOT NULL,
  member_id   uuid NOT NULL,
  capability  text NOT NULL CHECK (capability ~ '^[a-z][a-z0-9_]{0,39}$'),
  PRIMARY KEY (org_id, member_id, capability),
  FOREIGN KEY (org_id, member_id) REFERENCES baton.members (org_id, id) ON DELETE CASCADE
);
-- at most 30 per person: counted under the member row's lock (SELECT ... FOR UPDATE)

CREATE TABLE baton.member_away_periods (       -- R59.7; personal data: dates here, the note in texts
  org_id        uuid NOT NULL,
  id            uuid NOT NULL,
  member_id     uuid NOT NULL,
  starts_on     date NOT NULL,                 -- calendar days in the person's time zone (EC-105)
  ends_on       date NOT NULL,
  note_text_id  uuid,                          -- up to 200 characters; erased with the member's personal data
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES baton.members (org_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, note_text_id) REFERENCES baton.texts (org_id, id),
  CONSTRAINT member_away_periods_dates_ck CHECK (ends_on >= starts_on)
);
-- the service keeps at most 20 future periods per person and none starting more than a year ahead, counted under
-- the member row's lock
"""

INDEXES = r"""
CREATE INDEX member_capabilities_route_ix ON baton.member_capabilities (org_id, capability, member_id);
CREATE INDEX member_away_periods_member_ix ON baton.member_away_periods (org_id, member_id, ends_on, starts_on, id);
"""

ERASURE = r"""
-- Erasure reaches history (ADR 0036) and away periods (R59.7): once the erasure has pseudonymized the member's state
-- rows and deleted their current away periods, older versions take the same pseudonyms, the notes of every away
-- period the member had are erased, and the past versions of those periods are removed, under the maintenance flag
-- that lets the owner change history rows. Run it in the erasure's transaction, after the state rows changed.
CREATE OR REPLACE FUNCTION baton.baton_erase_member_history(p_member uuid) RETURNS integer
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  o uuid := nullif(current_setting('baton.org_id', true), '')::uuid;
  rewritten integer;
  devices_rewritten integer;
  notes_erased integer;
  periods_removed integer;
  capabilities_removed integer;
BEGIN
  IF o IS NULL OR p_member IS NULL THEN
    RAISE EXCEPTION 'baton.org_id and the member are required' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  PERFORM 1 FROM baton.members m WHERE m.org_id = o AND m.id = p_member AND m.status = 'erased';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'member % is not erased: pseudonymize the state rows first', p_member
      USING ERRCODE = 'object_not_in_prerequisite_state';
  END IF;
  IF EXISTS (SELECT 1 FROM baton.member_away_periods a WHERE a.org_id = o AND a.member_id = p_member) THEN
    RAISE EXCEPTION 'member % still has away periods: delete them first', p_member
      USING ERRCODE = 'object_not_in_prerequisite_state';
  END IF;
  PERFORM set_config('baton.journal_maintenance', 'on', true);
  UPDATE baton.members_history h
     SET display_name = m.display_name, email = m.email, oidc_issuer = m.oidc_issuer, oidc_subject = m.oidc_subject,
         subject_hash = m.subject_hash, placeholder_identity = m.placeholder_identity
    FROM baton.members m
   WHERE h.org_id = o AND h.id = p_member AND m.org_id = o AND m.id = p_member;
  GET DIAGNOSTICS rewritten = ROW_COUNT;
  UPDATE baton.devices_history h
     SET name = d.name
    FROM baton.devices d
   WHERE h.org_id = o AND h.member_id = p_member AND d.org_id = o AND d.id = h.id;
  GET DIAGNOSTICS devices_rewritten = ROW_COUNT;
  UPDATE baton.texts t
     SET body = NULL, salt = NULL, erased_at = now()
   WHERE t.org_id = o AND t.erased_at IS NULL
     AND t.id IN (SELECT h.note_text_id FROM baton.member_away_periods_history h
                   WHERE h.org_id = o AND h.member_id = p_member AND h.note_text_id IS NOT NULL);
  GET DIAGNOSTICS notes_erased = ROW_COUNT;
  DELETE FROM baton.member_away_periods_history h WHERE h.org_id = o AND h.member_id = p_member;
  GET DIAGNOSTICS periods_removed = ROW_COUNT;
  DELETE FROM baton.member_capabilities_history h WHERE h.org_id = o AND h.member_id = p_member;
  GET DIAGNOSTICS capabilities_removed = ROW_COUNT;
  PERFORM set_config('baton.journal_maintenance', 'off', true);
  RETURN rewritten + devices_rewritten + notes_erased + periods_removed + capabilities_removed;
END $$;
"""


VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    execute(
        COLUMNS
        + TABLES
        + INDEXES
        + tenant_tables(["member_capabilities", "member_away_periods"])
        + app_grants(["member_capabilities", "member_away_periods"])
        + tracked_tables([("member_capabilities", (), ("member_id",)), ("member_away_periods", (), ("member_id",))])
        + ERASURE
    )


def downgrade() -> None:
    forward_only()
