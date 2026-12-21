"""The REST contract at runtime: every operation's ``x-baton-authorization`` from ``contracts/openapi.yaml``.

The router refuses to start when a served route has no operation in the contract or the operation declares no
authorization (C-BE-02, deny by default), and checks the operation's scopes against the caller's before the
controller runs; roles and ownership are checked by each use case.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.principal import Principal, Scope

METHODS = ("get", "post", "put", "patch", "delete")


@dataclass(frozen=True, slots=True)
class Operation:
    operation_id: str
    method: str
    path: str
    scopes: frozenset[Scope]
    roles: str

    @property
    def public(self) -> bool:
        return self.roles == "public"


class ContractError(RuntimeError):
    """A served route the contract does not authorize: the server does not start."""


def _pattern(path: str) -> re.Pattern[str]:
    escaped = re.escape(path)
    return re.compile("^" + re.sub(r"\\\{[A-Za-z_]+\\\}", r"[^/]+", escaped) + "$")


class OperationTable:
    def __init__(self, operations: Iterable[Operation]) -> None:
        self._operations = list(operations)
        self._by_template = {(op.method, op.path): op for op in self._operations}
        self._patterns = [(op, _pattern(op.path)) for op in self._operations]

    @classmethod
    def load(cls, path: Path) -> OperationTable:
        document = cast("Mapping[str, Any]", yaml.safe_load(path.read_text(encoding="utf-8")))
        operations: list[Operation] = []
        for route, item in cast("Mapping[str, Mapping[str, Any]]", document.get("paths", {})).items():
            for method in METHODS:
                spec = item.get(method)
                if not isinstance(spec, Mapping):
                    continue
                spec = cast("Mapping[str, Any]", spec)
                authorization = spec.get("x-baton-authorization")
                if not isinstance(authorization, Mapping):
                    raise ContractError(f"{method.upper()} {route} declares no x-baton-authorization")
                authorization = cast("Mapping[str, Any]", authorization)
                scopes = frozenset(Scope(str(scope)) for scope in authorization.get("scopes") or [])
                operations.append(
                    Operation(
                        str(spec["operationId"]),
                        method.upper(),
                        str(route),
                        scopes,
                        str(authorization.get("roles", "")),
                    )
                )
        return cls(operations)

    def __len__(self) -> int:
        return len(self._operations)

    def by_template(self, method: str, path: str) -> Operation | None:
        return self._by_template.get((method.upper(), path))

    def match(self, method: str, path: str) -> Operation | None:
        exact = self.by_template(method, path)
        if exact is not None:
            return exact
        for operation, pattern in self._patterns:
            if operation.method == method.upper() and pattern.match(path):
                return operation
        return None

    def require_routes(self, routes: Iterable[tuple[str, str]]) -> None:
        """Every served ``(method, template)`` must be a contract operation with an authorization rule."""
        missing = [f"{method} {path}" for method, path in routes if self.by_template(method, path) is None]
        if missing:
            raise ContractError("routes without an operation in contracts/openapi.yaml: " + ", ".join(sorted(missing)))

    def public_paths(self) -> frozenset[str]:
        return frozenset(op.path for op in self._operations if op.public and "{" not in op.path)


def require_scopes(operation: Operation, principal: Principal | None) -> None:
    """Deny by default: a non-public operation needs a principal holding every scope it declares."""
    if operation.public:
        return
    if principal is None:
        from baton_server.shared.kernel.errors import Unauthorized

        raise Unauthorized
    missing = sorted(scope.value for scope in operation.scopes - principal.scopes)
    if missing:
        from baton_protocol.problems import ProblemType

        raise Forbidden(f"The {', '.join(missing)} scope is required.", slug=ProblemType.INSUFFICIENT_SCOPE)


def contract_path() -> Path:
    """``contracts/openapi.yaml`` of the repository, or the copy packaged next to the server (``BATON_CONTRACT``)."""
    import os

    configured = os.environ.get("BATON_CONTRACT")
    if configured:
        return Path(configured)
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "contracts" / "openapi.yaml"
        if candidate.is_file():
            return candidate
    raise ContractError("contracts/openapi.yaml was not found; set BATON_CONTRACT")
