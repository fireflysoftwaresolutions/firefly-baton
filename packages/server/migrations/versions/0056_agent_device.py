# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Identity and access" (agents) and "Migrations".
"""An agent names its device or connector (R46.9, D528): one host for one person or service account on one device.

Phase: expand. The split of today's agents by device, the full key and the drop of the label key come in one later
revision, with the server that finds agents by device (D559): an agent seen on two devices becomes two agents with
the same label, which ``agents_identity_uq`` refuses, and the server at this revision still names that index as its
insert's conflict target (``ON CONFLICT (org_id, coalesce(member_id, service_account_id), host_kind, label)``), which
PostgreSQL cannot infer from a partial index or one with another column. That revision drops ``agents_identity_uq``
first, splits and merges the agents in batches under the backfill flag, then builds the full key
``(org_id, coalesce(member_id, service_account_id), host_kind, device_id) NULLS NOT DISTINCT`` concurrently and drops
``agents_device_uq``.

1. **``agents.device_id``** (nullable), in ``agents_history`` too: the device or connector (a ``devices`` row of kind
   ``local``, ``cloud`` or ``connector``) the agent runs on; null for an integrating system's agent on no device, and
   for every agent until the split fills it. Only the catalog changes: no row is rewritten and no version ends.
2. **``agents_device_id_fk``** ``(org_id, device_id) REFERENCES devices (org_id, id)``, added ``NOT VALID`` and
   validated after the commit (every row is null, so the scan finds nothing to check).
3. **``agents_device_uq``** ``(org_id, coalesce(member_id, service_account_id), host_kind, device_id) WHERE device_id
   IS NOT NULL``, unique, built concurrently after the commit: at most one agent per person or service account, host
   kind and device as soon as a device is set, and the lookup that finds it. The server at this revision sets no
   device, so no insert of it can collide. A server that sets one names ``ON CONFLICT (org_id, coalesce(member_id,
   service_account_id), host_kind, device_id) WHERE device_id IS NOT NULL``, which infers this index now and the full
   key after the split.

The revision first locks ``agents`` and its history in ``ACCESS EXCLUSIVE`` mode, then ``devices`` in ``SHARE ROW
EXCLUSIVE`` mode, which the new foreign key needs, each with ``NOWAIT``, retried every 50 ms for at most 30 seconds:
it never waits for a lock while it holds one, and no request queues behind a lock it waits for. Row-level security,
the policies and the grants of ``agents`` stay as they are.

Revision ID: 0056
Revises: 0055
Create Date: 2026-12-23
"""

from baton_ddl import Column, ConcurrentIndex, ValidatedLater, execute, forward_only

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

LOCKS = r"""
-- Every lock first, in one order, each with NOWAIT; a busy table releases what the attempt took (the block's savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.agents, baton.agents_history IN ACCESS EXCLUSIVE MODE NOWAIT;
      LOCK TABLE baton.devices IN SHARE ROW EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0056 found its tables busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

DEVICE = LATER.columns("agents", [Column("device_id", "uuid")]) + LATER.foreign_keys(
    "agents", [("device_id", "devices")]
)

VALIDATIONS = tuple(LATER.validations)

CONCURRENT_INDEXES = (
    # one agent per person or service account, host kind and device (R46.9); the lookup by device
    ConcurrentIndex(
        "agents_device_uq",
        "agents",
        "(org_id, coalesce(member_id, service_account_id), host_kind, device_id)",
        "device_id IS NOT NULL",
        unique=True,
    ),
)


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + DEVICE)


def downgrade() -> None:
    forward_only()
