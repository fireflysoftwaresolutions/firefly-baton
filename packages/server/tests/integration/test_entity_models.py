"""The pyfly entity models match the migrated schema: one model per table, and every column with its name, type,
nullability, primary key position and generated flag. A migration that adds a column, or a model that drifts from
it, fails here, not in the first repository call that reads the row. History tables have no models: the as_of
reader reads them with their table's model columns (test_time_travel checks that they keep the same columns).
"""

from __future__ import annotations

import importlib
from typing import Any

import pytest
from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import (
    ARRAY,
    CHAR,
    BigInteger,
    Boolean,
    Column,
    Date,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    Table,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB, TSTZRANGE, TSVECTOR

from baton_server.shared.persistence.types import TextRange

MODEL_MODULES = [
    *(
        f"baton_server.{context}.adapters.persistence.models"
        for context in (
            "identity",
            "portfolio",
            "journal",
            "work",
            "execution",
            "coordination",
            "ledger",
            "handoffs",
            "inbox",
            "knowledge",
            "registry",
            "privacy",
        )
    ),
    "baton_server.shared.persistence.models",
]

CATALOG = """
SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod) AS type, NOT a.attnotnull AS nullable,
       a.attgenerated <> '' AS generated,
       array_position(i.indkey::int2[], a.attnum) AS key_position
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
  LEFT JOIN pg_index i ON i.indrelid = c.oid AND i.indisprimary
 WHERE n.nspname = 'baton' AND c.relkind IN ('r', 'p') AND NOT c.relispartition AND c.relname <> 'alembic_version'
   AND c.relname NOT LIKE '%\\_history'
 ORDER BY c.relname, a.attnum
"""

EXPECTED_TYPES: dict[str, tuple[type, ...]] = {
    "uuid": (Uuid,),
    "text": (Text,),
    "timestamp with time zone": (UtcDateTime,),
    "integer": (Integer,),
    "bigint": (BigInteger,),
    "smallint": (SmallInteger,),
    "boolean": (Boolean,),
    "bytea": (LargeBinary,),
    "jsonb": (JSONB,),
    "date": (Date,),
    "numeric(10,1)": (Numeric,),
    "character(1)": (CHAR,),
    "tstzrange": (TSTZRANGE,),
    "tsvector": (TSVECTOR,),
    "baton.textrange": (TextRange,),
}


def tables() -> dict[str, Table]:
    for module in MODEL_MODULES:
        importlib.import_module(module)
    return {table.name: table for table in Base.metadata.tables.values() if table.schema == "baton"}


def type_matches(column: Column[Any], catalog_type: str) -> bool:
    if catalog_type.endswith("[]"):
        element = EXPECTED_TYPES[catalog_type[:-2]]
        return isinstance(column.type, ARRAY) and isinstance(column.type.item_type, element)
    wanted = EXPECTED_TYPES[catalog_type]
    if isinstance(column.type, SmallInteger | BigInteger) and wanted == (Integer,):
        return False  # Integer's subclasses are other column types
    return isinstance(column.type, wanted)


@pytest.fixture(scope="module")
def catalog(baton: Any) -> dict[str, list[dict[str, Any]]]:
    async def read() -> dict[str, list[dict[str, Any]]]:
        async with baton.connect() as connection:
            rows = await connection.fetch(CATALOG)
        columns: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            columns.setdefault(row["relname"], []).append(dict(row))
        return columns

    return baton.run(read())


def test_every_table_has_one_model_and_every_model_a_table(catalog: dict[str, list[dict[str, Any]]]) -> None:
    assert sorted(tables()) == sorted(catalog)


def test_every_model_column_matches_its_table(catalog: dict[str, list[dict[str, Any]]]) -> None:
    mismatches: list[str] = []
    for name, table in tables().items():
        wanted = catalog[name]
        if [column.name for column in table.columns] != [row["attname"] for row in wanted]:
            mismatches.append(f"{name}: columns {[c.name for c in table.columns]} != {[r['attname'] for r in wanted]}")
            continue
        for column, row in zip(table.columns, wanted, strict=True):
            where = f"{name}.{column.name}"
            if not type_matches(column, row["type"]):
                mismatches.append(f"{where}: {column.type!r} is not {row['type']}")
            if not column.primary_key and column.nullable != row["nullable"]:
                mismatches.append(f"{where}: nullable {column.nullable} != {row['nullable']}")
            if (column.computed is not None) != row["generated"]:
                mismatches.append(f"{where}: generated {column.computed is not None} != {row['generated']}")
        keys = [column.name for column in table.primary_key.columns]
        positioned = [row for row in wanted if row["key_position"] is not None]  # int2vector positions start at 0
        catalog_keys = [row["attname"] for row in sorted(positioned, key=lambda r: r["key_position"])]
        if keys != catalog_keys:
            mismatches.append(f"{name}: primary key {keys} != {catalog_keys}")
    assert mismatches == []
