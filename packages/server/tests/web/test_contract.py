"""The served routes and contracts/openapi.yaml agree (C-BE-02, deny by default).

Every route of every ``@rest_controller`` (and ``@sse_mapping``) in ``baton_server`` must be an operation of the
contract, carry ``@pre_authorize``, and carry exactly the expression its operation's ``x-baton-authorization``
gives: ``permitAll`` for a public operation, else its scopes as ``hasPermission('scope:<name>')`` joined with
``and``, plus ``hasPermission('role:admin')`` where the operation's role is admin. The authentication filter's
public list must be the contract's public operations. Project roles and ownership are the handlers' to check.
"""

import importlib
import inspect
import pkgutil
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
import yaml
from pyfly.web import OncePerRequestFilter

import baton_server
from baton_server.integration.console.reports import CspReportFilter
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.web.principal import ADMIN_ROLE_PERMISSION, scope_expression
from baton_server.shared.web.security import PUBLIC_OPERATIONS

CONTRACT = Path(__file__).resolve().parents[4] / "contracts" / "openapi.yaml"


def _filter_takes(filter_class: type[OncePerRequestFilter]) -> Callable[[str], bool]:
    """Whether the filter answers a request to ``path`` itself, by its own rule (``should_not_filter``)."""

    def takes(path: str) -> bool:
        request = SimpleNamespace(url=SimpleNamespace(path=path))
        return not filter_class.should_not_filter(cast("Any", None), request)

    return takes


# The operations a request filter answers before any controller, with the filter whose rule takes the path.
FILTERED_OPERATIONS: Mapping[tuple[str, str], Callable[[str], bool]] = {
    ("POST", "/v1/csp-reports"): _filter_takes(CspReportFilter),
}
METHODS = ("get", "post", "put", "patch", "delete")
_PARAMETER = re.compile(r"\{[^}]+\}")


@dataclass(frozen=True)
class Operation:
    operation_id: str
    method: str
    path: str
    scopes: tuple[Scope, ...]
    roles: str
    release: str | None = None
    """``x-baton-release``: ``next`` or ``later`` for an operation this release does not build yet."""

    @property
    def public(self) -> bool:
        return self.roles == "public"

    def expression(self) -> str:
        if self.public:
            return "permitAll"
        expression = scope_expression(*self.scopes)
        if self.roles == "admin":
            expression += f" and hasPermission('{ADMIN_ROLE_PERMISSION}')"
        return expression


@dataclass(frozen=True)
class Route:
    controller: str
    method: str
    path: str
    expression: str | None


def shape(path: str) -> str:
    """The path with every parameter as ``{}``: the contract names them in camelCase, Python in snake_case."""
    return _PARAMETER.sub("{}", path)


def operations() -> dict[tuple[str, str], Operation]:
    document = cast("Mapping[str, Any]", yaml.safe_load(CONTRACT.read_text(encoding="utf-8")))
    found: dict[tuple[str, str], Operation] = {}
    for path, item in cast("Mapping[str, Mapping[str, Any]]", document["paths"]).items():
        for method in METHODS:
            spec = item.get(method)
            if spec is None:
                continue
            authorization = spec["x-baton-authorization"]
            scopes = tuple(Scope(scope) for scope in authorization.get("scopes") or [])
            found[(method.upper(), shape(path))] = Operation(
                spec["operationId"],
                method.upper(),
                path,
                scopes,
                str(authorization["roles"]),
                spec.get("x-baton-release"),
            )
    return found


def _modules() -> Iterator[Any]:
    for info in pkgutil.walk_packages(baton_server.__path__, prefix="baton_server."):
        if ".adapters.web" in info.name or info.name.startswith(
            ("baton_server.integration.", "baton_server.shared.web")
        ):
            yield importlib.import_module(info.name)


def routes() -> list[Route]:
    found: list[Route] = []
    seen: set[type] = set()
    for module in _modules():
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if cls in seen or cls.__module__ != module.__name__:
                continue
            if getattr(cls, "__pyfly_stereotype__", "") != "rest_controller":
                continue
            seen.add(cls)
            base = str(getattr(cls, "__pyfly_request_mapping__", ""))
            for name, function in inspect.getmembers(cls, inspect.isfunction):
                mapping = getattr(function, "__pyfly_mapping__", None)
                stream = getattr(function, "__pyfly_sse_mapping__", None)
                if mapping is None and stream is None:
                    continue
                method = str(mapping["method"]).upper() if mapping is not None else "GET"
                spec = cast("Mapping[str, object]", mapping if mapping is not None else stream)
                path = base + str(spec["path"])
                found.append(
                    Route(
                        f"{cls.__qualname__}.{name}", method, path, getattr(function, "__pyfly_pre_authorize__", None)
                    )
                )
    return found


def test_the_contract_declares_an_authorization_for_every_operation() -> None:
    table = operations()
    assert len(table) >= 220
    assert all(operation.roles for operation in table.values())


def test_the_public_list_of_the_authentication_filter_is_the_contracts() -> None:
    public = {(operation.method, operation.path) for operation in operations().values() if operation.public}
    assert public == set(PUBLIC_OPERATIONS)


def test_every_route_is_an_operation_of_the_contract() -> None:
    """AC-487: The served routes are the contract's operations."""
    table = operations()
    unknown = sorted(
        f"{route.method} {route.path} ({route.controller})"
        for route in routes()
        if (route.method, shape(route.path)) not in table
    )
    assert unknown == []


def test_every_route_carries_the_authorization_of_its_operation() -> None:
    """AC-487: The served routes are the contract's operations."""
    table = operations()
    wrong: list[str] = []
    for route in routes():
        operation = table.get((route.method, shape(route.path)))
        if operation is None:
            continue
        if route.expression != operation.expression():
            wrong.append(f"{operation.operation_id}: {route.expression!r} != {operation.expression()!r}")
    assert wrong == []


def test_every_operation_is_served_or_marked_for_a_later_release() -> None:
    """An operation the contract publishes, and the CLI and the SDK call, answers: a route serves it, or a request
    filter its own path rule gives it to, or it is marked ``x-baton-release: next`` or ``later`` (D788). Anything
    else answers 404 to every client that follows the contract."""
    served = {(route.method, shape(route.path)) for route in routes()}
    filtered = {key for key, answers in FILTERED_OPERATIONS.items() if answers(key[1])}
    unserved = sorted(
        f"{operation.operation_id} ({operation.method} {operation.path})"
        for key, operation in operations().items()
        if key not in served and key not in filtered and operation.release not in ("next", "later")
    )
    assert unserved == []


def test_no_operation_is_served_twice() -> None:
    served = [(route.method, shape(route.path)) for route in routes()]
    assert len(served) == len(set(served))


@pytest.mark.parametrize(
    ("roles", "scopes", "expected"),
    [
        ("public", (), "permitAll"),
        ("admin", (Scope.ADMIN,), "hasPermission('scope:admin') and hasPermission('role:admin')"),
        ("the holder", (Scope.CLAIMS,), "hasPermission('scope:claims')"),
        ("admin or team lead", (Scope.ADMIN,), "hasPermission('scope:admin')"),
    ],
)
def test_the_expression_follows_the_operations_roles_and_scopes(
    roles: str, scopes: tuple[Scope, ...], expected: str
) -> None:
    assert Operation("op", "GET", "/v1/x", scopes, roles).expression() == expected
