"""Fill what revisions 0029 to 0033 added for the rows that existed before them (ADR 0044, ADR 0045, ADR 0046).

Phase: migrate (data). Once per organization (``baton_organizations()``, the organization set for its rows, since
row-level security is forced for the owner too), under ``baton.history_backfill`` (revision 0034), so every row keeps
the version it had and no journal entry is needed. The work is ``baton_backfill_plans_and_teams(batch)``, a procedure
(``baton_ddl.PLANS_AND_TEAMS_BACKFILL``) this revision creates, calls outside its own transaction
(``autocommit_block``) and drops: it commits every batch of at most ``batch`` rows, so no row stays locked longer than
its batch while the running version goes on writing. A procedure that commits cannot pin its ``search_path``, so it
lives only while it runs, and every name in it is qualified:

1. **Board rank:** every work item without one gets the next key of ``work_item_rank_seq`` in the order the item
   list had (priority, then creation, then id), so the board shows that order until someone moves a card.
2. **Watchers:** every ``watchers`` row becomes an ``informed`` row of ``work_item_roles`` with the watcher's time
   and version (the work repository writes both tables until ``watchers`` is dropped).
3. **Milestones:** each project's non-empty ``milestone`` text becomes an open milestone of that name (NFC, at most
   100 characters), as ``ProjectUpdate.milestone`` and the devkit import create one.
4. **Plan owners:** each plan but ADR and doc plans gets an owner: the author of its first revision, else its
   approver, else the organization's first active admin by id.
5. **Archived projects:** ``archived_from_status`` is ``active``, the status unarchive returns them to.
6. **Lessons:** ``recorded_at`` is the creation for lessons recorded in baton and the devkit record's first day
   (UTC) for imported ones, whose ``imported_at`` is their creation in baton.
7. **Dataset versions:** ``dataset_key`` is the canonical text of each ``dataset_version`` result's dataset.

Each step touches only the rows it has not filled yet, so a run that stopped half way is finished by the next one;
the last transaction asserts every result per organization and fails the revision otherwise, which leaves it
unapplied for the next ``alembic upgrade``. ``work_items_board_rank_ck`` is validated after the commit.

**Contract, in the release after this one:** the revision that adds ``plans_owner_ck`` and ``projects_archive_ck``
and drops ``watchers`` and ``projects.milestone`` first runs this backfill again, as :func:`upgrade` does (create
``PLANS_AND_TEAMS_BACKFILL``, call it in an ``autocommit_block``, drop it), since the previous version kept writing
watchers, milestone texts and plans without an owner while this release rolled out; then it adds the checks.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-21
"""

from alembic import context, op
from baton_ddl import PLANS_AND_TEAMS_BACKFILL, Validation, execute, execute_outside_transaction, forward_only

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

VALIDATIONS = (Validation("work_items", "work_items_board_rank_ck"),)


BATCH = 1000
"""Rows per transaction of the backfill, unless ``alembic -x backfill_batch=<n>`` names another (the suite runs it a
row at a time, so every step crosses its batches)."""


def upgrade() -> None:
    batch = int(context.get_x_argument(as_dictionary=True).get("backfill_batch", BATCH))
    execute(PLANS_AND_TEAMS_BACKFILL)
    # the batches commit on their own, outside this revision's transaction (env.py runs each revision in its own)
    with op.get_context().autocommit_block():
        execute_outside_transaction(f"CALL baton.baton_backfill_plans_and_teams({batch})")
    execute("DROP PROCEDURE baton.baton_backfill_plans_and_teams(integer);\n")


def downgrade() -> None:
    forward_only()
