"""Claims on documents written before revision 0025 are advisory, as every claim on a document, a part or a dataset
is (D90): the data that lets ``claims_enforcement_ck`` be validated.

Phase: migrate (data). Revision 0025 added ``claims.enforcement`` with the default ``enforced`` and
``claims_enforcement_ck`` ``NOT VALID``, so every row written since is checked; a claim of kind ``doc`` written before
it kept the default, although no hook can stop an edit of a document made outside baton. Once per organization, under
``baton.history_backfill`` (revision 0034), those rows are marked ``advisory`` in place: no new version, no journal
entry, since the claim was advisory in every version it had. The rows are few (claims on documents of a release
before 0025), so one statement per organization does it; the revision then asserts that no row of any organization
fails the check, and fails otherwise. Revision 0039 validates the check.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-21
"""

from baton_ddl import execute, forward_only

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None

ADVISORY = r"""
DO $advisory$
DECLARE
  o uuid;
  missing bigint;
BEGIN
  PERFORM set_config('baton.history_backfill', 'on', true);
  FOR o IN SELECT baton.baton_organizations() LOOP
    PERFORM set_config('baton.org_id', o::text, true);
    UPDATE baton.claims c SET enforcement = 'advisory'
     WHERE c.org_id = o AND c.kind IN ('doc', 'doc_part', 'dataset') AND c.enforcement <> 'advisory';
    SELECT count(*) INTO missing FROM baton.claims c
     WHERE c.org_id = o AND NOT (c.enforcement = 'advisory' OR c.kind NOT IN ('doc', 'doc_part', 'dataset'));
    IF missing > 0 THEN
      RAISE EXCEPTION 'organization %: % claims fail claims_enforcement_ck', o, missing;
    END IF;
  END LOOP;
  PERFORM set_config('baton.org_id', '', true);
END $advisory$;
"""


def upgrade() -> None:
    # the position check of the claims it marks runs at commit, while the backfill flag is still on
    execute(ADVISORY)


def downgrade() -> None:
    forward_only()
