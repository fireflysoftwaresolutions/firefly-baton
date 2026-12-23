"""Data requests keep the export they produced until its download (D55), and their reads get their indexes.

Phase: expand; nothing to contract. ``data_requests`` holds rows the running version writes, so:

1. ``artifact bytea`` (nullable, no default): the export's UTF-8 JSON document until the download takes it or the
   24-hour window ends. Adding it changes the catalog only (no rewrite, no scan); ``data_requests_artifact_ck``
   (an artifact belongs to an export only) is added ``NOT VALID`` and validated after the commit. ``ACCESS
   EXCLUSIVE`` is held for that moment only, with a lock timeout, so a long transaction on the table makes the
   revision fail and be retried rather than queue the table's reads and writes behind it.
2. Four indexes, built concurrently after the commit (``env.py``), so writes go on while they build:
   ``data_requests_open_uq`` (one open request of each kind per member: of two concurrent asks, the second fails
   on it and answers 409), ``data_requests_created_ix`` and ``data_requests_member_ix`` (listDataRequests, newest
   first then id, for an admin and for one member), and ``data_requests_due_ix`` (the job's exports to run,
   approved erasures and download windows to end, oldest first).

The previous version never refused a second open request of a kind, so a database where one member has two would
fail the unique build with the duplicated key; the build is retried by the next ``alembic upgrade`` (an invalid
leftover is dropped first) once a data revision has refused all but the oldest of them.

Revision ID: 0050
Revises: 0049
Create Date: 2026-12-22
"""

from baton_ddl import Column, ConcurrentIndex, ValidatedLater, execute, forward_only

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

ARTIFACT = LATER.plain_columns(
    "data_requests",
    [Column("artifact", "bytea", "CONSTRAINT data_requests_artifact_ck CHECK (artifact IS NULL OR kind = 'export')")],
)

VALIDATIONS = tuple(LATER.validations)

OPEN = "state IN ('requested', 'approved', 'running')"

CONCURRENT_INDEXES = (
    ConcurrentIndex("data_requests_open_uq", "data_requests", "(org_id, member_id, kind)", OPEN, unique=True),
    ConcurrentIndex("data_requests_created_ix", "data_requests", "(org_id, created_at DESC, id)"),
    ConcurrentIndex("data_requests_member_ix", "data_requests", "(org_id, member_id, created_at DESC, id)"),
    ConcurrentIndex(
        "data_requests_due_ix",
        "data_requests",
        "(org_id, created_at, id)",
        "state IN ('requested', 'approved') OR download_until IS NOT NULL",
    ),
)


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute("SET LOCAL lock_timeout = '5s';\n" + ARTIFACT)


def downgrade() -> None:
    forward_only()
