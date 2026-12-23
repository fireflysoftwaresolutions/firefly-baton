"""Revision 0055 on a database at 0054 that holds an organization: whom a surface-disabled refusal names (D521).

1. Every organization names nobody until an admin chooses, the organizations the running version adds after the
   upgrade too; the three checks are valid after the upgrade, and the history keeps each earlier setting.
2. The setting is ``nobody``, ``admins`` or ``text``, and the text is set exactly when the setting is ``text``.
3. The text is one trimmed line of 1 to 200 characters with no control character, no line or paragraph separator and
   no bidirectional control (U+202A to U+202E, U+2066 to U+2069), as ``SurfaceContact.text`` says: it neither starts
   nor ends with a space separator (every ``Zs`` character Python's ``unicodedata`` knows) or a byte order mark.
4. The revision takes its two tables with ``NOWAIT`` and retries: a transaction of the running version that read the
   history and then writes the organization still commits while the revision waits.
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
import sys
import unicodedata
import uuid
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import (
    SERVER_PACKAGE,
    BatonDatabase,
    Organization,
    create_organization,
    migrate,
)

BEFORE = "0054"

CHECKS = {
    "organizations_surface_contact_ck",
    "organizations_surface_contact_text_ck",
    "organizations_surface_contact_text_set_ck",
}

SET_CONTACT = (
    "UPDATE baton.organizations SET surface_contact = $2, surface_contact_text = $3, version = version + 1 "
    "WHERE id = $1"
)


@dataclasses.dataclass(frozen=True)
class Upgraded:
    database: BatonDatabase
    org: Organization


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> Upgraded:
    database = database_factory("baton_revision_0055", BEFORE)
    org = database.run(create_organization(database))
    migrate(database, "0055")
    return Upgraded(database, org)


async def contact_of(database: BatonDatabase, org_id: uuid.UUID) -> tuple[str, str | None]:
    async with database.transaction("baton_readonly", org_id, journaled=False) as connection:
        row = await connection.fetchrow(
            "SELECT surface_contact, surface_contact_text FROM baton.organizations WHERE id = $1", org_id
        )
    assert row is not None
    return row["surface_contact"], row["surface_contact_text"]


# -- the default, the checks and the history ------------------------------------------------------------------------
async def test_an_organization_names_nobody_until_an_admin_chooses_and_the_checks_are_valid(
    upgraded: Upgraded, make_organization: Any
) -> None:
    added_after = await make_organization(upgraded.database)  # the running version's insert names neither column
    async with upgraded.database.connect() as connection:
        checks = await connection.fetch(
            "SELECT c.conname, c.convalidated FROM pg_constraint c "
            "WHERE c.conrelid = 'baton.organizations'::regclass AND c.conname LIKE 'organizations_surface_contact%'"
        )
        history = await connection.fetch(
            "SELECT attname, format_type(atttypid, atttypmod) AS type, attnotnull FROM pg_attribute "
            "WHERE attrelid = 'baton.organizations_history'::regclass AND attname LIKE 'surface_contact%' "
            "AND NOT attisdropped ORDER BY attname"
        )

    assert await contact_of(upgraded.database, upgraded.org.id) == ("nobody", None)
    assert await contact_of(upgraded.database, added_after.id) == ("nobody", None)
    assert {row["conname"]: row["convalidated"] for row in checks} == dict.fromkeys(CHECKS, True)
    assert [(row["attname"], row["type"], row["attnotnull"]) for row in history] == [
        ("surface_contact", "text", False),
        ("surface_contact_text", "text", False),
    ]


async def test_the_history_keeps_the_text_an_admin_replaced_with_admins(
    upgraded: Upgraded, make_organization: Any
) -> None:
    org = await make_organization(upgraded.database)
    text = "Ask the IT service desk in #it-help"
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(SET_CONTACT, org.id, "text", text)
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(SET_CONTACT, org.id, "admins", None)
    async with upgraded.database.transaction("baton_readonly", org.id, journaled=False) as connection:
        versions = await connection.fetch(
            "SELECT version, surface_contact, surface_contact_text FROM baton.organizations_history "
            "WHERE id = $1 ORDER BY version",
            org.id,
        )

    assert await contact_of(upgraded.database, org.id) == ("admins", None)
    assert [(row["version"], row["surface_contact"], row["surface_contact_text"]) for row in versions] == [
        (1, "nobody", None),
        (2, "text", text),
    ]


# -- the setting and its text ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("setting", "text", "refused"),
    [
        pytest.param("text", None, "organizations_surface_contact_text_set_ck", id="text without a text"),
        pytest.param("nobody", "Ask the desk", "organizations_surface_contact_text_set_ck", id="a text with nobody"),
        pytest.param("admins", "Ask the desk", "organizations_surface_contact_text_set_ck", id="a text with admins"),
        pytest.param("everyone", None, "organizations_surface_contact_ck", id="a setting the contract lacks"),
        pytest.param("Nobody", None, "organizations_surface_contact_ck", id="a setting in another case"),
    ],
)
async def test_the_setting_is_one_of_three_and_the_text_goes_only_with_text(
    upgraded: Upgraded, setting: str, text: str | None, refused: str
) -> None:
    org = upgraded.org
    async with upgraded.database.transaction("baton_app", org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.CheckViolationError, match=refused):
            await connection.execute(SET_CONTACT, org.id, setting, text)


async def test_the_setting_is_never_null(upgraded: Upgraded) -> None:
    org = upgraded.org
    async with upgraded.database.transaction("baton_app", org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.NotNullViolationError, match="surface_contact"):
            await connection.execute(SET_CONTACT, org.id, None, None)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", id="empty"),
        pytest.param("x" * 201, id="201 characters"),
        pytest.param("Ask the desk\nor the office", id="a newline"),
        pytest.param("Ask the desk\r", id="a carriage return"),
        pytest.param("Ask\tthe desk", id="a tab"),
        pytest.param("Ask\x7fthe desk", id="delete"),
        pytest.param("Ask\x85the desk", id="next line, a C1 control"),
        pytest.param("Ask\x9fthe desk", id="the last C1 control"),
        pytest.param("Ask the desk\u2028today", id="a line separator"),
        pytest.param("Ask the desk\u2029today", id="a paragraph separator"),
        pytest.param("Ask \u202eksed eht", id="a right-to-left override"),
        pytest.param("Ask the \u202adesk", id="a left-to-right embedding"),
        pytest.param("Ask \u2066the desk\u2069 now", id="an isolate"),
        pytest.param("Ask\x01the desk", id="the first control"),
    ],
)
async def test_a_text_is_one_trimmed_line_of_at_most_200_characters_without_controls(
    upgraded: Upgraded, text: str
) -> None:
    org = upgraded.org
    async with upgraded.database.transaction("baton_app", org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.CheckViolationError, match="organizations_surface_contact_text_ck"):
            await connection.execute(SET_CONTACT, org.id, "text", text)


EDGES = [chr(c) for c in range(0x110000) if unicodedata.category(chr(c)) == "Zs"] + ["\ufeff"]
"""Every space separator and the byte order mark: what a trimmed text neither starts nor ends with."""


@pytest.mark.parametrize("end", ["start", "end"])
@pytest.mark.parametrize("edge", EDGES, ids=[f"U+{ord(edge):04X}" for edge in EDGES])
async def test_a_text_neither_starts_nor_ends_with_a_space_separator_or_a_byte_order_mark(
    upgraded: Upgraded, edge: str, end: str
) -> None:
    text = edge + "Ask the desk" if end == "start" else "Ask the desk" + edge
    org = upgraded.org
    async with upgraded.database.transaction("baton_app", org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.CheckViolationError, match="organizations_surface_contact_text_ck"):
            await connection.execute(SET_CONTACT, org.id, "text", text)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("?", id="one character"),
        pytest.param("é" * 200, id="200 characters of two bytes each"),
        pytest.param("Servicio de TI \u2014 ext.\u00a04410, Mo\u2013Fr", id="a no-break space and dashes inside"),
        pytest.param("Ask the research desk 研究台 or #help", id="other scripts"),
        pytest.param("Desk hours 9\u202f\u2013\u202f17", id="narrow no-break spaces, past the overrides"),
    ],
)
async def test_a_text_within_the_rules_is_kept_as_written(
    upgraded: Upgraded, make_organization: Any, text: str
) -> None:
    org = await make_organization(upgraded.database)
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(SET_CONTACT, org.id, "text", text)

    assert await contact_of(upgraded.database, org.id) == ("text", text)


# -- the revision beside the running version ------------------------------------------------------------------------
async def revision_waits(database: BatonDatabase, deadline: float) -> None:
    """Until the revision's transaction is waiting, for a lock or between its attempts at the locks."""
    loop = asyncio.get_running_loop()
    async with database.connect() as observer:
        while loop.time() < deadline:
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_owner' "
                "AND state = 'active' AND wait_event_type IN ('Lock', 'Timeout')"
            ):
                return
    raise AssertionError("revision 0055 never waited for the running version's transaction")


async def read_history_then_write_while_the_revision_runs(database: BatonDatabase) -> tuple[int | None, str, Any]:
    """A transaction of the running version reads the organization's history (as an as_of read of its settings
    does), the revision starts and waits, the transaction then renames the organization and commits. The revision
    locks ``organizations`` first: one that took it and then waited for the history the transaction holds would
    deadlock with the rename."""
    org = await create_organization(database)
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.fetch("SELECT version FROM baton.organizations_history WHERE id = $1", org.id)
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0055",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        await connection.execute(
            "UPDATE baton.organizations SET name = name || ' (renamed)', version = version + 1 WHERE id = $1", org.id
        )
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
    return revision.returncode, output.decode(errors="replace")[-2000:], version


def test_a_transaction_that_read_the_history_and_writes_the_organization_while_the_revision_runs_still_commits(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0055_locks", BEFORE)

    returncode, output, version = database.run(read_history_then_write_while_the_revision_runs(database))

    assert returncode == 0, output
    assert version == "0055"
