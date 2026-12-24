"""The MCP catalog: every tool, resource and prompt of ``contracts/mcp-tools.json``, as the server announces them.

The contract's tool schemas reference its shared ``$defs``; a host receives each schema with the definitions it
reaches carried along under its own ``$defs``, so every schema is self-contained (the document's description says
the server inlines them). Definitions carried into an output schema lose their descriptions and examples. The
catalog also keeps what the adapter needs per tool from ``x-baton``: the scopes it
requires, its text budget (ADR 0038) and whether it takes ``as_of`` (R51). A document the server cannot serve
(a reference that does not resolve, a tool without a scope or a text budget) stops it at start.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from mcp import types

from baton_server.shared.kernel.principal import Scope

DOCUMENT = "mcp-tools.json"
DEFINITIONS = "#/$defs/"


class CatalogError(ValueError):
    """``contracts/mcp-tools.json`` cannot be served as it is."""


def _references(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in cast("dict[str, Any]", node).items():
            if key == "$ref" and isinstance(value, str):
                yield value
            else:
                yield from _references(value)
    elif isinstance(node, list):
        for item in cast("list[Any]", node):
            yield from _references(item)


ANNOTATIONS = ("description", "examples")
SCHEMA_MAPS = ("properties", "patternProperties", "$defs")


def without_annotations(schema: Any) -> Any:
    """``schema`` without its ``description`` and ``examples`` keywords at any depth (property names are kept)."""
    if isinstance(schema, list):
        return [without_annotations(item) for item in cast("list[Any]", schema)]
    if not isinstance(schema, dict):
        return schema
    kept: dict[str, Any] = {}
    for key, value in cast("dict[str, Any]", schema).items():
        if key in ANNOTATIONS:
            continue
        if key in SCHEMA_MAPS and isinstance(value, dict):
            kept[key] = {name: without_annotations(sub) for name, sub in cast("dict[str, Any]", value).items()}
        else:
            kept[key] = without_annotations(value)
    return kept


def self_contained(
    owner: str, schema: Mapping[str, Any], definitions: Mapping[str, Any], *, annotated: bool = True
) -> dict[str, Any]:
    """``schema`` with every definition it reaches, directly or through other definitions, under its ``$defs``;
    with ``annotated`` false the carried definitions lose their descriptions and examples (output schemas: hosts
    validate with them, models do not read them, and they are most of ``tools/list``)."""
    reached: dict[str, Any] = {}
    pending = list(_references(schema))
    while pending:
        reference = pending.pop()
        if not reference.startswith(DEFINITIONS) or reference.removeprefix(DEFINITIONS) not in definitions:
            raise CatalogError(f"{owner}: {reference} does not resolve")
        name = reference.removeprefix(DEFINITIONS)
        if name in reached:
            continue
        reached[name] = definitions[name]
        pending.extend(_references(definitions[name]))
    carried = copy.deepcopy(dict(schema))
    if reached:
        carried["$defs"] = {
            name: copy.deepcopy(reached[name]) if annotated else without_annotations(reached[name])
            for name in sorted(reached)
        }
    return carried


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One tool of the contract, ready to list, validate and authorize."""

    name: str
    title: str
    description: str
    annotations: Mapping[str, Any]
    input_schema: Mapping[str, Any]
    output_schema: Mapping[str, Any]
    meta: Mapping[str, Any] | None
    scopes: tuple[Scope, ...]
    text_budget: int
    rest_operations: tuple[str, ...]
    contract_version: str

    @property
    def schema(self) -> str:
        """The published document and version its schemas come from, as a failure names it: ``mcp-tools.json 1.0.0``."""
        return f"{DOCUMENT} {self.contract_version}"

    @property
    def read_only(self) -> bool:
        return bool(self.annotations.get("readOnlyHint"))

    @property
    def takes_as_of(self) -> bool:
        properties = cast("Mapping[str, Any]", self.input_schema.get("properties") or {})
        return "as_of" in properties

    @property
    def takes_idempotency_key(self) -> bool:
        properties = cast("Mapping[str, Any]", self.input_schema.get("properties") or {})
        return "idempotency_key" in properties

    def listed(self) -> types.Tool:
        return types.Tool(
            name=self.name,
            title=self.title,
            description=self.description,
            input_schema=dict(self.input_schema),
            output_schema=dict(self.output_schema),
            annotations=types.ToolAnnotations.model_validate(dict(self.annotations)),
            _meta=dict(self.meta) if self.meta is not None else None,
        )


@dataclass(frozen=True, slots=True)
class Catalog:
    """The contract's tools, resources, resource templates and prompts, in the document's order."""

    server_name: str
    version: str
    protocol_versions: tuple[str, ...]
    tools: tuple[ToolSpec, ...]
    resources: tuple[types.Resource, ...]
    resource_templates: tuple[types.ResourceTemplate, ...]
    prompts: tuple[types.Prompt, ...]

    @classmethod
    def load(cls, contracts_dir: Path) -> Catalog:
        path = contracts_dir / DOCUMENT
        try:
            document = cast("dict[str, Any]", json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            raise CatalogError(f"{path} cannot be read: {error}") from error
        return cls.of(document)

    @classmethod
    def of(cls, document: Mapping[str, Any]) -> Catalog:
        definitions = cast("Mapping[str, Any]", document.get("$defs") or {})
        version = str(document.get("version") or "1.0.0")
        tools = tuple(
            _tool(cast("Mapping[str, Any]", tool), definitions, version) for tool in document.get("tools") or []
        )
        if not tools:
            raise CatalogError(f"{DOCUMENT} lists no tools")
        names = [tool.name for tool in tools]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise CatalogError(f"{DOCUMENT} repeats the tools {', '.join(repeated)}")
        return cls(
            server_name=str(document.get("server_name") or "baton"),
            version=version,
            protocol_versions=tuple(str(version) for version in document.get("protocol_versions") or ()),
            tools=tools,
            resources=tuple(types.Resource.model_validate(item) for item in document.get("resources") or ()),
            resource_templates=tuple(
                types.ResourceTemplate.model_validate(item) for item in document.get("resourceTemplates") or ()
            ),
            prompts=tuple(types.Prompt.model_validate(item) for item in document.get("prompts") or ()),
        )

    def tool(self, name: str) -> ToolSpec | None:
        return next((tool for tool in self.tools if tool.name == name), None)

    def prompt(self, name: str) -> types.Prompt | None:
        return next((prompt for prompt in self.prompts if prompt.name == name), None)

    def names(self) -> Sequence[str]:
        return [tool.name for tool in self.tools]


def _tool(tool: Mapping[str, Any], definitions: Mapping[str, Any], version: str) -> ToolSpec:
    name = str(tool.get("name") or "")
    if not name:
        raise CatalogError(f"{DOCUMENT} has a tool without a name")
    baton = cast("Mapping[str, Any]", tool.get("x-baton") or {})
    try:
        scopes = tuple(Scope(str(scope)) for scope in baton.get("scopes") or ())
    except ValueError as error:
        raise CatalogError(f"{name} names an unknown scope: {error}") from error
    if not scopes:
        raise CatalogError(f"{name} names no scope")
    budget = cast("Mapping[str, Any]", baton.get("budget") or {}).get("text_chars")
    if not isinstance(budget, int) or budget < 1:
        raise CatalogError(f"{name} has no text budget")
    annotations = cast("Mapping[str, Any]", tool.get("annotations") or {})
    for hint in ("title", "readOnlyHint", "destructiveHint", "openWorldHint"):
        if hint not in annotations:
            raise CatalogError(f"{name} lacks the {hint} annotation")
    schemas = {}
    for key in ("inputSchema", "outputSchema"):
        schema = tool.get(key)
        if not isinstance(schema, dict):
            raise CatalogError(f"{name} has no {key}")
        schemas[key] = self_contained(
            name, cast("Mapping[str, Any]", schema), definitions, annotated=key == "inputSchema"
        )
    meta = tool.get("_meta")
    return ToolSpec(
        name=name,
        title=str(tool.get("title") or annotations["title"]),
        description=str(tool.get("description") or ""),
        annotations=dict(annotations),
        input_schema=schemas["inputSchema"],
        output_schema=schemas["outputSchema"],
        meta=cast("Mapping[str, Any]", meta) if isinstance(meta, dict) else None,
        scopes=scopes,
        text_budget=budget,
        rest_operations=tuple(str(operation) for operation in baton.get("rest_operations") or ()),
        contract_version=version,
    )
