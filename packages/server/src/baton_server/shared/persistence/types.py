"""Column types of the schema that SQLAlchemy has no name for."""

from __future__ import annotations

from typing import Any

from sqlalchemy.types import UserDefinedType


class TextRange(UserDefinedType[Any]):
    """``baton.textrange``: a range of text in the C collation, the prefix a source binding covers
    (``'' → '(,)'``, ``'a/b' → '[a/b/,a/b0)'``; data-model.md, "Portfolio"). asyncpg reads and writes it as an
    ``asyncpg.Range`` of strings."""

    cache_ok = True

    def get_col_spec(self, **kw: Any) -> str:
        return "baton.textrange"
