# The DDL follows docs/architecture/data-model.md, "Identity and access" (organizations).
"""``organizations.surface_contact_text`` refuses in SQL what the server refuses, but for unassigned code points
(the Security engineer's surface-text hardening, D609).

Phase: expand; nothing to contract. The server at this revision refuses the same characters before a write reaches
the table (``contact_text``, 422 ``validation``); one at 0059 refused fewer, so a text it would write with one of the
newly refused characters now fails on the check instead of being stored.

``organizations_surface_contact_text_ck`` is replaced, under the same name: 1 to 200 characters, trimmed (no space
separator, Unicode ``Zs``, or byte order mark at either end, as revision 0055 has it), and none of the code points
``SurfaceContact.text`` refuses anywhere at Unicode 15.1 but the unassigned ones: every control (``Cc``), format
character (``Cf``), surrogate (``Cs``), private-use code point (``Co``), line and paragraph separator (``Zl``,
``Zp``) and every other default-ignorable code point (``Default_Ignorable_Code_Point``: the combining grapheme
joiner, the Hangul fillers, the Mongolian free variation selectors, the variation selectors and the tags block),
which make the 30 ranges of ``REFUSED_ANYWHERE``. Revision 0055 refused only the controls, the two separators and the
bidirectional controls, so a zero-width space, a soft hyphen, a word joiner, a variation selector or a tag character
could be stored. Unassigned code points (``Cn``) stay the server's alone: the set changes with each Unicode version,
and a check written today would refuse characters a later Unicode assigns. PostgreSQL text holds neither U+0000 nor
a surrogate, so the first range starts at U+0001 and the surrogates in U+D800 to U+F8FF can never match.

The new check is added ``NOT VALID`` (checked for every new or changed row at once) and validated after the commit
(``VALIDATIONS``), scanning ``organizations`` under ``SHARE UPDATE EXCLUSIVE``; revision 0055's validation of the old
check is retired. The table is locked in ``ACCESS EXCLUSIVE`` mode with ``NOWAIT`` first, retried every 50 ms for at
most 30 seconds, and held only while the catalog changes. A stored text that holds a newly refused character fails
the validation: the column came with revision 0055 in the same release, and the server refused those characters
before it wrote them, so none is expected; such a row is set to a valid text before ``alembic upgrade`` runs again.

Revision ID: 0060
Revises: 0059
Create Date: 2026-12-23
"""

from baton_ddl import ValidatedLater, Validation, execute, forward_only

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

REFUSED_RANGES = (
    (0x0001, 0x001F),
    (0x007F, 0x009F),
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x0600, 0x0605),
    (0x061C, 0x061C),
    (0x06DD, 0x06DD),
    (0x070F, 0x070F),
    (0x0890, 0x0891),
    (0x08E2, 0x08E2),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x200B, 0x200F),
    (0x2028, 0x202E),
    (0x2060, 0x206F),
    (0x3164, 0x3164),
    (0xD800, 0xF8FF),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF0, 0xFFFB),
    (0x110BD, 0x110BD),
    (0x110CD, 0x110CD),
    (0x13430, 0x1343F),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0000, 0xE0FFF),
    (0xF0000, 0xFFFFD),
    (0x100000, 0x10FFFD),
)
"""The code points ``SurfaceContact.text`` refuses anywhere at Unicode 15.1, unassigned ones aside, as inclusive
ranges (the first starts at U+0001: PostgreSQL text holds no U+0000)."""


def _escape(code_point: int) -> str:
    return f"\\u{code_point:04x}" if code_point <= 0xFFFF else f"\\U{code_point:08x}"


REFUSED_ANYWHERE = (
    "["
    + "".join(_escape(low) if low == high else f"{_escape(low)}-{_escape(high)}" for low, high in REFUSED_RANGES)
    + "]"
)
"""The refused ranges as one bracket expression of PostgreSQL's regular expressions."""

EDGES = r"[\u0020\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000\ufeff]"
"""Every space separator (``Zs``) and the byte order mark, as revision 0055 has it: a trimmed text neither starts nor
ends with one (every other ``str.isspace`` character is refused anywhere)."""

LOCKS = r"""
-- The lock first, with NOWAIT; a busy table releases what the attempt took (the block's savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.organizations IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0060 found organizations busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

CHECK = "ALTER TABLE baton.organizations DROP CONSTRAINT organizations_surface_contact_text_ck;\n" + LATER.check(
    "organizations",
    "organizations_surface_contact_text_ck",
    "char_length(surface_contact_text) BETWEEN 1 AND 200 "
    f"AND surface_contact_text !~ '{REFUSED_ANYWHERE}' "
    f"AND surface_contact_text !~ '^{EDGES}|{EDGES}$'",
)

VALIDATIONS = tuple(LATER.validations)

RETIRED_VALIDATIONS = (Validation("organizations", "organizations_surface_contact_text_ck"),)
"""Revision 0055's validation of the check this one replaces; ``VALIDATIONS`` declares the new one under its name."""


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + CHECK)


def downgrade() -> None:
    forward_only()
