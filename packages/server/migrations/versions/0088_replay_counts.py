# The DDL follows docs/architecture/data-model.md, "Execution" (replay_counts) and "Retention, partitions and
# erasure".
"""The events each device replayed on a UTC day of database time, so every replica counts one device's replays of
its outage buffer to the same 10,000 a day (contracts/hooks.md, "Replay").

Phase: expand; nothing to contract. The running version neither reads nor writes the new table; the server that
counts a replay's events in its own unit, and refuses a device already at 10,000, ships with this revision.

1. **``replay_counts``**, a new tenant table: one row per organization, UTC day of database time and device, its
   ``events`` the events the device's replays brought that day. The replay reads the device's row of the day on the
   primary key before its events, and adds them after, in its own unit, with one upsert on the primary key
   (``INSERT … ON CONFLICT ON CONSTRAINT replay_counts_pkey DO UPDATE SET events = replay_counts.events +
   EXCLUDED.events RETURNING events``): two replays of one device at once both count, the second waiting for the
   first's row. The key leads with the organization and the day, so the hourly cleanup of the days before yesterday
   reads only the rows it removes; the reads by device give all three columns. A foreign key to ``devices``: no count
   of a device the organization does not have. Not tracked in history: a limit, not a record. Row-level security
   with the tenant policy; ``baton_app`` selects, inserts, updates and deletes, ``baton_readonly`` selects. A device
   id makes a row pseudonymous personal data: the member's erasure deletes her devices' rows, and the cleanup the
   others within two days.

**Locks.** The foreign key takes ``SHARE ROW EXCLUSIVE`` on ``devices``, which every device write conflicts with.
The revision first asks for it with ``NOWAIT``, retried every 50 ms for at most 30 seconds: while a transaction of
the running version writes a device, the revision waits without a queued lock request, so device writes and reads go
on meanwhile, and requests wait only while it holds the lock (one catalog change). After 30 seconds of a busy table it
fails, and the next ``alembic upgrade`` repeats it.

**Forward fix.** ``DROP TABLE baton.replay_counts`` by a later revision, once no server reads it: the counts only
bound replays within a day, and a server without them falls back to its in-process bucket per replica. A key or
check that proves wrong is changed by a new revision on the table's few days of rows.

Revision ID: 0088
Revises: 0087
Create Date: 2026-12-25
"""

from baton_ddl import app_grants, execute, forward_only, tenant_tables

revision = "0088"
down_revision = "0087"
branch_labels = None
depends_on = None

LOCKS = r"""
-- The lock first, with NOWAIT; a busy table releases what the attempt took (the savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.devices IN SHARE ROW EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0088 found devices busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

COUNTS = r"""
CREATE TABLE baton.replay_counts (    -- not tracked in history: a limit, not a record
  org_id    uuid NOT NULL,
  device_id uuid NOT NULL,
  day       date NOT NULL,                           -- the UTC day of database time the device replayed the events
  events    integer NOT NULL CHECK (events >= 1),     -- the events its replays brought that day
  -- the replay's read of the device's day and its upsert; the hourly cleanup's days before yesterday (org_id, day <)
  CONSTRAINT replay_counts_pkey PRIMARY KEY (org_id, day, device_id),
  FOREIGN KEY (org_id, device_id) REFERENCES baton.devices (org_id, id)
);
"""


def upgrade() -> None:
    # Reviewed 2026-12-25: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + COUNTS + tenant_tables(["replay_counts"]) + app_grants(["replay_counts"]))


def downgrade() -> None:
    forward_only()
