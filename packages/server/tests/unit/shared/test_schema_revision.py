"""The schema the code was built for (``SCHEMA_REVISION``) is the head of ``packages/server/migrations``, and a
database is behind it only at a smaller revision: one ahead (a newer release's expand step) is not."""

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from baton_server.shared.persistence.schema_readiness import SCHEMA_REVISION, behind

ALEMBIC_INI = Path(__file__).resolve().parents[3] / "alembic.ini"


def test_the_codes_schema_revision_is_the_migrations_one_head_in_a_line_of_four_digit_ids() -> None:
    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    revisions = [revision.revision for revision in script.walk_revisions()]
    assert script.get_heads() == [SCHEMA_REVISION], "bump SCHEMA_REVISION with every new migration"
    assert all(len(revision) == 4 and revision.isdigit() for revision in revisions)
    assert sorted(revisions) == [f"{n:04d}" for n in range(1, len(revisions) + 1)]


@pytest.mark.parametrize(
    ("database", "code", "expected"),
    [(None, "0045", True), ("0044", "0045", True), ("0045", "0045", False), ("0046", "0045", False)],
)
def test_a_database_is_behind_only_below_the_codes_revision(database: str | None, code: str, expected: bool) -> None:
    assert behind(database, code) is expected
