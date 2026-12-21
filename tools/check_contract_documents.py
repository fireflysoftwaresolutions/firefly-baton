"""Validate the built-in registry documents under contracts/schemas and contracts/playbooks (ADR 0033, ADR 0034).

Every definition document names its meta-schema (``meta``: ``baton:meta/<kind>@1``) and is validated against it,
with the meta-schemas resolved locally by their ``$id``. On top of what JSON Schema can say, the check enforces:

- the reference agrees with the file: ``baton:<kind>/<name>@<version>`` in ``<kind dir>/<name>.v<version>.json``,
  and a kind's wire ``key`` equals its name;
- every embedded JSON Schema (result details, check evidence, evidence entries) is a valid 2020-12 schema and
  follows the registry's safety rules: at most 64 KiB, depth 32, ``$ref`` only to ``#`` or a registry reference,
  ``pattern`` at most 200 characters without backreferences or nested quantifiers;
- references between documents resolve: item types to check kinds, result kinds and their procedure; check kinds
  to result kinds; playbooks to their item type, capabilities, result kinds and check kinds;
- item type prefixes are unique;
- each playbook is a well-formed procedure: unique step keys, a start step, one transition per outcome and none
  for an undeclared outcome, targets that exist, every step reachable from the start and able to reach the end,
  and criteria that name existing steps, outcomes and inputs.

Usage: uv run python tools/check_contract_documents.py [ROOT]
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, deque
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

ROOT = Path(__file__).resolve().parents[1]
KIND_DIRECTORIES = {
    "item-type": "schemas/item-types",
    "result-kind": "schemas/result-kinds",
    "check-kind": "schemas/check-kinds",
    "evidence-kind": "schemas/evidence-kinds",
    "capability": "schemas/capabilities",
    "playbook": "playbooks",
}
EMBEDDED_SCHEMAS = {"result-kind": "details_schema", "check-kind": "evidence_schema", "evidence-kind": "entry_schema"}
REGISTRY_REF = re.compile(r"^(baton|org):[a-z-]+/[a-z][a-z0-9_-]{0,62}@[1-9][0-9]{0,8}$")
FILE_NAME = re.compile(r"^(?P<name>[a-z][a-z0-9_-]{0,62})\.v(?P<version>[1-9][0-9]{0,8})\.json$")
BACKREFERENCE = re.compile(r"\\[1-9]|\(\?P=")
NESTED_QUANTIFIER = re.compile(r"\([^()]*[*+}][^()]*\)\s*[*+{]")
MAX_SCHEMA_BYTES = 64 * 1024
MAX_DEPTH = 32
MAX_PATTERN = 200

Json = dict[str, Any]


@dataclass(frozen=True)
class Document:
    path: Path
    body: Json

    @property
    def kind(self) -> str:
        return str(self.body.get("kind", ""))

    @property
    def name(self) -> str:
        return str(self.body.get("name", ""))

    @property
    def label(self) -> str:
        return str(self.path.as_posix().split("contracts/", 1)[-1])


def _load(path: Path) -> Json:
    return cast(Json, json.loads(path.read_text(encoding="utf-8")))


def _meta_registry(root: Path) -> tuple[Registry[Any], dict[str, Json], list[str]]:
    """The meta-schemas by their ``$id`` and by their registry reference."""
    found: list[str] = []
    registry: Registry[Any] = Registry()
    by_ref: dict[str, Json] = {}
    for path in sorted((root / "schemas" / "meta").glob("*.schema.json")):
        schema = _load(path)
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as error:
            found.append(f"schemas/meta/{path.name}: not a valid JSON Schema 2020-12: {error.message}")
            continue
        registry = registry.with_resource(
            str(schema["$id"]), Resource.from_contents(schema, default_specification=DRAFT202012)
        )
        by_ref[f"baton:meta/{path.name.removesuffix('.schema.json')}@1"] = schema
    return registry, by_ref, found


def _walk(node: Any, depth: int = 0) -> Iterator[tuple[str, Any, int]]:
    if isinstance(node, dict):
        for key, value in cast(Json, node).items():
            yield key, value, depth
            yield from _walk(value, depth + 1)
    elif isinstance(node, list):
        for item in cast(list[Any], node):
            yield from _walk(item, depth + 1)


def schema_safety(schema: Json) -> list[str]:
    """The registry's publication rules for a JSON Schema (ADR 0033, decision 6)."""
    found: list[str] = []
    if len(json.dumps(schema, ensure_ascii=False).encode("utf-8")) > MAX_SCHEMA_BYTES:
        found.append(f"larger than {MAX_SCHEMA_BYTES} bytes")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as error:
        found.append(f"not a valid JSON Schema 2020-12: {error.message}")
    for key, value, depth in _walk(schema):
        if depth > MAX_DEPTH:
            found.append(f"nested deeper than {MAX_DEPTH}")
            break
        if key == "$ref" and isinstance(value, str) and not (value.startswith("#") or REGISTRY_REF.match(value)):
            found.append(f"$ref {value!r} is neither local nor a registry reference")
        patterns: list[str] = []
        if key == "pattern" and isinstance(value, str):
            patterns.append(value)
        if key == "patternProperties" and isinstance(value, dict):
            patterns.extend(str(p) for p in cast(Json, value))
        for pattern in patterns:
            if len(pattern) > MAX_PATTERN:
                found.append(f"pattern longer than {MAX_PATTERN} characters")
            if BACKREFERENCE.search(pattern):
                found.append(f"pattern {pattern!r} has a backreference")
            if NESTED_QUANTIFIER.search(pattern):
                found.append(f"pattern {pattern!r} quantifies a group that holds a quantifier")
    return found


def _identity(document: Document, kind_directory: str) -> list[str]:
    found: list[str] = []
    body = document.body
    match = FILE_NAME.match(document.path.name)
    if match is None:
        return [f"{document.label}: file name is not <name>.v<version>.json"]
    if KIND_DIRECTORIES.get(document.kind) != kind_directory:
        found.append(f"{document.label}: kind {document.kind!r} does not belong in {kind_directory}/")
    expected = f"baton:{document.kind}/{match['name']}@{match['version']}"
    if body.get("ref") != expected:
        found.append(f"{document.label}: ref {body.get('ref')!r} does not match the file ({expected!r})")
    if body.get("name") != match["name"] or body.get("version") != int(match["version"]):
        found.append(f"{document.label}: name and version do not match the file name")
    if "key" in body and body["key"] != body.get("name"):
        found.append(f"{document.label}: key {body['key']!r} differs from the name {body.get('name')!r}")
    return found


def _placeholders(template: str) -> list[str]:
    return re.findall(r"\{([a-z_.]+)\}", template)


def _schema_has(schema: Json, dotted: str) -> bool:
    node: Json = schema
    for part in dotted.split("."):
        properties = cast(Json, node.get("properties", {}))
        child = properties.get(part)
        if not isinstance(child, dict):
            return False
        node = cast(Json, child)
    return True


def _reachable(start: str, edges: dict[str, set[str]]) -> set[str]:
    seen = {start}
    queue = deque([start])
    while queue:
        for target in edges.get(queue.popleft(), set()):
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return seen


def playbook_problems(playbook: Json, known: dict[str, set[str]], applies_to: dict[str, set[str]]) -> list[str]:
    """The procedure rules of one playbook (ADR 0034) against the known keys of every other kind."""
    found: list[str] = []
    steps = cast(list[Json], playbook.get("steps", []))
    keys = [str(step.get("key")) for step in steps]
    found += [f"step {key!r} appears {count} times" for key, count in Counter(keys).items() if count > 1]
    by_key = {str(step.get("key")): step for step in steps}
    inputs = {str(item.get("name")) for item in cast(list[Json], playbook.get("inputs", []))}
    start = str(playbook.get("start"))
    if start not in by_key:
        found.append(f"start step {start!r} does not exist")
    item_type = playbook.get("item_type")
    if item_type is not None and item_type not in known["item-type"]:
        found.append(f"item type {item_type!r} does not exist")

    edges: dict[str, set[str]] = {}
    reverse: dict[str, set[str]] = {}
    for step in steps:
        key = str(step.get("key"))
        outcomes = [str(outcome) for outcome in cast(list[str], step.get("outcomes", []))]
        performer = cast(Json, step.get("performer", {}))
        if "capability" in performer and performer["capability"] not in known["capability"]:
            found.append(f"step {key!r}: capability {performer['capability']!r} does not exist")
        for name in cast(list[str], step.get("inputs", [])):
            if name not in inputs:
                found.append(f"step {key!r}: input {name!r} is not a playbook input")
        for result in cast(list[Json], step.get("results", [])):
            if result.get("kind") not in known["result-kind"]:
                found.append(f"step {key!r}: result kind {result.get('kind')!r} does not exist")
            if "max" in result and int(result["max"]) < int(result["min"]):
                found.append(f"step {key!r}: result {result.get('kind')!r} has max below min")
        for check in cast(list[Json], step.get("checks", [])):
            check_kind = str(check.get("kind"))
            if check_kind not in known["check-kind"]:
                found.append(f"step {key!r}: check kind {check_kind!r} does not exist")
            elif "on" in check and not ({"*", str(check["on"])} & applies_to.get(check_kind, set())):
                found.append(f"step {key!r}: check kind {check_kind!r} does not apply to {check['on']!r}")
        for criterion in cast(list[Json], step.get("entry_criteria", [])) + cast(
            list[Json], step.get("exit_criteria", [])
        ):
            found += [f"step {key!r}: {problem}" for problem in _criterion_problems(criterion, by_key, inputs, known)]
        transitions = cast(list[Json], step.get("transitions", []))
        handled = Counter(str(transition.get("on")) for transition in transitions)
        for outcome in outcomes:
            if handled[outcome] != 1:
                found.append(f"step {key!r}: outcome {outcome!r} has {handled[outcome]} transitions, not 1")
        for transition in transitions:
            on, target = str(transition.get("on")), str(transition.get("to"))
            if on not in outcomes:
                found.append(f"step {key!r}: transition on undeclared outcome {on!r}")
            if target != "end" and target not in by_key:
                found.append(f"step {key!r}: transition to unknown step {target!r}")
            edges.setdefault(key, set()).add(target)
            reverse.setdefault(target, set()).add(key)
        if step.get("from_template") and playbook.get("name") != "single-step":
            found.append(f"step {key!r}: from_template is only for the single-step procedure")

    if start in by_key:
        unreachable = sorted(set(by_key) - _reachable(start, edges))
        found += [f"step {key!r} is not reachable from the start" for key in unreachable]
    reaches_end = _reachable("end", reverse)
    found += [f"step {key!r} can never reach the end" for key in sorted(set(by_key) - reaches_end)]
    return found


def _criterion_problems(
    criterion: Json, steps: dict[str, Json], inputs: set[str], known: dict[str, set[str]]
) -> list[str]:
    found: list[str] = []
    kind = criterion.get("type")
    if kind == "step_closed":
        target = steps.get(str(criterion.get("step")))
        if target is None:
            found.append(f"criterion names unknown step {criterion.get('step')!r}")
        elif "outcome" in criterion and criterion["outcome"] not in cast(list[str], target.get("outcomes", [])):
            found.append(
                f"criterion names outcome {criterion['outcome']!r} that step {criterion.get('step')!r} "
                "cannot close with"
            )
    elif kind == "input_present" and criterion.get("input") not in inputs:
        found.append(f"criterion names unknown input {criterion.get('input')!r}")
    elif kind == "results_present":
        if criterion.get("kind") not in known["result-kind"]:
            found.append(f"criterion names unknown result kind {criterion.get('kind')!r}")
        if "from_step" in criterion and criterion["from_step"] not in steps:
            found.append(f"criterion names unknown step {criterion['from_step']!r}")
    return found


def problems(root: Path) -> list[str]:
    """Every problem of the documents under ``root`` (the contracts directory); an empty list means all are valid."""
    registry, metas, found = _meta_registry(root)
    documents: list[Document] = []
    for kind_directory in sorted(set(KIND_DIRECTORIES.values())):
        for path in sorted((root / kind_directory).glob("*.json")):
            try:
                document = Document(path, _load(path))
            except json.JSONDecodeError as error:
                found.append(f"{kind_directory}/{path.name}: not JSON: {error.msg}")
                continue
            documents.append(document)
            found += _identity(document, kind_directory)
            meta = metas.get(str(document.body.get("meta")))
            if meta is None:
                found.append(f"{document.label}: meta-schema {document.body.get('meta')!r} does not exist")
                continue
            validator = Draft202012Validator(meta, registry=registry)
            errors = list(validator.iter_errors(document.body))  # pyright: ignore[reportUnknownMemberType]
            for error in sorted(errors, key=lambda e: list(e.absolute_path)):
                pointer = "/" + "/".join(str(part) for part in error.absolute_path)
                found.append(f"{document.label}: {pointer}: {error.message}")
            embedded = EMBEDDED_SCHEMAS.get(document.kind)
            if embedded and isinstance(document.body.get(embedded), dict):
                found += [
                    f"{document.label}: {embedded}: {p}" for p in schema_safety(cast(Json, document.body[embedded]))
                ]

    refs = Counter(str(document.body.get("ref")) for document in documents)
    found += [f"ref {ref!r} appears {count} times" for ref, count in refs.items() if count > 1]
    known: dict[str, set[str]] = {kind: set() for kind in KIND_DIRECTORIES}
    for document in documents:
        known.setdefault(document.kind, set()).add(document.name)
    playbook_refs = {str(document.body.get("ref")) for document in documents if document.kind == "playbook"}
    applies_to = {
        document.name: set(cast(list[str], document.body.get("applies_to", [])))
        for document in documents
        if document.kind == "check-kind"
    }
    prefixes = Counter(str(d.body.get("prefix")) for d in documents if d.kind == "item-type")
    found += [f"item type prefix {prefix!r} is used {count} times" for prefix, count in prefixes.items() if count > 1]

    for document in documents:
        body = document.body
        if document.kind == "item-type":
            if body.get("procedure") not in playbook_refs:
                found.append(f"{document.label}: procedure {body.get('procedure')!r} does not exist")
            for check in cast(list[Json], body.get("required_checks", [])):
                if check.get("kind") not in known["check-kind"]:
                    found.append(f"{document.label}: check kind {check.get('kind')!r} does not exist")
                elif "on" in check and not ({"*", str(check["on"])} & applies_to.get(str(check["kind"]), set())):
                    found.append(f"{document.label}: check kind {check['kind']!r} does not apply to {check['on']!r}")
            for result_kind in cast(list[str], body.get("result_kinds", [])):
                if result_kind not in known["result-kind"]:
                    found.append(f"{document.label}: result kind {result_kind!r} does not exist")
        elif document.kind == "check-kind":
            for result_kind in cast(list[str], body.get("applies_to", [])):
                if result_kind != "*" and result_kind not in known["result-kind"]:
                    found.append(f"{document.label}: applies to unknown result kind {result_kind!r}")
        elif document.kind == "result-kind":
            template = body.get("natural_key")
            details = body.get("details_schema")
            if isinstance(template, str) and isinstance(details, dict):
                for placeholder in _placeholders(template):
                    if not _schema_has(cast(Json, details), placeholder):
                        found.append(
                            f"{document.label}: natural key placeholder {{{placeholder}}} is not a details property"
                        )
        elif document.kind == "playbook":
            found += [f"{document.label}: {problem}" for problem in playbook_problems(body, known, applies_to)]
    return found


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    root = Path(arguments[0]) if arguments else ROOT / "contracts"
    found = problems(root)
    if found:
        for problem in found:
            print(problem, file=sys.stderr)
        return 1
    count = sum(1 for directory in set(KIND_DIRECTORIES.values()) for _ in (root / directory).glob("*.json"))
    print(f"contract documents: {count} documents, all valid against their meta-schemas and each other")
    return 0


if __name__ == "__main__":
    sys.exit(main())
