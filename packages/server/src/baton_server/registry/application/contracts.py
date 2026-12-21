"""The built-in registry documents, read from ``baton.contracts.dir`` once at start (ADR 0033 decisions 2 and 3, D108).

Namespace ``baton`` holds:

- the meta-schemas (``schemas/meta/<name>.schema.json`` as ``baton:meta/<name>@1``), each a valid JSON Schema
  2020-12, one for every definition kind;
- the definitions (``schemas/<kind dir>/<name>.v<version>.json`` and ``playbooks/``), each named by its file,
  valid against its meta-schema, its embedded schemas safe, and its references to other definitions resolved;
- the payload schemas, built from the contracts themselves so the registry and the contracts can never differ:
  ``mcp-tool`` from ``mcp-tools.json`` (one per tool: its input and output with the definitions they use),
  ``handoff-package``, ``briefing`` and ``hook-event`` from ``openapi.yaml`` (``Handoff``, ``Briefing``,
  ``HookEvent`` with their component closure), ``journal-payload`` and ``live-event`` from the catalog of
  ``events.md`` (one per entry type; the dot of a type becomes a hyphen, since registry names hold none).
  Webhook payloads ship with webhooks in the next release.

Any problem refuses the start (``ContractDocumentsError`` lists them all), so a server never runs on documents
that disagree with each other.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from baton_server.registry.domain.procedures import (
    Known,
    check_kind_problems,
    item_type_problems,
    playbook_problems,
)
from baton_server.registry.domain.refs import DEFINITION_KINDS, Namespace, SchemaKind, SchemaRef
from baton_server.registry.domain.safety import escape, schema_problems

Json = dict[str, Any]

KIND_DIRECTORIES: Final = {
    SchemaKind.ITEM_TYPE: "schemas/item-types",
    SchemaKind.RESULT_KIND: "schemas/result-kinds",
    SchemaKind.CHECK_KIND: "schemas/check-kinds",
    SchemaKind.EVIDENCE_KIND: "schemas/evidence-kinds",
    SchemaKind.CAPABILITY: "schemas/capabilities",
    SchemaKind.PLAYBOOK: "playbooks",
}
EMBEDDED_SCHEMAS: Final = {
    SchemaKind.RESULT_KIND: "details_schema",
    SchemaKind.CHECK_KIND: "evidence_schema",
    SchemaKind.EVIDENCE_KIND: "entry_schema",
}
OPENAPI_PAYLOADS: Final = (
    (SchemaKind.HANDOFF_PACKAGE, "handoff", "Handoff"),
    (SchemaKind.BRIEFING, "briefing", "Briefing"),
    (SchemaKind.HOOK_EVENT, "hook-event", "HookEvent"),
)
BEYOND_THE_JOURNAL: Final = ("presence.digest", "claim.lease_warning", "inbox.item_added", "stream.reload")
DIALECT: Final = "https://json-schema.org/draft/2020-12/schema"
UUID_PATTERN: Final = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
_YAML: Final = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_FILE: Final = re.compile(r"^(?P<name>[a-z][a-z0-9_-]{0,62})\.v(?P<version>[1-9][0-9]{0,8})\.json$")
_ENTRY_TYPE: Final = re.compile(r"`([a-z_]+(?:\.[a-z_]+){1,3})`")
_TYPE_WORDS: Final = frozenset({"str", "path", "pattern", "time", "uuid", "int", "bool", "null"})
_FIELD: Final = re.compile(r"^(?P<name>[a-z_]+)(?P<optional>\?)?: (?P<type>.+)$")


class ContractDocumentsError(RuntimeError):
    """The start is refused: a built-in document is missing, invalid, or disagrees with another."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("the contract documents are invalid:\n" + "\n".join(f"- {p}" for p in problems))
        self.problems = list(problems)


@dataclass(frozen=True, slots=True)
class BuiltIn:
    ref: SchemaRef
    title: str
    document: Mapping[str, Any]
    meta_ref: SchemaRef | None = None


@dataclass(frozen=True, slots=True)
class BuiltInType:
    """A built-in work item type, seeded into every organization."""

    key: str
    name: str
    prefix: str
    template_ref: SchemaRef


@dataclass(frozen=True, slots=True)
class BuiltIns:
    documents: tuple[BuiltIn, ...]
    item_types: tuple[BuiltInType, ...]
    meta_schemas: Mapping[str, Json] = field(default_factory=dict[str, Json])
    """Meta-schemas and the common one by their ``$id``, for validating an organization's definitions."""

    def document(self, ref: SchemaRef) -> BuiltIn:
        return next(document for document in self.documents if document.ref == ref)

    def meta_registry(self) -> Registry[Any]:
        registry: Registry[Any] = Registry()
        for uri, schema in self.meta_schemas.items():
            registry = registry.with_resource(uri, Resource.from_contents(schema, default_specification=DRAFT202012))
        return registry


def _load(path: Path) -> Json:
    return cast(Json, json.loads(path.read_text(encoding="utf-8")))


def _pointer(path: Sequence[object]) -> str:
    return "".join(f"/{escape(str(part))}" for part in path)


def check_dialect(schema: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Whether ``schema`` is a valid JSON Schema 2020-12: the first error with its pointer."""
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as error:
        return [(_pointer(list(error.absolute_path)), f"not a valid JSON Schema 2020-12: {error.message}")]
    return []


# -- definitions -----------------------------------------------------------------------------------------------------


def _meta_schemas(root: Path, problems: list[str]) -> tuple[dict[str, Json], list[BuiltIn], dict[SchemaKind, Json]]:
    by_id: dict[str, Json] = {}
    documents: list[BuiltIn] = []
    by_kind: dict[SchemaKind, Json] = {}
    for path in sorted((root / "schemas" / "meta").glob("*.schema.json")):
        name = path.name.removesuffix(".schema.json")
        try:
            schema = _load(path)
        except ValueError as error:
            problems.append(f"schemas/meta/{path.name}: not JSON: {error}")
            continue
        problems += [f"schemas/meta/{path.name}: {p}{' ' if p else ''}{m}" for p, m in check_dialect(schema)]
        if isinstance(schema.get("$id"), str):
            by_id[str(schema["$id"])] = schema
        ref = SchemaRef(Namespace.BATON, SchemaKind.META, name, 1)
        documents.append(BuiltIn(ref, str(schema.get("title") or name), schema))
        with contextlib.suppress(ValueError):  # the common definitions are no kind's meta-schema
            by_kind[SchemaKind(name)] = schema
    for kind in sorted(DEFINITION_KINDS):
        if kind not in by_kind:
            problems.append(f"schemas/meta/{kind.value}.schema.json: the meta-schema of {kind.value} is missing")
    return by_id, documents, by_kind


def _definition(
    path: Path, kind: SchemaKind, directory: str, meta: Json | None, registry: Registry[Any], problems: list[str]
) -> BuiltIn | None:
    label = f"{directory}/{path.name}"
    match = _FILE.match(path.name)
    if match is None:
        problems.append(f"{label}: the file name is not <name>.v<version>.json")
        return None
    try:
        body = _load(path)
    except ValueError as error:
        problems.append(f"{label}: not JSON: {error}")
        return None
    expected = SchemaRef(Namespace.BATON, kind, match["name"], int(match["version"]))
    if body.get("ref") != str(expected) or body.get("kind") != kind.value:
        problems.append(f"{label}: ref {body.get('ref')!r} and kind {body.get('kind')!r} do not match the file")
    if body.get("name") != expected.name or body.get("version") != expected.version:
        problems.append(f"{label}: name and version do not match the file name")
    if "key" in body and body["key"] != body.get("name"):
        problems.append(f"{label}: key {body['key']!r} differs from the name {body.get('name')!r}")
    if meta is not None:
        validator = Draft202012Validator(meta, registry=registry)
        errors = sorted(validator.iter_errors(body), key=lambda e: list(map(str, e.absolute_path)))
        problems += [f"{label}: {_pointer(list(e.absolute_path)) or '/'}: {e.message}" for e in errors]
    embedded = EMBEDDED_SCHEMAS.get(kind)
    if embedded is not None and isinstance(body.get(embedded), dict):
        inner = cast(Json, body[embedded])
        found = check_dialect(inner) + schema_problems(inner)
        problems += [f"{label}: {embedded}{p}: {m}" for p, m in found]
    return BuiltIn(expected, str(body.get("title") or expected.name), body, kind.meta_ref)


def _known(documents: Sequence[BuiltIn]) -> Known:
    def names(kind: SchemaKind) -> frozenset[str]:
        return frozenset(document.ref.name for document in documents if document.ref.kind is kind)

    return Known(
        item_types=names(SchemaKind.ITEM_TYPE),
        result_kinds=names(SchemaKind.RESULT_KIND),
        check_kinds=names(SchemaKind.CHECK_KIND),
        capabilities=names(SchemaKind.CAPABILITY),
        playbooks=frozenset(str(d.ref) for d in documents if d.ref.kind is SchemaKind.PLAYBOOK),
        applies_to={
            d.ref.name: frozenset(str(name) for name in cast("list[Any]", d.document.get("applies_to") or []))
            for d in documents
            if d.ref.kind is SchemaKind.CHECK_KIND
        },
    )


def reference_problems(kind: SchemaKind, document: Mapping[str, Any], known: Known) -> list[tuple[str, str]]:
    """The references a definition makes to other definitions that do not resolve."""
    if kind is SchemaKind.ITEM_TYPE:
        return item_type_problems(document, known)
    if kind is SchemaKind.CHECK_KIND:
        return check_kind_problems(document, known)
    if kind is SchemaKind.PLAYBOOK:
        return playbook_problems(document, known)
    return []


# -- payload schemas -------------------------------------------------------------------------------------------------


def _closure(definitions: Mapping[str, Any], roots: Sequence[str], prefix: str) -> list[str]:
    pattern = re.compile(re.escape(prefix) + r"([A-Za-z0-9_.-]+)")
    seen: list[str] = []
    todo = list(roots)
    while todo:
        name = todo.pop()
        if name in seen or name not in definitions:
            continue
        seen.append(name)
        todo += pattern.findall(json.dumps(definitions[name]))
    return sorted(seen)


def _rebased(node: Any, old: str, new: str) -> Any:
    if isinstance(node, Mapping):
        return {
            key: (
                new + value.removeprefix(old)
                if key == "$ref" and isinstance(value, str) and value.startswith(old)
                else _rebased(value, old, new)
            )
            for key, value in cast("Mapping[str, Any]", node).items()
        }
    if isinstance(node, list):
        return [_rebased(item, old, new) for item in cast("list[Any]", node)]
    return node


def _major(version: object) -> int:
    match = re.match(r"^\s*([1-9][0-9]*)", str(version))
    return int(match[1]) if match else 1


def openapi_payloads(openapi: Mapping[str, Any]) -> list[BuiltIn]:
    components = cast("Mapping[str, Any]", cast("Mapping[str, Any]", openapi["components"])["schemas"])
    version = _major(cast("Mapping[str, Any]", openapi.get("info") or {}).get("version"))
    found: list[BuiltIn] = []
    for kind, name, component in OPENAPI_PAYLOADS:
        names = _closure(components, [component], "#/components/schemas/")
        definitions = {n: _rebased(components[n], "#/components/schemas/", "#/$defs/") for n in names}
        document = {"$schema": DIALECT, "title": component, "$ref": f"#/$defs/{component}", "$defs": definitions}
        found.append(BuiltIn(SchemaRef(Namespace.BATON, kind, name, version), f"{component} (openapi.yaml)", document))
    return found


def mcp_tool_payloads(tools: Mapping[str, Any]) -> list[BuiltIn]:
    definitions = cast("Mapping[str, Any]", tools.get("$defs") or {})
    version = _major(tools.get("version"))
    found: list[BuiltIn] = []
    for tool in cast("list[Mapping[str, Any]]", tools["tools"]):
        properties = {"input": tool["inputSchema"], "output": tool.get("outputSchema") or {"type": "object"}}
        names = _closure(definitions, re.findall(r"#/\$defs/([A-Za-z0-9_.-]+)", json.dumps(properties)), "#/$defs/")
        document = {
            "$schema": DIALECT,
            "title": str(tool.get("title") or tool["name"]),
            "type": "object",
            "properties": properties,
            "$defs": {name: definitions[name] for name in names},
        }
        ref = SchemaRef(Namespace.BATON, SchemaKind.MCP_TOOL, str(tool["name"]), version)
        found.append(BuiltIn(ref, f"MCP tool {tool['name']}", document))
    return found


def _type_schema(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("["):
        inner = text[1:-1].strip() if text.endswith("]") else ""
        return {"type": "array", "items": _type_schema(inner) if inner and not inner.startswith("{") else {}}
    if text.startswith("{"):
        return {"type": "object"}
    if "|" in text:
        parts = [part.strip() for part in re.split(r"\\?\|", text) if part.strip()]
        if all(part in _TYPE_WORDS for part in parts):
            return {"anyOf": [_type_schema(part) for part in parts]}
        return {"enum": [None if part == "null" else part for part in parts]}
    word = text.split(" (", 1)[0].strip()
    match word:
        case "str" | "path" | "pattern" | "time":
            return {"type": "string"}
        case "uuid":
            return {"type": "string", "pattern": UUID_PATTERN}
        case "int":
            return {"type": "integer"}
        case "bool":
            return {"type": "boolean"}
        case "null":
            return {"type": "null"}
        case _ if word.isdigit():
            return {"const": int(word)}
        case _ if re.fullmatch(r"[a-z_]+", word):
            return {"const": word}
        case _:
            return {}


def payload_schema(cell: str) -> dict[str, Any]:
    """The JSON Schema of one catalog payload cell: its typed fields, required unless written with ``?`` (an
    optional field is present as null when absent); prose and further fields pass, as consumers ignore unknown
    fields."""
    properties: dict[str, Any] = {}
    required: list[str] = []
    for span in re.findall(r"`([^`]+)`", cell):
        match = _FIELD.match(span.strip())
        if match is None or match["name"] in properties:
            continue
        shape = _type_schema(match["type"])
        if match["optional"]:
            properties[match["name"]] = {"anyOf": [shape, {"type": "null"}]}
        else:
            properties[match["name"]] = shape
            required.append(match["name"])
    return {"$schema": DIALECT, "type": "object", "properties": properties, "required": required}


def _catalog_rows(markdown: str) -> Iterator[tuple[list[str], str]]:
    section = markdown.split("\n## Catalog", 1)[-1].split("\n## ", 1)[0] if "\n## Catalog" in markdown else ""
    for line in section.splitlines():
        if not line.startswith("| `"):
            continue
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
        if len(cells) >= 3:
            yield _ENTRY_TYPE.findall(cells[0]), cells[2]


def registry_name(entry_type: str) -> str:
    """The registry name of a journal entry type: ``claim.granted`` → ``claim-granted``."""
    return entry_type.replace(".", "-")


def event_payloads(markdown: str, cloud_event: Mapping[str, Any]) -> list[BuiltIn]:
    found: list[BuiltIn] = []
    seen: set[str] = set()
    live_types: list[str] = []
    for types, cell in _catalog_rows(markdown):
        schema = payload_schema(cell)
        for entry_type in types:
            if entry_type in seen:
                continue
            seen.add(entry_type)
            live_types.append(entry_type)
            ref = SchemaRef(Namespace.BATON, SchemaKind.JOURNAL_PAYLOAD, registry_name(entry_type), 1)
            found.append(BuiltIn(ref, f"Journal payload of {entry_type}", {**schema, "title": entry_type}))
    for entry_type in [*live_types, *BEYOND_THE_JOURNAL]:
        cloud_type = f"io.firefly.baton.{entry_type}"
        document = {
            "$schema": DIALECT,
            "title": cloud_type,
            "$defs": {"CloudEvent": cloud_event},
            "allOf": [{"$ref": "#/$defs/CloudEvent"}],
            "properties": {"type": {"const": cloud_type}, "data": {"type": "object"}},
            "required": ["type", "data"],
        }
        ref = SchemaRef(Namespace.BATON, SchemaKind.LIVE_EVENT, registry_name(entry_type), 1)
        found.append(BuiltIn(ref, f"Live event {cloud_type}", document))
    return found


# -- the whole set ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Loaded:
    documents: tuple[BuiltIn, ...]
    problems: tuple[str, ...]
    item_types: tuple[BuiltInType, ...] = ()
    meta_schemas: Mapping[str, Json] = field(default_factory=dict[str, Json])


def load_payloads(root: Path) -> Loaded:
    """The payload schemas built from ``openapi.yaml``, ``mcp-tools.json`` and ``events.md``, with the problems
    found building them."""
    problems: list[str] = []
    found: list[BuiltIn] = []
    cloud_event: Mapping[str, Any] = {"type": "object"}
    try:
        openapi = cast(
            "Mapping[str, Any]",
            yaml.load(
                (root / "openapi.yaml").read_text(encoding="utf-8"),
                Loader=_YAML,  # noqa: S506 - _YAML is the C or the pure safe loader
            ),
        )
        found += openapi_payloads(openapi)
        components = cast("Mapping[str, Any]", cast("Mapping[str, Any]", openapi["components"])["schemas"])
        cloud_event = cast("Mapping[str, Any]", components["CloudEvent"])
    except (OSError, yaml.YAMLError, KeyError, TypeError) as error:
        problems.append(f"openapi.yaml: cannot build the payload schemas: {error!r}")
    try:
        found += mcp_tool_payloads(_load(root / "mcp-tools.json"))
    except (OSError, ValueError, KeyError, TypeError) as error:
        problems.append(f"mcp-tools.json: cannot build the payload schemas: {error!r}")
    try:
        events = event_payloads((root / "events.md").read_text(encoding="utf-8"), cloud_event)
    except OSError as error:
        problems.append(f"events.md: cannot read the catalog: {error!r}")
    else:
        if not any(document.ref.kind is SchemaKind.JOURNAL_PAYLOAD for document in events):
            problems.append("events.md: the catalog lists no journal entry type")
        found += events
    for document in found:
        problems += [f"{document.ref}: {p or '/'}: {m}" for p, m in check_dialect(document.document)]
    return Loaded(tuple(found), tuple(problems))


def load_definitions(root: Path) -> Loaded:
    """The meta-schemas and definitions under ``root``, with every problem found: a missing meta-schema or
    folder, a file that disagrees with its reference, a document invalid against its meta-schema, an unsafe
    embedded schema, a reference that does not resolve, a prefix used twice."""
    problems: list[str] = []
    meta_by_id, documents, meta_by_kind = _meta_schemas(root, problems)
    registry: Registry[Any] = Registry()
    for uri, schema in meta_by_id.items():
        registry = registry.with_resource(uri, Resource.from_contents(schema, default_specification=DRAFT202012))
    definitions: list[tuple[str, BuiltIn]] = []
    for kind, directory in KIND_DIRECTORIES.items():
        if not (root / directory).is_dir():
            problems.append(f"{directory}: the folder of the built-in {kind.value} documents is missing")
            continue
        for path in sorted((root / directory).glob("*.json")):
            built = _definition(path, kind, directory, meta_by_kind.get(kind), registry, problems)
            if built is not None:
                definitions.append((f"{directory}/{path.name}", built))
    known = _known([built for _, built in definitions])
    refs: dict[str, str] = {}
    for label, built in definitions:
        if str(built.ref) in refs:
            problems.append(f"{label}: {built.ref} is also {refs[str(built.ref)]}")
        refs[str(built.ref)] = label
        problems += [f"{label}: {p}: {m}" for p, m in reference_problems(built.ref.kind, built.document, known)]
    item_types: list[BuiltInType] = []
    prefixes: dict[str, str] = {}
    for label, built in definitions:
        if built.ref.kind is not SchemaKind.ITEM_TYPE:
            continue
        prefix = str(built.document.get("prefix"))
        if prefix in prefixes:
            problems.append(f"{label}: prefix {prefix!r} is also the prefix of {prefixes[prefix]}")
        prefixes[prefix] = built.ref.name
        item_types.append(BuiltInType(built.ref.name, built.title, prefix, built.ref))
    every = (*documents, *(built for _, built in definitions))
    return Loaded(every, tuple(problems), tuple(item_types), meta_by_id)


def load_built_ins(root: Path) -> BuiltIns:
    """Every built-in document under the contracts folder ``root``; ``ContractDocumentsError`` when any is missing,
    invalid, or names a definition that does not exist."""
    definitions, payloads = load_definitions(root), load_payloads(root)
    problems = [*definitions.problems, *payloads.problems]
    if problems:
        raise ContractDocumentsError(problems)
    return BuiltIns((*definitions.documents, *payloads.documents), definitions.item_types, definitions.meta_schemas)
