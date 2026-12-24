"""Every console link the server writes opens a page of the console
(``console/projects/console/src/app/app.routes.ts``), so none can go stale again as the console's routes change.

A console link is a ``console_path``: a ``person-required`` answer's link to the console page where the person makes
the change, and the ``how`` of a unit of work. The test reads the server's source, not a run of it: every value given
to a ``console_path`` argument, key or parameter default, as a string, an f-string (each placeholder stands for one
id, or for a project's key where it names one), a choice of two, a module constant, or a function of the module that
returns one. A value passed on from a caller (``console_path=console_path``, ``unit.how.console_path``) is checked
where the caller writes it. Anything else fails the test, so a new way of building a link is read here before it
ships.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import baton_server

ROOT = Path(__file__).resolve().parents[4]
ROUTES = ROOT / "console" / "projects" / "console" / "src" / "app" / "app.routes.ts"
SERVER = Path(baton_server.__file__).resolve().parent

EXPECTED_ROUTES = {
    "/runs/:run": "docs/design/run-view.md: the Run tab's page; the Frontend engineer adds its route with the Run view",
}
"""Console pages a design gives that the console does not route yet, with the design that names them."""

ONE_ID = "x1"
PROJECT_KEY = "acme/eu-fee-launch"


@dataclass(frozen=True)
class Link:
    where: str
    path: str


def route_patterns() -> list[re.Pattern[str]]:
    """The console's routes as patterns: ``path: '…'`` (a ``:name`` segment is any one segment),
    ``projectMatcher([...])`` (a project key of 2 to 7 segments, then the module's segments) and ``inboxMatcher``
    (``/inbox``, or ``/inbox/`` and one item id, as ``core/routes.ts`` matches it); not the catch-all."""
    source = ROUTES.read_text(encoding="utf-8")
    patterns: list[re.Pattern[str]] = []
    for path in re.findall(r"\bpath:\s*'([^']*)'", source):
        if path in ("", "**"):
            continue
        segments = "/".join("[^/]+" if part.startswith(":") else re.escape(part) for part in path.split("/"))
        patterns.append(re.compile(f"^/{segments}$"))
    if re.search(r"\bmatcher:\s*inboxMatcher\b", source):
        patterns.append(re.compile(r"^/inbox(?:/[^/]+)?$"))
    for rest in re.findall(r"projectMatcher\(\[([^\]]*)\]\)", source):
        module = "".join(f"/{re.escape(part)}" for part in re.findall(r"'([^']*)'", rest))
        patterns.append(re.compile(f"^/projects(?:/[^/]+){{2,7}}{module}$"))
    for path in EXPECTED_ROUTES:
        segments = "/".join("[^/]+" if part.startswith(":") else re.escape(part) for part in path.strip("/").split("/"))
        patterns.append(re.compile(f"^/{segments}$"))
    return patterns


class _UnreadableError(Exception):
    pass


class _Module:
    """One server module: its string constants and its functions, to follow a link to where it is built."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        self.constants: dict[str, ast.expr] = {}
        self.functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        for node in ast.walk(self.tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                self.functions.setdefault(node.name, node)
        for node in self.tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                self.constants[node.targets[0].id] = node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
                self.constants[node.target.id] = node.value

    def where(self, node: ast.AST) -> str:
        return f"{self.path.relative_to(SERVER.parent)}:{getattr(node, 'lineno', 0)}"

    def samples(self, value: ast.expr, parameters: frozenset[str], depth: int = 0) -> list[str]:
        """The paths ``value`` can be, with sample ids; empty when it is passed on from a caller."""
        if depth > 5:
            raise _UnreadableError
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return [value.value]
        if isinstance(value, ast.Constant) and value.value is None:
            return []
        if isinstance(value, ast.JoinedStr):
            return ["".join(self._part(part) for part in value.values)]
        if isinstance(value, ast.Await):
            return self.samples(value.value, parameters, depth + 1)
        if isinstance(value, ast.IfExp):
            return [
                *self.samples(value.body, parameters, depth + 1),
                *self.samples(value.orelse, parameters, depth + 1),
            ]
        if isinstance(value, ast.Attribute) and value.attr == "console_path":
            return []  # passed on: the link was written where the object was built
        if isinstance(value, ast.Name):
            if value.id in parameters:
                return []  # passed on by the caller, which this test reads where it writes the link
            if value.id in self.constants:
                return self.samples(self.constants[value.id], frozenset(), depth + 1)
            raise _UnreadableError
        if isinstance(value, ast.Call):
            function = value.func
            name = function.id if isinstance(function, ast.Name) else getattr(function, "attr", None)
            defined = self.functions.get(name) if isinstance(name, str) else None
            if defined is None:
                raise _UnreadableError
            found: list[str] = []
            for node in ast.walk(defined):
                if isinstance(node, ast.Return) and node.value is not None:
                    found.extend(self.samples(node.value, frozenset(), depth + 1))
            return found
        raise _UnreadableError

    @staticmethod
    def _part(part: ast.expr) -> str:
        if isinstance(part, ast.Constant):
            return str(part.value)
        assert isinstance(part, ast.FormattedValue)
        return PROJECT_KEY if "key" in ast.unparse(part.value) else ONE_ID

    def links(self) -> Iterator[Link | str]:
        """Each link of the module, or the place of one this test cannot read."""
        for function, node in _with_functions(self.tree):
            parameters = frozenset(_parameters(function)) if function is not None else frozenset()
            values: list[ast.expr] = []
            if isinstance(node, ast.Call):
                values = [keyword.value for keyword in node.keywords if keyword.arg == "console_path"]
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                values = [default for name, default in _defaults(node) if name == "console_path"]
            elif isinstance(node, ast.Dict):
                values = [
                    value
                    for key, value in zip(node.keys, node.values, strict=True)
                    if isinstance(key, ast.Constant) and key.value == "console_path"
                ]
            for value in values:
                try:
                    yield from (Link(self.where(value), path) for path in self.samples(value, parameters))
                except _UnreadableError:
                    yield self.where(value)


def _defaults(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[tuple[str, ast.expr]]:
    """Each parameter of ``function`` that has a default, with it."""
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    yield from zip(
        (a.arg for a in positional[len(positional) - len(arguments.defaults) :]), arguments.defaults, strict=True
    )
    for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True):
        if default is not None:
            yield argument.arg, default


def _parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[str]:
    arguments = function.args
    for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs):
        yield argument.arg


def _with_functions(tree: ast.Module) -> Iterator[tuple[ast.FunctionDef | ast.AsyncFunctionDef | None, ast.AST]]:
    """Every node, with the innermost function around it."""

    def visit(
        node: ast.AST, function: ast.FunctionDef | ast.AsyncFunctionDef | None
    ) -> Iterator[tuple[ast.FunctionDef | ast.AsyncFunctionDef | None, ast.AST]]:
        for child in ast.iter_child_nodes(node):
            inner = child if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else function
            yield inner, child
            yield from visit(child, inner)

    yield from visit(tree, None)


def server_links() -> tuple[list[Link], list[str]]:
    links: list[Link] = []
    unreadable: list[str] = []
    for path in sorted(SERVER.rglob("*.py")):
        for found in _Module(path).links():
            (links if isinstance(found, Link) else unreadable).append(found)  # type: ignore[arg-type]
    return links, unreadable


def test_every_console_link_the_server_writes_opens_a_page_of_the_console() -> None:
    patterns = route_patterns()
    links, unreadable = server_links()

    assert unreadable == [], "console links this test cannot read; build them as a string, f-string or function"
    assert len(links) >= 30  # the scan found the server's links: a broken scan must not pass by finding none
    stale = [f"{link.where} {link.path}" for link in links if not any(p.match(link.path) for p in patterns)]
    assert stale == []


def test_the_route_reading_matches_the_consoles_own_addresses() -> None:
    """The patterns read from app.routes.ts open what the console opens, and not what it does not."""
    patterns = route_patterns()

    def opens(path: str) -> bool:
        return any(pattern.match(path) for pattern in patterns)

    assert opens("/items/T-ihu5cyodam75")
    assert opens("/projects/acme/eu-fee-launch/settings/members")
    assert opens("/projects/gitlab.com/group/sub/repo/work")
    assert opens("/org/teams/team_01jhg2c5ka7e8stxr7b9mq4v3d")
    assert not opens("/me")
    assert not opens("/plans/P-ihu5cyodam75/work")
    assert not opens("/projects/acme")  # a project key has two segments at least
