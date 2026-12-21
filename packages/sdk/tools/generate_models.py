"""Generate ``baton_sdk/models.py``: one ``TypedDict`` per schema of contracts/openapi.yaml (R14.3).

The models are plain dictionaries at run time (the JSON the server sends) and precise types for the type checker:
required properties are plain keys, the others ``NotRequired``; enums and constants are ``Literal``; nullable
types are ``X | None``; inline objects become their own ``TypedDict`` named after their owner and property.

Run after every change of the contract; a test fails when the committed file differs from what this prints:

    uv run python packages/sdk/tools/generate_models.py
"""

from __future__ import annotations

import keyword
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[3]
CONTRACT = ROOT / "contracts" / "openapi.yaml"
TARGET = ROOT / "packages" / "sdk" / "src" / "baton_sdk" / "models.py"
HEADER = '''"""Typed models of the firefly baton REST API, generated from contracts/openapi.yaml.

Do not edit: run ``uv run python packages/sdk/tools/generate_models.py`` after a contract change. Each model is a
``TypedDict``: at run time the plain JSON object the server sends, for the type checker its exact shape.
"""

# ruff: noqa: E501, I001
from __future__ import annotations

from typing import Literal, NotRequired, TypedDict
'''


class _Writer:
    def __init__(self, names: set[str]) -> None:
        self.names = set(names)
        self.blocks: list[str] = []

    def unique(self, name: str) -> str:
        candidate, number = name, 2
        while candidate in self.names:
            candidate, number = f"{name}{number}", number + 1
        self.names.add(candidate)
        return candidate

    def type_of(self, schema: Any, owner: str) -> str:
        if not isinstance(schema, dict):
            return "object"
        if "$ref" in schema:
            return str(schema["$ref"]).rsplit("/", 1)[1]
        for combinator in ("anyOf", "oneOf"):
            if combinator in schema:
                options = enumerate(schema[combinator])
                return _union([self.type_of(member, f"{owner}Option{index + 1}") for index, member in options])
        if "const" in schema:
            return f"Literal[{schema['const']!r}]"
        declared = schema.get("type")
        types = declared if isinstance(declared, list) else ([declared] if declared else [])
        nullable = "null" in types
        types = [kind for kind in types if kind != "null"]
        if "enum" in schema:
            values = [value for value in schema["enum"] if value is not None]
            nullable = nullable or None in schema["enum"]
            base = f"Literal[{', '.join(repr(value) for value in values)}]"
            return f"{base} | None" if nullable else base
        if not types and nullable:
            return "None"
        parts = [self._simple(kind, schema, owner) for kind in types] or ["object"]
        union = _union(parts)
        return f"{union} | None" if nullable and union != "object" else union

    def _simple(self, kind: str, schema: dict[str, Any], owner: str) -> str:
        if kind == "string":
            return "str"
        if kind == "integer":
            return "int"
        if kind == "number":
            return "float"
        if kind == "boolean":
            return "bool"
        if kind == "array":
            return f"list[{self.type_of(schema.get('items', {}), owner + 'Item')}]"
        if kind == "object":
            if schema.get("properties"):
                return self.typed_dict(self.unique(owner), schema)
            return "dict[str, object]"
        return "object"

    def typed_dict(self, name: str, schema: dict[str, Any]) -> str:
        properties: dict[str, Any] = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        fields: list[tuple[str, str]] = []
        for prop, value in properties.items():
            annotation = self.type_of(value, name + _pascal(prop))
            fields.append((prop, annotation if prop in required else f"NotRequired[{annotation}]"))
        if all(prop.isidentifier() and not keyword.iskeyword(prop) for prop, _ in fields):
            lines = [f"class {name}(TypedDict):"]
            description = _summary(schema.get("description"))
            if description:
                lines.append(f'    """{description}"""')
                if fields:
                    lines.append("")
            lines += [f"    {prop}: {annotation}" for prop, annotation in fields]
            if len(lines) == 1:
                lines.append("    pass")
            self.blocks.append("\n".join(lines))
        else:
            entries = ", ".join(f"{prop!r}: {_quoted(annotation)}" for prop, annotation in fields)
            self.blocks.append(f"{name} = TypedDict({name!r}, {{{entries}}})")
        return name


def _quoted(annotation: str) -> str:
    """A functional TypedDict evaluates its values at run time: quote the inner types as forward references."""
    if annotation.startswith("NotRequired[") and annotation.endswith("]"):
        return f"NotRequired[{annotation[len('NotRequired[') : -1]!r}]"
    return repr(annotation)


def _union(members: list[str]) -> str:
    unique: list[str] = []
    for member in members:
        for part in member.split(" | "):
            if part not in unique:
                unique.append(part)
    if "None" in unique:
        unique = [part for part in unique if part != "None"] + ["None"]
    return " | ".join(unique)


def _pascal(name: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[^0-9A-Za-z]+", name) if part)


def _summary(text: object) -> str:
    if not isinstance(text, str):
        return ""
    line = " ".join(text.split()).replace('"""', "'''").replace("\\", "\\\\")
    return line if len(line) <= 112 else line[:109].rstrip() + "..."


def render_schemas(schemas: dict[str, Any]) -> str:
    writer = _Writer(set(schemas))
    aliases: list[str] = []
    for name in sorted(schemas):
        schema = schemas[name]
        if isinstance(schema, dict) and (schema.get("type") == "object" or "properties" in schema):
            writer.typed_dict(name, schema)
        else:
            aliases.append(f"{name} = {writer.type_of(schema, name)}")
    body = "\n\n\n".join(aliases + writer.blocks)
    return HEADER + "\n\n" + body + "\n"


def render(contract: Path) -> str:
    """The formatted module for ``contract``, as ``ruff format`` with the repository's settings leaves it."""
    document = yaml.safe_load(contract.read_text(encoding="utf-8"))
    text = render_schemas(document["components"]["schemas"])
    formatted = subprocess.run(  # noqa: S603 (this interpreter runs ruff on generated text)
        [sys.executable, "-m", "ruff", "format", "--stdin-filename", str(TARGET), "-"],
        input=text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=ROOT,
        check=True,
    )
    return formatted.stdout


def main() -> int:
    TARGET.write_text(render(CONTRACT), encoding="utf-8")
    sys.stdout.write(f"wrote {TARGET.relative_to(ROOT)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
