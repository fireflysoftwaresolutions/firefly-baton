"""Lookups of results by commit, file and producing session, and of retracted trace edges (data-model.md, "Ledger";
ADR 0012).

Phase: expand; nothing to contract.

A commit or file result is found by its git object id (a walk from ``commit:<sha>`` or ``file:<blob hash>``, a
commit prefix the CLI was given, a repository path), and a session's commits are listed for the pull request check.
Those values live in ``details``, and ``->>`` is not leakproof, so under the tenant policy no index on a ``details``
expression can serve them. Stored generated columns hold them as plain text instead: ``commit_sha`` of a commit,
``file_path`` and ``file_hash`` of a file, ``COLLATE "C"`` so a prefix is the byte range an index scans. The indexes
are partial (only rows that have the value) and the session index lists a session's results in recording order.

A ``baton:retracts`` edge names the edge it corrects by id (``to_type`` ``edge``, ``to_id`` the edge's UUID), and the
walk never follows a retracted edge. ``trace_edges_retracts_ix`` holds only retractions, so the walk reads an
organization's few retractions from it instead of every edge.

Adding stored generated columns rewrites the table under its lock and the indexes are plain ``CREATE INDEX``, as
revision 0014 explains: pyfly's migration environment holds one transaction for every revision, where
``CONCURRENTLY`` cannot run, and no deployment has rows in this table yet.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-21
"""

from baton_ddl import execute, forward_only

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

LOOKUPS = """
ALTER TABLE baton.results
  ADD COLUMN commit_sha text COLLATE "C"
    GENERATED ALWAYS AS (CASE WHEN kind = 'commit' THEN details ->> 'sha' END) STORED,
  ADD COLUMN file_path text COLLATE "C"
    GENERATED ALWAYS AS (CASE WHEN kind = 'file' THEN details ->> 'path' END) STORED,
  ADD COLUMN file_hash text COLLATE "C"
    GENERATED ALWAYS AS (CASE WHEN kind = 'file' THEN details ->> 'content_hash' END) STORED;

CREATE INDEX results_commit_ix ON baton.results (org_id, commit_sha, recorded_at DESC)
  WHERE commit_sha IS NOT NULL;
CREATE INDEX results_file_path_ix ON baton.results (org_id, file_path, recorded_at DESC)
  WHERE file_path IS NOT NULL;
CREATE INDEX results_file_hash_ix ON baton.results (org_id, file_hash, recorded_at DESC)
  WHERE file_hash IS NOT NULL;
CREATE INDEX results_session_ix ON baton.results (org_id, session_id, recorded_at, id)
  WHERE session_id IS NOT NULL;
CREATE INDEX trace_edges_retracts_ix ON baton.trace_edges (org_id, to_id)
  WHERE relation = 'baton:retracts';
"""


def upgrade() -> None:
    execute(LOOKUPS)


def downgrade() -> None:
    forward_only()
