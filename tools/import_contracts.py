"""Custom import-linter contracts for the dependency rules of docs/architecture/layout.md.

import-linter's own contract types forbid named modules. Some rules name what a package may import instead
("imports only the standard library and baton_protocol"), or count only the imports that run when a module is
loaded ("at module level"); these two contract types check those. The root pyproject.toml registers them under
``contract_types``. ``lint-imports`` puts the working directory on ``sys.path``, so run it from the repository root.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, cast

from grimp import ImportGraph
from importlinter import Contract, ContractCheck, fields, output


@dataclass(frozen=True)
class Violation:
    importer: str
    imported: str
    line_numbers: tuple[int, ...]


def _matching_modules(graph: ImportGraph, expressions: list[Any]) -> tuple[list[str], list[str]]:
    """Return the modules the expressions match in the graph, and the expressions that match nothing."""
    found: set[str] = set()
    missing: list[str] = []
    for expression in expressions:
        text = cast(str, expression.expression)
        matches = graph.find_matching_modules(text) if "*" in text else ({text} & graph.modules)
        if matches:
            found |= matches
        else:
            missing.append(text)
    return sorted(found), missing


def _within(module: str, package: str) -> bool:
    return module == package or module.startswith(package + ".")


@cache
def _package_directory(top_level: str) -> Path | None:
    """Locate a top-level package without importing it."""
    spec = importlib.util.find_spec(top_level)
    if spec is None or not spec.submodule_search_locations:
        return None
    return Path(next(iter(spec.submodule_search_locations)))


def _module_file(module: str) -> Path | None:
    top_level, _, rest = module.partition(".")
    directory = _package_directory(top_level)
    if directory is None:
        return None
    base = directory.joinpath(*rest.split(".")) if rest else directory
    for candidate in (base / "__init__.py", base.with_suffix(".py")):
        if candidate.is_file():
            return candidate
    return None


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    return isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"


def deferred_import_lines(source: str) -> frozenset[int]:
    """Line numbers of the import statements that do not run when the module is loaded.

    Those are the imports inside a function body and under ``if TYPE_CHECKING:``. Imports in a class body, or
    under any other ``if`` or ``try`` at module level, run at load time.
    """
    deferred: set[int] = set()

    def walk(node: ast.AST, inside: bool) -> None:
        if isinstance(node, ast.Import | ast.ImportFrom):
            if inside:
                deferred.add(node.lineno)
            return
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            inside = True
        if isinstance(node, ast.If) and _is_type_checking(node.test):
            for statement in node.body:
                walk(statement, True)
            for statement in node.orelse:
                walk(statement, inside)
            return
        for child in ast.iter_child_nodes(node):
            walk(child, inside)

    walk(ast.parse(source), False)
    return frozenset(deferred)


def _deferred_lines_of(module: str) -> frozenset[int]:
    path = _module_file(module)
    if path is None:
        return frozenset()
    return deferred_import_lines(path.read_text(encoding="utf-8"))


def _line_numbers(graph: ImportGraph, importer: str, imported: str) -> tuple[int, ...]:
    details = graph.get_import_details(importer=importer, imported=imported)
    return tuple(sorted({detail["line_number"] for detail in details}))


def _named_module(line_contents: str) -> str | None:
    """The dotted module an import statement names: ``from a.b import c`` -> ``a.b``; ``import a.b as c`` -> ``a.b``."""
    words = line_contents.strip().split()
    if len(words) >= 2 and words[0] in {"from", "import"}:
        return words[1].rstrip(",")
    return None


def _squashed_lines(
    graph: ImportGraph, importer: str, imported: str, allowed: list[str]
) -> tuple[tuple[int, ...], bool]:
    """For an external package that grimp squashed to its top-level name, the lines whose named submodule is not
    within an allowed module; the flag says whether every line was allowed."""
    details = graph.get_import_details(importer=importer, imported=imported)
    refused: set[int] = set()
    for detail in details:
        named = _named_module(str(detail["line_contents"]))
        if named is None or not any(_within(named, module) for module in allowed):
            refused.add(int(detail["line_number"]))
    return tuple(sorted(refused)), not refused


def _render_violations(violations: list[dict[str, Any]], guidance: str) -> None:
    for violation in violations:
        lines = ", ".join(f"l.{number}" for number in violation["line_numbers"]) or "line unknown"
        output.print_error(f"{violation['importer']} -> {violation['imported']} ({lines})", bold=False)
    output.new_line()
    if guidance:
        output.print(guidance)
        output.new_line()


class AllowedImportsContract(Contract):
    """The source packages import only the standard library, themselves and the allowed modules.

    Options:
        source_modules:     packages to check, with their descendants (module expressions; wildcards allowed).
        allowed_modules:    modules (and their descendants) the sources may import besides themselves.
        standard_library:   whether the standard library is allowed (default true).
        module_level_only:  count only the imports that run when a module is loaded, so that imports inside
                            functions and under ``if TYPE_CHECKING:`` are free (default false).
        broken_contract_guidance: text shown when the contract is broken.

    A source expression that matches no module yet is reported as a warning and checks nothing.
    """

    source_modules = fields.ListField(subfield=fields.ModuleExpressionField())
    allowed_modules = fields.ListField(subfield=fields.StringField(), required=False, default=[])
    standard_library = fields.BooleanField(required=False, default=True)
    module_level_only = fields.BooleanField(required=False, default=False)
    broken_contract_guidance = fields.TextField(required=False, default="")

    def check(self, graph: ImportGraph, verbose: bool, **kwargs: Any) -> ContractCheck:
        roots, missing = _matching_modules(graph, cast(list[Any], self.source_modules))
        allowed = cast(list[str], self.allowed_modules)
        module_level_only = bool(self.module_level_only)
        violations: list[Violation] = []
        for root in roots:
            for module in sorted({root} | graph.find_descendants(root)):
                deferred = _deferred_lines_of(module) if module_level_only else frozenset[int]()
                for imported in sorted(graph.find_modules_directly_imported_by(module)):
                    if self._is_allowed(imported, root, allowed):
                        continue
                    if graph.is_module_squashed(imported):
                        # grimp keeps an external package as its top-level name only, so an allowed submodule
                        # (pyfly.kernel) is checked against the import statement itself.
                        lines, all_allowed = _squashed_lines(graph, module, imported, allowed)
                        if all_allowed:
                            continue
                    else:
                        lines = _line_numbers(graph, module, imported)
                    if module_level_only and lines and all(line in deferred for line in lines):
                        continue
                    eager = tuple(line for line in lines if line not in deferred)
                    violations.append(Violation(module, imported, eager or lines))
        warnings = [f"No module matches {', '.join(missing)} yet; nothing to check there."] if missing else []
        return ContractCheck(
            kept=not violations,
            warnings=warnings,
            metadata={"violations": [violation.__dict__ for violation in violations]},
        )

    def _is_allowed(self, imported: str, root: str, allowed: list[str]) -> bool:
        if _within(imported, root) or any(_within(imported, module) for module in allowed):
            return True
        return bool(self.standard_library) and imported.partition(".")[0] in sys.stdlib_module_names

    def render_broken_contract(self, check: ContractCheck) -> None:
        _render_violations(check.metadata["violations"], cast(str, self.broken_contract_guidance))


class PublishedInterfaceContract(Contract):
    """Each container imports another container only through that container's published modules.

    Options:
        containers:         the packages that must stay independent (module expressions; wildcards allowed).
        published_modules:  module paths relative to a container that other containers may import, such as
                            ``application.api``; their descendants count as published too.
        broken_contract_guidance: text shown when the contract is broken.

    Only direct imports count: a published module may itself import its own container's internals. Containers
    that do not exist yet are reported as a warning.
    """

    containers = fields.ListField(subfield=fields.ModuleExpressionField())
    published_modules = fields.ListField(subfield=fields.StringField())
    broken_contract_guidance = fields.TextField(required=False, default="")

    def check(self, graph: ImportGraph, verbose: bool, **kwargs: Any) -> ContractCheck:
        containers, missing = _matching_modules(graph, cast(list[Any], self.containers))
        published = cast(list[str], self.published_modules)
        violations: list[Violation] = []
        for container in containers:
            for module in sorted({container} | graph.find_descendants(container)):
                for imported in sorted(graph.find_modules_directly_imported_by(module)):
                    owner = next((other for other in containers if _within(imported, other)), None)
                    if owner is None or owner == container:
                        continue
                    if any(_within(imported, f"{owner}.{tail}") for tail in published):
                        continue
                    violations.append(Violation(module, imported, _line_numbers(graph, module, imported)))
        warnings = [f"Not present yet: {', '.join(missing)}."] if missing else []
        return ContractCheck(
            kept=not violations,
            warnings=warnings,
            metadata={"violations": [violation.__dict__ for violation in violations]},
        )

    def render_broken_contract(self, check: ContractCheck) -> None:
        _render_violations(check.metadata["violations"], cast(str, self.broken_contract_guidance))


class RestrictedImportsContract(Contract):
    """Only the allowed importers may import the restricted modules.

    import-linter's ``protected`` contract does the same but refuses modules that nothing imports yet; this one
    checks nothing until they appear.

    Options:
        restricted_modules: modules (and their descendants) only the allowed importers may import.
        allowed_importers:  packages, with their descendants, that may import them (module expressions; wildcards
                            allowed).
        broken_contract_guidance: text shown when the contract is broken.
    """

    restricted_modules = fields.ListField(subfield=fields.StringField())
    allowed_importers = fields.ListField(subfield=fields.ModuleExpressionField())
    broken_contract_guidance = fields.TextField(required=False, default="")

    def check(self, graph: ImportGraph, verbose: bool, **kwargs: Any) -> ContractCheck:
        restricted = cast(list[str], self.restricted_modules)
        allowed_roots, _ = _matching_modules(graph, cast(list[Any], self.allowed_importers))
        violations: list[Violation] = []
        for module in sorted(graph.modules):
            if graph.is_module_squashed(module) or any(_within(module, root) for root in allowed_roots):
                continue
            for imported in sorted(graph.find_modules_directly_imported_by(module)):
                if any(_within(imported, name) for name in restricted):
                    violations.append(Violation(module, imported, _line_numbers(graph, module, imported)))
        return ContractCheck(
            kept=not violations,
            metadata={"violations": [violation.__dict__ for violation in violations]},
        )

    def render_broken_contract(self, check: ContractCheck) -> None:
        _render_violations(check.metadata["violations"], cast(str, self.broken_contract_guidance))
