# The DDL follows docs/architecture/claims.md, "Leases and effective expiry" (a connector claim's own end).
"""The sweeper hears of a connector claim at its own end: its lease or its maximum hold, whichever comes first.

Phase: expand; nothing to contract. ``baton.baton_due_organizations()`` is replaced with the same signature, answer
and owner (``baton_resolver``); the running server calls it as before.

The sweeper sweeps only the organizations this function lists. A connector claim (a non-file claim of a chat
session, ADR 0040) lives by its own lease, renewed by its session's calls, not by its session's lease, so none of the
function's probes saw it run out: while the chat's session lived, an organization whose only due work was such a claim
was never listed, the claim stayed granted, and a waiter behind it waited until the session ended.

1. **``baton_due_organizations``** gains the probe of the granted connector claims past ``LEAST(lease_end,
   hold_until)``, correlated on the organization, before the last probe; the other probes are 0062's.
2. **``claims_connector_end_ix``** ``(org_id, LEAST(lease_end, hold_until)) WHERE state = 'granted' AND lease_class =
   'connector'``, built concurrently after the commit, replaces ``claims_connector_due_ix`` (``lease_end`` alone),
   which env.py then drops concurrently: one range per organization for the probe, as ``claims_hold_due_org_ix``
   gives the maximum-hold probe (0054), and the sweeper's own read of the connector claims past their end, in end
   order.

No table lock: replacing the function waits for no reader, and the index is built concurrently.

Forward fix: a later revision replaces the function again; the index stays.

Revision ID: 0077
Revises: 0076
Create Date: 2026-12-24
"""

from baton_ddl import ConcurrentIndex, execute, forward_only

revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None

RESOLVER = r"""
SET LOCAL ROLE baton_resolver;

-- The sweeper's list of organizations with something due, now with connector claims past their own end.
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
                  WHERE c.org_id = o.id AND c.state = 'granted' AND c.lease_class = 'connector'
                    AND LEAST(c.lease_end, c.hold_until) <= now())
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
    # the due probe of connector claims past their own end, per organization, and the sweeper's read of them in end
    # order
    ConcurrentIndex(
        "claims_connector_end_ix",
        "claims",
        "(org_id, (LEAST(lease_end, hold_until)))",
        "state = 'granted' AND lease_class = 'connector'",
        drops=("claims_connector_due_ix",),
    ),
)


def upgrade() -> None:
    # Reviewed 2026-12-24: this file's DDL constant, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(RESOLVER)


def downgrade() -> None:
    forward_only()
