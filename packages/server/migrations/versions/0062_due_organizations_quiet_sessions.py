# The DDL follows docs/architecture/data-model.md, "Hot queries and their indexes" (due organizations).
"""The sweeper also visits an organization whose sessions are active, heartbeating and quiet past its idle time (the
Code reviewer's review of the sweeper's due read).

Phase: expand; nothing to contract. ``baton.baton_due_organizations()`` is replaced with the same signature, answer
and owner (``baton_resolver``); the running server calls it as before.

The sweeper sweeps only the organizations this function lists. Its probes covered a lease that ran out, a heartbeat
that stopped, and the claims, handoffs and requests past their times, but not an active session quiet past its
organization's idle time: a heartbeat extends the lease, so an organization whose sessions were all active,
heartbeating and quiet was never listed, and its sessions never went idle. The function now also lists an
organization with an active session whose last activity is at least ``idle_after_minutes`` old, the sweeper's own
rule for going idle. The probe is the last of the function's ``OR`` and reads ``sessions_active_activity_ix``
(``(org_id, last_activity_at) WHERE state = 'active'``), built concurrently after the commit: one range per
organization, as the sweeper's own read of its quiet active sessions can be.

Revision ID: 0062
Revises: 0061
Create Date: 2026-12-23
"""

from baton_ddl import ConcurrentIndex, execute, forward_only

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None

RESOLVER = r"""
SET LOCAL ROLE baton_resolver;

-- The sweeper's list of organizations with something due, now with active sessions quiet past the idle time.
CREATE OR REPLACE FUNCTION baton.baton_due_organizations() RETURNS SETOF uuid
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT o.id FROM baton.organizations o
   WHERE EXISTS (SELECT 1 FROM baton.sessions s
                  WHERE s.org_id = o.id AND s.state <> 'ended' AND s.lease_end <= now())
      OR EXISTS (SELECT 1 FROM baton.sessions s
                  WHERE s.org_id = o.id AND s.state IN ('active', 'idle') AND s.liveness = 'heartbeat'
                    AND s.last_heartbeat_at < now() - interval '90 seconds')
      OR EXISTS (SELECT 1 FROM baton.claims c
                  WHERE c.org_id = o.id AND c.state = 'granted' AND c.lease_class = 'session' AND c.hold_until <= now())
      OR EXISTS (SELECT 1 FROM baton.claims c
                  WHERE c.org_id = o.id AND c.state = 'granted' AND c.lease_class = 'member' AND c.lease_end <= now())
      OR EXISTS (SELECT 1 FROM baton.claims c
                  WHERE c.org_id = o.id AND c.state = 'granted' AND c.lease_class = 'parked' AND c.lease_end <= now())
      OR EXISTS (SELECT 1 FROM baton.claims c
                  WHERE c.org_id = o.id AND c.state = 'waiting' AND c.wait_until <= now())
      OR EXISTS (SELECT 1 FROM baton.handoffs h
                  WHERE h.org_id = o.id AND h.state IN ('proposed', 'acknowledged') AND h.expires_at <= now())
      OR EXISTS (SELECT 1 FROM baton.handoffs h
                  WHERE h.org_id = o.id AND h.state IN ('proposed', 'acknowledged') AND h.next_reminder_at <= now())
      OR EXISTS (SELECT 1 FROM baton.requests r
                  WHERE r.org_id = o.id AND r.state = 'open' AND r.due_at <= now())
      OR EXISTS (SELECT 1 FROM baton.sessions s
                  WHERE s.org_id = o.id AND s.state = 'active'
                    AND s.last_activity_at <= now() - make_interval(mins => o.idle_after_minutes))
   ORDER BY o.id
$$;
RESET ROLE;
"""

CONCURRENT_INDEXES = (
    # the active sessions quiet past their organization's idle time, one range per organization
    ConcurrentIndex("sessions_active_activity_ix", "sessions", "(org_id, last_activity_at)", "state = 'active'"),
)


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constant, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(RESOLVER)


def downgrade() -> None:
    forward_only()
