"""``contracts/openapi.yaml`` as the harness's map of the API: operations by id, and every answer checked against it.

Scenarios name operations (``createClaim``), never URLs, so a path change in the contract changes the suite with it;
and every answer the suite receives is validated against the schema of its status code, so each scenario is also a
contract test of the operations it touches (AGENTS.md, "Contract tests").
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any
from urllib.parse import quote

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from e2e.harness.paths import OPENAPI

_DOCUMENT_URI = "urn:firefly-baton:openapi"
_METHODS = ("get", "put", "post", "patch", "delete")
_TEMPLATE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class ContractViolationError(AssertionError):
    """An answer the contract does not allow: an undeclared status or a body that fails its schema."""


@dataclass(frozen=True)
class Operation:
    operation_id: str
    method: str
    path: str
    definition: Mapping[str, Any]
    pointer: str  # JSON pointer of the operation inside the document

    def url(self, parameters: Mapping[str, str] | None = None) -> str:
        """The path with each ``{name}`` replaced by its percent-encoded value; a missing value is an error."""
        given = dict(parameters or {})

        def substitute(found: re.Match[str]) -> str:
            name = found.group(1)
            if name not in given:
                raise KeyError(f"{self.operation_id} needs the path parameter {name}")
            return quote(given.pop(name), safe="")

        url = _TEMPLATE.sub(substitute, self.path)
        if given:
            raise KeyError(f"{self.operation_id} has no path parameters {sorted(given)}")
        return url

    def header_parameters(self, contract: Contract) -> frozenset[str]:
        names: set[str] = set()
        for parameter in self.definition.get("parameters", []):
            resolved = contract.resolve(parameter)
            if resolved.get("in") == "header":
                names.add(str(resolved["name"]).lower())
        return frozenset(names)

    @property
    def mutates(self) -> bool:
        return self.method in {"post", "put", "patch", "delete"}


class Contract:
    def __init__(self, document: Mapping[str, Any]) -> None:
        self.document = document
        self._registry: Registry[Any] = Registry().with_resource(
            _DOCUMENT_URI, Resource.from_contents(dict(document), default_specification=DRAFT202012)
        )
        self.operations: dict[str, Operation] = {}
        for path, item in document["paths"].items():
            for method in _METHODS:
                if method in item:
                    definition = item[method]
                    pointer = f"/paths/{_escape(path)}/{method}"
                    self.operations[definition["operationId"]] = Operation(
                        definition["operationId"], method, path, definition, pointer
                    )

    @classmethod
    @cache
    def load(cls) -> Contract:
        return cls(yaml.safe_load(OPENAPI.read_text(encoding="utf-8")))

    def operation(self, operation_id: str) -> Operation:
        try:
            return self.operations[operation_id]
        except KeyError:
            raise KeyError(f"contracts/openapi.yaml has no operation {operation_id}") from None

    def resolve(self, node: Mapping[str, Any]) -> Mapping[str, Any]:
        """Follow a local ``$ref`` (``#/components/...``) to its target."""
        seen = 0
        while "$ref" in node:
            reference = str(node["$ref"])
            if not reference.startswith("#/"):
                raise ValueError(f"only local references are supported, got {reference}")
            target: Any = self.document
            for part in reference[2:].split("/"):
                target = target[_unescape(part)]
            node = target
            seen += 1
            if seen > 20:
                raise ValueError(f"reference cycle at {reference}")
        return node

    def response_schema_pointer(self, operation: Operation, status: int, media_type: str) -> str | None:
        """The JSON pointer of the schema for this status and media type; ``None`` when the answer has no body."""
        responses: Mapping[str, Any] = operation.definition.get("responses", {})
        exact = str(status)
        key = next((name for name in (exact, f"{exact[0]}XX", "default") if name in responses), None)
        if key is None:
            declared = ", ".join(sorted(responses))
            raise ContractViolationError(
                f"{operation.operation_id} answered {status}; the contract declares {declared}"
            )
        pointer = f"{operation.pointer}/responses/{_escape(key)}"
        response = responses[key]
        if "$ref" in response:
            pointer = str(response["$ref"])[1:]
            response = self.resolve(response)
        content: Mapping[str, Any] = response.get("content", {})
        if not content:
            return None
        if media_type not in content:
            raise ContractViolationError(
                f"{operation.operation_id} {status} answered {media_type!r}; the contract declares {sorted(content)}"
            )
        if "schema" not in content[media_type]:
            return None
        return f"{pointer}/content/{_escape(media_type)}/schema"

    def validate_answer(self, operation: Operation, status: int, media_type: str, body: Any) -> None:
        pointer = self.response_schema_pointer(operation, status, media_type)
        if pointer is None:
            return
        validator = Draft202012Validator({"$ref": f"{_DOCUMENT_URI}#{pointer}"}, registry=self._registry)
        errors = sorted(validator.iter_errors(body), key=lambda error: list(error.absolute_path))
        if errors:
            raise ContractViolationError(
                f"{operation.operation_id} {status}: " + "; ".join(_describe(e) for e in errors[:5])
            )

    def validate(self, schema_name: str, value: Any) -> None:
        """Validate a value against ``#/components/schemas/<schema_name>`` (hook answers, events, examples)."""
        validator = Draft202012Validator(
            {"$ref": f"{_DOCUMENT_URI}#/components/schemas/{_escape(schema_name)}"}, registry=self._registry
        )
        errors = list(validator.iter_errors(value))
        if errors:
            raise ContractViolationError(f"{schema_name}: " + "; ".join(_describe(e) for e in errors[:5]))


def _describe(error: ValidationError) -> str:
    location = "/".join(str(part) for part in error.absolute_path) or "(root)"
    return f"{location}: {error.message}"


def _escape(part: str) -> str:
    return part.replace("~", "~0").replace("/", "~1")


def _unescape(part: str) -> str:
    return part.replace("~1", "/").replace("~0", "~")
