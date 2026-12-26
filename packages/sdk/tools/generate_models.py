"""Generate the SDK from contracts/openapi.yaml (R14.3): ``baton_sdk/models.py`` and ``baton_sdk/operations.py``.

``models.py`` has one ``TypedDict`` per schema. The models are plain dictionaries at run time (the JSON the server
sends) and precise types for the type checker: required properties are plain keys, the others ``NotRequired``; enums
and constants are ``Literal``; nullable types are ``X | None``; inline objects become their own ``TypedDict`` named
after their owner and property.

``operations.py`` has one method per operation, named after its ``operationId`` in snake case: path parameters
first and positional, then the body, then keyword-only query parameters (required ones first), the version a change
is based on (``If-Match``), the position a read must reach (``Baton-Min-Position``), the reason for reading another
member's record (``X-Baton-Access-Reason``) and the idempotency key. A read that also answers Markdown gets a second
method ending in ``_markdown`` that returns the text. The journal export and the live event stream are streamed by
hand-written methods of ``BatonClient``; the console's browser sign-in redirects have no method.

Run after every change of the contract; a test fails when a committed file differs from what this prints:

    uv run python packages/sdk/tools/generate_models.py
"""

from __future__ import annotations

import json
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
OPERATIONS = ROOT / "packages" / "sdk" / "src" / "baton_sdk" / "operations.py"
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


def _formatted(text: str, target: Path) -> str:
    """``text`` as ``ruff format`` with the repository's settings leaves it."""
    formatted = subprocess.run(  # noqa: S603 (this interpreter runs ruff on generated text)
        [sys.executable, "-m", "ruff", "format", "--stdin-filename", str(target), "-"],
        input=text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=ROOT,
        check=True,
    )
    return formatted.stdout


def render(contract: Path) -> str:
    """The formatted models module for ``contract``."""
    document = yaml.safe_load(contract.read_text(encoding="utf-8"))
    return _formatted(render_schemas(document["components"]["schemas"]), TARGET)


# Operations ------------------------------------------------------------------------------------------------------

OPERATIONS_HEADER = '''"""Typed operations of the firefly baton REST API, generated from contracts/openapi.yaml.

Do not edit: run ``uv run python packages/sdk/tools/generate_models.py`` after a contract change. Each method sends
one operation through :class:`baton_sdk.transport.Transport` and returns its answer as the generated model.
"""

# ruff: noqa: E501, I001
from __future__ import annotations

from collections.abc import Mapping, Sequence

'''

# The console's browser sign-in: each answers a redirect, which a client holding a token never follows.
BROWSER_ONLY = frozenset({"consoleLogin", "consoleCallback"})
# Written by hand in baton_sdk.client: the device grant's polling answers 400 while pending, the export and the
# event stream are read as they arrive.
HAND_WRITTEN = frozenset({"pollDeviceToken", "exportJournal", "streamEvents"})
_HEADERS = {
    "If-Match": ("version", "int | None", "etag(version)"),
    "Baton-Min-Position": ("min_position", "int | str | None", "text(min_position)"),
    "X-Baton-Access-Reason": ("access_reason", "str | None", "access_reason"),
}
_METHODS = ("get", "put", "post", "patch", "delete")
MARKDOWN_QUERY = '"format": "markdown"'


def snake(name: str) -> str:
    """``getPlanWork`` -> ``get_plan_work``."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def _python_name(name: str) -> str:
    word = snake(re.sub(r"[^0-9A-Za-z_]", "_", name))
    return word + "_" if keyword.iskeyword(word) else word


def _resolve(document: dict[str, Any], node: Any) -> Any:
    while isinstance(node, dict) and "$ref" in node:
        target: Any = document
        for part in str(node["$ref"]).split("/")[1:]:
            target = target[part]
        node = target
    return node


def _query_type(document: dict[str, Any], schema: Any) -> str:
    schema = _resolve(document, schema) or {}
    kind = schema.get("type")
    kinds = [k for k in (kind if isinstance(kind, list) else [kind]) if k and k != "null"]
    first = kinds[0] if kinds else "string"
    return {"integer": "int", "boolean": "bool", "array": "Sequence[str]", "number": "float"}.get(first, "str")


def _body_type(document: dict[str, Any], schema: Any, models: set[str]) -> str:
    if isinstance(schema, dict) and "$ref" in schema:
        name = str(schema["$ref"]).rsplit("/", 1)[1]
        models.add(name)
        return name
    if isinstance(schema, dict):
        for combinator in ("oneOf", "anyOf"):
            if combinator in schema:
                return _union([_body_type(document, member, models) for member in schema[combinator]])
    return "Mapping[str, object]"


def _answer_type(document: dict[str, Any], schema: Any, models: set[str]) -> str:
    if isinstance(schema, dict) and "$ref" in schema:
        name = str(schema["$ref"]).rsplit("/", 1)[1]
        models.add(name)
        return name
    if isinstance(schema, dict) and schema.get("type") == "array":
        return f"list[{_answer_type(document, schema.get('items', {}), models)}]"
    return "dict[str, object]"


def _operation(
    document: dict[str, Any], method: str, path: str, op: dict[str, Any], shared: list[Any], models: set[str]
) -> list[str]:
    name = snake(op["operationId"])
    parameters = [_resolve(document, p) for p in shared + list(op.get("parameters") or [])]
    path_names = re.findall(r"\{([^}]+)\}", path)
    positional = [f"{_python_name(p)}: str" for p in path_names]
    route = path
    for p in path_names:
        route = route.replace("{" + p + "}", "{segment(" + _python_name(p) + ")}")
    call: list[str] = []
    body = _resolve(document, op.get("requestBody"))
    if body:
        content = body.get("content") or {}
        kind = "application/json" if "application/json" in content else next(iter(content))
        annotation = _body_type(document, content[kind].get("schema"), models)
        positional.append(f"body: {annotation}" if body.get("required") else f"body: {annotation} | None = None")
        if kind == "application/x-www-form-urlencoded":
            call.append("form={key: str(value) for key, value in body.items()}")
        else:
            call.append("json=body")
    required: list[str] = []
    optional: list[str] = []
    query: list[str] = []
    for p in parameters:
        if p["in"] != "query":
            continue
        if p["name"] == "format":
            continue
        python = _python_name(p["name"])
        annotation = _query_type(document, p.get("schema"))
        query.append(f"{json.dumps(p['name'])}: {python}")
        if p.get("required"):
            required.append(f"{python}: {annotation}")
        else:
            optional.append(f"{python}: {annotation} | None = None")
    headers: list[str] = []
    for p in parameters:
        if p["in"] == "header" and p["name"] in _HEADERS:
            python, annotation, value = _HEADERS[p["name"]]
            optional.append(f"{python}: {annotation} = None")
            headers.append(f"{json.dumps(p['name'])}: {value}")
    mutation = method in ("post", "put", "patch", "delete")
    if mutation:
        optional.append("idempotency_key: str | None = None")
        call.append("idempotency_key=idempotency_key")
    if op.get("security") == []:
        call.append("authenticated=False")
    keywords = required + optional
    signature = ", ".join(["self", *positional, *(["*", *keywords] if keywords else [])])
    successes = {code: _resolve(document, answer) for code, answer in op["responses"].items() if code.startswith("2")}
    json_types: list[str] = []
    empty = False
    markdown = False
    for answer in successes.values():
        content = answer.get("content") or {}
        if not content:
            empty = True
        if "text/markdown" in content:
            markdown = True
        if "application/json" in content:
            json_types.append(_answer_type(document, content["application/json"].get("schema"), models))
    result = _union(json_types) if json_types else "None"
    if empty and json_types:
        result = _union([result, "None"])
    summary = _summary(op.get("summary")) or op["operationId"]
    doc = f'"""{summary.rstrip(".")} (``{method.upper()} {path}``)."""'

    def send(extra_query: list[str]) -> str:
        arguments = [json.dumps(method.upper()), f'f"{route}"' if path_names else json.dumps(path), *call]
        entries = extra_query + query
        if entries:
            arguments.append("params={" + ", ".join(entries) + "}")
        if headers:
            arguments.append("headers={" + ", ".join(headers) + "}")
        # A mutation's call gets one argument per line (ruff keeps a trailing comma's layout), so a path ending in a
        # word such as tokens never shares a line with the idempotency key, which secret scanners read as a key.
        trailing = "," if mutation else ""
        return f"self.request({', '.join(arguments)}{trailing})"

    lines = [f"    def {name}({signature}) -> {result}:", f"        {doc}"]
    if not json_types:
        lines += [f"        {send([])}", "        return None"]
    elif empty:
        lines.append(f"        return json_or_none({send([])})")
    else:
        lines.append(f"        return {send([])}.json()")
    if markdown:
        lines += [
            "",
            f"    def {name}_markdown({signature}) -> str:",
            f'        """{summary.rstrip(".")}, as Markdown for a handoff note (``{method.upper()} {path}``)."""',
            f"        return {send([MARKDOWN_QUERY])}.text",
        ]
    return lines


def render_operations_text(document: dict[str, Any]) -> str:
    """The operations module for ``document``, before formatting."""
    models: set[str] = set()
    methods: list[str] = []
    for path, item in document["paths"].items():
        shared = list(item.get("parameters") or [])
        for method in _METHODS:
            op = item.get(method)
            if op is None or op["operationId"] in BROWSER_ONLY | HAND_WRITTEN:
                continue
            methods.append("\n".join(_operation(document, method, path, op, shared, models)))
    joined = "\n".join(methods)
    helpers = ["Transport", *(name for name in ("etag", "json_or_none", "segment", "text") if f"{name}(" in joined)]
    imports = f"from baton_sdk.transport import {', '.join(helpers)}\n"
    if models:
        imports += "from baton_sdk.models import (" + ", ".join(sorted(models)) + ",)\n"
    body = (
        "class Operations(Transport):\n"
        '    """Every operation of contracts/openapi.yaml, one method each, in the contract\'s order."""\n\n'
        + "\n\n".join(methods)
    )
    return OPERATIONS_HEADER + imports + "\n\n" + body + "\n"


def render_operations(contract: Path) -> str:
    """The formatted operations module for ``contract``."""
    document = yaml.safe_load(contract.read_text(encoding="utf-8"))
    return _formatted(render_operations_text(document), OPERATIONS)


def main() -> int:
    TARGET.write_text(render(CONTRACT), encoding="utf-8")
    OPERATIONS.write_text(render_operations(CONTRACT), encoding="utf-8")
    for written in (TARGET, OPERATIONS):
        sys.stdout.write(f"wrote {written.relative_to(ROOT)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
