"""contracts/openapi.yaml as the CLI suites' stand-in for the server: answers by operation, every exchange checked.

``ApiServer`` is the recording :class:`FakeServer` with routes named by ``operationId`` instead of URLs. Each answer
is the test's values completed through the operation's response schema (at every level, the required properties the
test leaves out are sampled: ``null`` wherever null is allowed, then examples, enums and formats), and must validate
against the schema; each request the CLI sends must name a declared operation, send only declared query parameters,
and carry a body the request schema accepts. A violation fails the test that caused it, so every command test is also
a contract test of the operations it calls (AGENTS.md, "Contract tests").

PyYAML and jsonschema come with the workspace's dev group; the client floor environment has neither, so the tests
that use this module skip there.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import yaml
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from baton_cli_testing.fake_server import FakeServer, Recorded, Reply

CONTRACT = Path(__file__).resolve().parents[4] / "contracts" / "openapi.yaml"
_DOCUMENT = "urn:firefly-baton:openapi"
_METHODS = ("get", "put", "post", "patch", "delete")


@dataclass(frozen=True)
class Operation:
    operation_id: str
    method: str
    path: str
    pattern: re.Pattern[str]
    definition: Mapping[str, Any]
    shared: tuple[Mapping[str, Any], ...]


class Contract:
    def __init__(self, document: dict[str, Any]) -> None:
        self.document = document
        resource = Resource.from_contents(document, default_specification=DRAFT202012)
        self.registry: Registry[Any] = Registry().with_resource(_DOCUMENT, resource)
        self.operations: dict[str, Operation] = {}
        for path, item in document["paths"].items():
            for method in _METHODS:
                if method in item:
                    op = item[method]
                    regex = "^" + re.sub(r"\\\{[^}]+\\\}", "([^/]+)", re.escape(path)) + "$"
                    self.operations[op["operationId"]] = Operation(
                        op["operationId"],
                        method.upper(),
                        path,
                        re.compile(regex),
                        op,
                        tuple(item.get("parameters", [])),
                    )

    def resolve(self, node: Any) -> Any:
        while isinstance(node, dict) and "$ref" in node:
            target: Any = self.document
            for part in str(node["$ref"]).split("/")[1:]:
                target = target[part]
            node = target
        return node

    def find(self, method: str, path: str) -> Operation | None:
        for operation in self.operations.values():
            if operation.method == method and operation.pattern.match(path):
                return operation
        return None

    def parameters(self, operation: Operation) -> list[Mapping[str, Any]]:
        return [self.resolve(p) for p in (*operation.shared, *operation.definition.get("parameters", []))]

    def validate(self, schema: Any, instance: Any, where: str) -> list[str]:
        """Errors of ``instance`` against ``schema`` (a schema, or a pointer such as ``components/schemas/X``); the
        document's components travel with it, so its ``#/components/…`` references resolve."""
        base = {"$ref": f"#/{schema}"} if isinstance(schema, str) else dict(schema)
        wrapped = {**base, "components": self.document["components"]}
        validator = Draft202012Validator(wrapped, registry=self.registry)
        return [f"{where}: {error.json_path}: {error.message}" for error in validator.iter_errors(instance)][:5]

    def success_schema(self, operation: Operation, status: int | None) -> tuple[int, Any]:
        responses = operation.definition["responses"]
        codes = [code for code in responses if code.startswith("2")]
        code = str(status) if status is not None else codes[0]
        answer = self.resolve(responses[code])
        schema = ((answer.get("content") or {}).get("application/json") or {}).get("schema")
        return int(code), schema

    def answer_headers(self, operation: Operation, code: int) -> list[str]:
        return list(self.resolve(operation.definition["responses"][str(code)]).get("headers") or {})

    # Samples ---------------------------------------------------------------------------------------------

    def sample(self, schema: Any) -> Any:
        return self._sample(schema, depth=0)

    def _sample(self, schema: Any, depth: int) -> Any:
        schema = self.resolve(schema)
        if not isinstance(schema, dict) or depth > 12:
            return None
        if "const" in schema:
            return schema["const"]
        if schema.get("examples"):
            return copy.deepcopy(schema["examples"][0])
        if "enum" in schema:
            return next((value for value in schema["enum"] if value is not None), None)
        for combinator in ("anyOf", "oneOf"):
            if combinator in schema:
                options = [self.resolve(option) for option in schema[combinator]]
                if any(option.get("type") == "null" for option in options):
                    return None
                return self._sample(options[0], depth + 1)
        if "allOf" in schema:
            merged: dict[str, Any] = {}
            for part in schema["allOf"]:
                value = self._sample(part, depth + 1)
                if isinstance(value, dict):
                    merged.update(value)
            return merged
        kind = schema.get("type")
        kinds = kind if isinstance(kind, list) else [kind]
        if "null" in kinds:
            return None
        concrete_kinds = [k for k in kinds if k]
        if not concrete_kinds:
            return {} if schema.get("properties") else None
        kind = concrete_kinds[0]
        if kind == "object" or schema.get("properties"):
            return {
                name: self._sample(value, depth + 1)
                for name, value in (schema.get("properties") or {}).items()
                if name in set(schema.get("required") or [])
            }
        if kind == "array":
            count = schema.get("minItems", 0)
            return [self._sample(schema.get("items", {}), depth + 1) for _ in range(count)]
        if kind == "integer":
            minimum = schema.get("minimum")
            return int(minimum) if minimum is not None else 1
        if kind == "number":
            return float(schema.get("minimum", 0))
        if kind == "boolean":
            return False
        return _string(schema)

    def fill(self, schema: Any, value: Any, depth: int = 0) -> Any:
        """``value`` completed into a document ``schema`` accepts: at every level of an object the required properties
        the value leaves out are sampled, and each list item is completed by the items' schema."""
        schema = self.resolve(schema)
        if value is None or not isinstance(schema, dict) or depth > 20:
            return value
        for combinator in ("anyOf", "oneOf"):
            if combinator in schema:
                options = [self.resolve(option) for option in schema[combinator]]
                for option in options:
                    if option.get("type") == "null":
                        continue
                    if isinstance(value, dict) and (option.get("type") == "object" or "properties" in option):
                        return self.fill(option, value, depth + 1)
                    if isinstance(value, list) and option.get("type") == "array":
                        return self.fill(option, value, depth + 1)
                return value
        if "allOf" in schema and isinstance(value, dict):
            out: dict[str, Any] = {}
            for part in schema["allOf"]:
                filled = self.fill(part, value, depth + 1)
                if isinstance(filled, dict):
                    out.update(filled)
            return out or value
        if isinstance(value, dict) and (
            schema.get("properties") or schema.get("type") in ("object", ["object", "null"])
        ):
            base = self._sample(schema, depth)
            out = dict(base) if isinstance(base, dict) else {}
            properties = schema.get("properties") or {}
            for key, entry in value.items():
                out[key] = self.fill(properties[key], entry, depth + 1) if key in properties else entry
            return out
        if isinstance(value, list) and "items" in schema:
            return [self.fill(schema["items"], entry, depth + 1) for entry in value]
        return value


def _string(schema: Mapping[str, Any]) -> str:
    form = schema.get("format")
    if form == "date-time":
        return "2026-12-21T10:00:00Z"
    if form == "date":
        return "2026-12-21"
    if form in ("uri", "url"):
        return "https://example.org/a"
    if form == "email":
        return "ana@acme.example"
    pattern = schema.get("pattern", "")
    if pattern == "^[0-9a-f]{64}$":
        return "0" * 64
    length = max(int(schema.get("minLength", 1)), 1)
    return "x" * length


@cache
def contract() -> Contract:
    return Contract(yaml.safe_load(CONTRACT.read_text(encoding="utf-8")))


def merged(base: Any, overrides: Any) -> Any:
    """``overrides`` laid over ``base``: dictionaries key by key, anything else replaced."""
    if isinstance(base, dict) and isinstance(overrides, dict):
        out = dict(base)
        for key, value in overrides.items():
            out[key] = merged(base.get(key), value)
        return out
    return copy.deepcopy(overrides)


class ApiServer(FakeServer):
    """The recording server with routes by operation; ``violations`` holds every contract violation seen."""

    def __init__(self) -> None:
        super().__init__()
        self.contract = contract()
        self.violations: list[str] = []
        self.by_operation: dict[str, list[Recorded]] = {}
        self._answers: dict[str, list[tuple[int, Any, dict[str, str]]]] = {}

    def answer(
        self,
        operation_id: str,
        body: Any = None,
        *,
        status: int | None = None,
        raw: bool = False,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        """Program the next answers of an operation; returns the body it will send (a sample under ``body``).
        ``headers`` go with the answer, each one a header the operation's answer declares."""
        operation = self.contract.operations[operation_id]
        code, schema = self.contract.success_schema(operation, status)
        if raw or schema is None:
            payload = body
        else:
            payload = self.contract.fill(schema, body or {})
            self.violations += self.contract.validate(schema, payload, f"{operation_id} answer")
        declared = {name.lower() for name in self.contract.answer_headers(operation, code)}
        for name in headers or {}:
            if name.lower() not in declared:
                self.violations.append(f"{operation_id}: its {code} answer declares no header {name}")
        self._answers.setdefault(operation_id, []).append((code, payload, dict(headers or {})))
        return payload

    def problem(self, operation_id: str, status: int, slug: str, **extra: Any) -> None:
        operation = self.contract.operations[operation_id]
        if str(status) not in operation.definition["responses"]:
            self.violations.append(f"{operation_id} declares no {status} answer")
        body = {"type": f"https://baton.firefly.dev/problems/{slug}", "title": slug, "status": status, **extra}
        self.violations += self.contract.validate("components/schemas/Problem", body, f"{operation_id} problem")
        self._answers.setdefault(operation_id, []).append((status, body, {}))

    def server_error(self, operation_id: str, request_id: str = "req-e1b386def67fcd17") -> None:
        """The next answer of an operation is the server's own failure: any operation answers 500 when the server
        hits an error it does not handle (``shared/web/problems.py``), which the contract leaves out of each list."""
        if operation_id not in self.contract.operations:
            raise KeyError(f"{operation_id} is no operation of the contract")
        body = {
            "type": "https://baton.firefly.dev/problems/unavailable",
            "title": "Internal error",
            "status": 500,
            "detail": "Something failed on the server; the request id names it.",
            "instance": request_id,
        }
        self.violations += self.contract.validate("components/schemas/Problem", body, f"{operation_id} problem")
        self._answers.setdefault(operation_id, []).append((500, body, {}))

    def calls(self, operation_id: str) -> list[Recorded]:
        return self.by_operation.get(operation_id, [])

    def route(self, recorded: Recorded) -> Reply | None:
        split = urlsplit(recorded.path)
        path = unquote(split.path)
        operation = self.contract.find(recorded.method, split.path)
        if operation is None:
            self.violations.append(f"{recorded.method} {path}: no operation of the contract")
            return None
        self.by_operation.setdefault(operation.operation_id, []).append(recorded)
        self._check_request(operation, recorded, parse_qs(split.query, keep_blank_values=True))
        queue = self._answers.get(operation.operation_id)
        if not queue:
            self.violations.append(f"{operation.operation_id}: called, but the test programmed no answer")
            return Reply(500, {"type": "about:blank", "title": "not programmed", "status": 500})
        status, body, headers = queue[0] if len(queue) == 1 else queue.pop(0)
        if isinstance(body, str):
            return Reply(status, body, headers={"Content-Type": "text/markdown", **headers}, text=True)
        return Reply(status, body, headers=headers)

    def _check_request(self, operation: Operation, recorded: Recorded, query: dict[str, list[str]]) -> None:
        name = operation.operation_id
        declared = {p["name"]: p for p in self.contract.parameters(operation) if p["in"] == "query"}
        for key in query:
            if key not in declared:
                self.violations.append(f"{name}: query parameter {key} is not declared")
        for key, parameter in declared.items():
            if parameter.get("required") and key not in query:
                self.violations.append(f"{name}: required query parameter {key} is missing")
        body = self.contract.resolve(operation.definition.get("requestBody"))
        if not body:
            return
        content = body.get("content") or {}
        if "application/json" not in content:
            return
        if recorded.body is None:
            if body.get("required"):
                self.violations.append(f"{name}: the request has no body")
            return
        self.violations += self.contract.validate(content["application/json"]["schema"], recorded.body, f"{name} body")
