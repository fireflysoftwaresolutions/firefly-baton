"""Revision 0060 on a database at 0059 with an organization whose contact text is set: ``organizations_surface_contact_
text_ck`` is replaced and valid, and refuses exactly what the server refuses anywhere in a contact text but the
unassigned code points: every code point of categories Cc, Cf, Cs, Co, Zl and Zp and every default-ignorable one, at
Unicode 15.1. The set is built here from ``unicodedata`` and the server's own list of default-ignorable ranges; each
of the revision's 30 ranges is tried at both ends and inside, and the code points just outside them are stored.
"""

from __future__ import annotations

import importlib.util
import sys
import unicodedata
import uuid
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import asyncpg
import pytest

from baton_server.shared.kernel.text import INVISIBLE_RANGES
from packages.server.tests.integration.conftest import BatonDatabase, create_organization, migrate

BEFORE = "0059"
REVISION = (
    Path(__file__).parents[2] / "migrations" / "versions" / "0060_surface_contact_text_refuses_hidden_characters.py"
)
REFUSED_CATEGORIES = {"Cc", "Cf", "Cs", "Co", "Zl", "Zp"}
"""What ``SurfaceContact.text`` refuses anywhere by category, unassigned code points (``Cn``) aside."""


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = sys.modules.setdefault(name, importlib.util.module_from_spec(spec))
    spec.loader.exec_module(module)
    return module


def revision() -> ModuleType:
    """The revision's module, with the migrations' helpers it imports, as env.py runs them."""
    _load("baton_ddl", REVISION.parents[1] / "baton_ddl.py")
    return _load("revision_0060", REVISION)


def refused() -> set[int]:
    """The code points the server refuses anywhere in a contact text, but the unassigned ones."""
    invisible = {code_point for hidden in INVISIBLE_RANGES for code_point in hidden}
    return {
        code_point
        for code_point in range(0x110000)
        if unicodedata.category(chr(code_point)) in REFUSED_CATEGORIES or code_point in invisible
    }


def ranges(code_points: set[int]) -> list[tuple[int, int]]:
    found: list[tuple[int, int]] = []
    for code_point in sorted(code_points):
        if found and found[-1][1] == code_point - 1:
            found[-1] = (found[-1][0], code_point)
        else:
            found.append((code_point, code_point))
    return found


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, uuid.UUID]:
    database = database_factory("baton_revision_0060", BEFORE)
    org = database.run(create_organization(database))

    async def set_text() -> None:
        async with database.transaction("baton_app", org.id) as connection:
            await connection.execute(
                "UPDATE baton.organizations SET surface_contact = 'text', surface_contact_text = 'Ask Ana in #ops' "
                "WHERE id = $1",
                org.id,
            )

    database.run(set_text())
    migrate(database, "0060")
    return database, org.id


async def stored(connection: asyncpg.Connection, org_id: uuid.UUID, text: str) -> bool:
    """Whether ``text`` can be the organization's contact text (tried in a savepoint, then undone); a refusal must be
    the contact text's check."""
    refused_by = None
    savepoint = connection.transaction()
    await savepoint.start()
    try:
        await connection.execute(
            "UPDATE baton.organizations SET surface_contact = 'text', surface_contact_text = $2 WHERE id = $1",
            org_id,
            text,
        )
    except asyncpg.CheckViolationError as error:
        refused_by = error.as_dict().get("constraint_name")
    finally:
        await savepoint.rollback()
    assert refused_by in (None, "organizations_surface_contact_text_ck")
    return refused_by is None


def test_the_revisions_ranges_are_what_the_server_refuses_at_unicode_15_1() -> None:
    assert unicodedata.unidata_version == "15.1.0"
    expected = ranges(refused() - {0})  # PostgreSQL text holds no U+0000
    assert list(revision().REFUSED_RANGES) == expected
    assert len(expected) == 30


async def test_the_check_is_replaced_and_valid_and_keeps_the_stored_text(
    upgraded: tuple[BatonDatabase, uuid.UUID],
) -> None:
    database, org_id = upgraded
    async with database.connect() as connection:
        row = await connection.fetchrow(
            "SELECT c.convalidated, pg_get_constraintdef(c.oid) AS definition FROM pg_constraint c "
            "WHERE c.conrelid = 'baton.organizations'::regclass AND c.conname = 'organizations_surface_contact_text_ck'"
        )
        text = await connection.fetchval("SELECT surface_contact_text FROM baton.organizations WHERE id = $1", org_id)
    assert row is not None
    assert row["convalidated"] is True
    assert "\\U000e0000-\\U000e0fff" in row["definition"]
    assert text == "Ask Ana in #ops"


async def test_every_refused_range_is_refused_at_both_ends_and_inside_and_its_neighbors_are_stored(
    upgraded: tuple[BatonDatabase, uuid.UUID],
) -> None:
    database, org_id = upgraded
    every = refused()
    expected = ranges(every - {0})  # from unicodedata, not from the revision
    tried: dict[int, bool] = {}
    async with database.connect() as connection:
        transaction = connection.transaction()
        await transaction.start()
        try:
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org_id))  # for its history
            for low, high in expected:
                for code_point in sorted({low - 1, low, (low + high) // 2, high, high + 1}):
                    if code_point == 0 or 0xD800 <= code_point <= 0xDFFF:
                        continue  # PostgreSQL text holds neither, and a surrogate cannot be sent as UTF-8
                    tried[code_point] = await stored(connection, org_id, f"Ask{chr(code_point)}Ana")
            unassigned = await stored(connection, org_id, "Ask\u0378Ana")  # Cn: refused by the server alone
        finally:
            await transaction.rollback()

    wrong = {
        f"U+{code_point:04X}": allowed for code_point, allowed in tried.items() if allowed == (code_point in every)
    }
    assert wrong == {}
    inside = {
        code_point
        for low, high in expected
        for code_point in (low, (low + high) // 2, high)
        if not 0xD800 <= code_point <= 0xDFFF
    }
    assert {code_point for code_point, allowed in tried.items() if not allowed} == inside  # each end and middle
    assert len(tried) - len(inside) == 2 * 30 - 1  # and just outside each range (U+0000 aside)
    assert unassigned is True


@pytest.mark.parametrize(
    ("text", "allowed"),
    [
        ("\u00a0Ask Ana", False),
        ("Ask Ana\u3000", False),
        ("\ufeffAsk Ana", False),
        ("Ask\u00a0Ana", True),
        ("", False),
        ("A" * 200, True),
        ("A" * 201, False),
    ],
)
async def test_the_text_stays_trimmed_and_of_1_to_200_characters(
    upgraded: tuple[BatonDatabase, uuid.UUID], text: str, allowed: bool
) -> None:
    database, org_id = upgraded
    async with database.connect() as connection:
        transaction = connection.transaction()
        await transaction.start()
        try:
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org_id))  # for its history
            result = await stored(connection, org_id, text)
        finally:
            await transaction.rollback()
    assert result is allowed
