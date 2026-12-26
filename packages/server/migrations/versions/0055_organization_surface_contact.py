# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Identity and access" (organizations).
"""Whom a surface-disabled refusal names to an active member's agent (D521): the organization's ``surface_contact``
setting and its text.

Phase: expand; nothing to contract. The running version reads ``organizations`` through the columns its model lists
and inserts organizations without these two, which then name nobody; the version that reads and writes them ships
with this revision or after it.

1. **``organizations.surface_contact``**: ``nobody`` (the default), ``admins`` or ``text``
   (``organizations_surface_contact_ck``). ``NOT NULL`` with a constant default, so only the catalog changes and no
   row is rewritten.
2. **``organizations.surface_contact_text``**: the admins' own whom-to-ask text, null unless the setting is ``text``
   (``organizations_surface_contact_text_set_ck``). ``organizations_surface_contact_text_ck`` holds what SQL can of
   ``SurfaceContact.text``: 1 to 200 characters; no control character (Unicode ``Cc``: U+0001 to U+001F and U+007F to
   U+009F), no line or paragraph separator (U+2028, U+2029) and no bidirectional control (U+202A to U+202E, U+2066 to
   U+2069) anywhere; and trimmed, so it neither starts nor ends with a space separator (Unicode ``Zs``) or the byte
   order mark (U+FEFF). That is what Python's ``str.strip()`` leaves, since every other character it strips is a
   control or a separator refused anywhere in the text, less a byte order mark at either end, which
   ``SurfaceContact.text`` and ``SurfaceContactWrite`` refuse too. The server answers 422 ``validation`` before a
   write reaches them.

Both columns go to ``organizations_history`` too, by type alone: a version ended before this revision has neither.
The three checks are added ``NOT VALID`` and validated after the commit. Row-level security, the policies and the
grants of ``organizations`` stay as they are: the columns follow the table's.

The revision first locks ``organizations`` and its history in ``ACCESS EXCLUSIVE`` mode with ``NOWAIT``, retried
every 50 ms for at most 30 seconds, then holds them only while the catalog changes: it never waits for a lock while
it holds one, and no request queues behind a lock it waits for.

Revision ID: 0055
Revises: 0054
Create Date: 2026-12-23
"""

from baton_ddl import Column, ValidatedLater, execute, forward_only

revision = "0055"
down_revision = "0054"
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
      LOCK TABLE baton.organizations, baton.organizations_history IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0055 found its tables busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

REFUSED_ANYWHERE = r"[\u0001-\u001f\u007f-\u009f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
"""Controls (``Cc``), the line and paragraph separators, and the bidirectional embeddings, overrides and isolates."""

EDGES = r"[\u0020\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000\ufeff]"
"""Every space separator (``Zs``) and the byte order mark: a trimmed text neither starts nor ends with one."""

SURFACE_CONTACT = LATER.columns(
    "organizations",
    [
        Column(
            "surface_contact",
            "text",
            "NOT NULL DEFAULT 'nobody' CONSTRAINT organizations_surface_contact_ck "
            "CHECK (surface_contact IN ('nobody', 'admins', 'text'))",
        ),
        Column(
            "surface_contact_text",
            "text",
            "CONSTRAINT organizations_surface_contact_text_ck CHECK (char_length(surface_contact_text) BETWEEN 1 AND 200 "
            f"AND surface_contact_text !~ '{REFUSED_ANYWHERE}' "
            f"AND surface_contact_text !~ '^{EDGES}|{EDGES}$')",
        ),
    ],
) + LATER.check(
    "organizations",
    "organizations_surface_contact_text_set_ck",
    "(surface_contact = 'text') = (surface_contact_text IS NOT NULL)",
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + SURFACE_CONTACT)


def downgrade() -> None:
    forward_only()
