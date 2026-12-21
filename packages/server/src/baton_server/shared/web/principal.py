"""The caller on pyfly's security context, and the per-operation authorization of ``@pre_authorize``.

``BatonAuthenticationFilter`` resolves the credentials into a ``Principal`` and sets a ``BatonSecurityContext`` on
the request: pyfly's ``SecurityContext`` with the principal typed, its scopes as ``scope:<name>`` permissions, the
organization role as a role, and the organization and member as the ``baton.org_id`` and ``baton.member_id``
attributes the tenant setting reads. Controllers read the caller with ``current_principal()`` and put it in the
command or query they send; handlers never read the context.

Every controller method carries ``@pre_authorize`` with the scopes of its operation's ``x-baton-authorization``:
``hasPermission('scope:claims')``, ``hasPermission('role:admin')`` where the operation's role is admin, or
``permitAll`` for a public operation. ``BatonPermissionEvaluator`` answers those; a project role, ownership and the
step-up window (database time) are checked by the handler.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pyfly.container import component
from pyfly.context import post_construct, pre_destroy
from pyfly.context.request_context import RequestContext
from pyfly.security import SecurityContext, SecurityContextHolder, set_permission_evaluator

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Forbidden, Unauthorized
from baton_server.shared.kernel.principal import OrgRole, Principal, Scope

ORG_ATTRIBUTE = "baton.org_id"
MEMBER_ATTRIBUTE = "baton.member_id"
SCOPE_PERMISSION = "scope:"
ADMIN_ROLE_PERMISSION = "role:admin"


@dataclass(frozen=True)
class BatonSecurityContext(SecurityContext):
    """pyfly's security context with baton's principal typed."""

    principal: Principal | None = None


def security_context_for(principal: Principal) -> BatonSecurityContext:
    attributes = {ORG_ATTRIBUTE: str(principal.org_id)}
    if principal.member_id is not None:
        attributes[MEMBER_ATTRIBUTE] = str(principal.member_id)
    actor = principal.member_id or principal.service_account_id
    return BatonSecurityContext(
        user_id=str(actor) if actor is not None else str(principal.org_id),
        roles=[principal.org_role.value] if principal.org_role is not None else [],
        permissions=sorted(SCOPE_PERMISSION + scope.value for scope in principal.scopes),
        attributes=attributes,
        principal=principal,
    )


def optional_principal() -> Principal | None:
    context = RequestContext.current()
    security = context.security_context if context is not None else None
    if security is None:
        security = SecurityContextHolder.get_context()
    return security.principal if isinstance(security, BatonSecurityContext) else None


def current_principal() -> Principal:
    principal = optional_principal()
    if principal is None:
        raise Unauthorized
    return principal


def scope_expression(*scopes: Scope) -> str:
    """The ``@pre_authorize`` expression for an operation that needs every one of ``scopes``."""
    if not scopes:
        return "isAuthenticated"
    return " and ".join(f"hasPermission('{SCOPE_PERMISSION}{scope.value}')" for scope in scopes)


@component
class BatonPermissionEvaluator:
    """Answers ``hasPermission('scope:<name>')`` and ``hasPermission('role:admin')`` from the caller's principal.

    A missing scope refuses with ``insufficient-scope`` and a missing role with ``forbidden``, as the contract
    names them, instead of pyfly's generic denial.
    """

    @post_construct
    def install(self) -> None:
        set_permission_evaluator(self)

    @pre_destroy
    def uninstall(self) -> None:
        set_permission_evaluator(None)

    def has_permission(self, context: Any, target: Any, permission: str, *, target_type: str | None = None) -> bool:
        principal = context.principal if isinstance(context, BatonSecurityContext) else None
        if principal is None:
            raise Unauthorized
        if permission.startswith(SCOPE_PERMISSION):
            name = permission.removeprefix(SCOPE_PERMISSION)
            try:
                scope = Scope(name)
            except ValueError:
                raise Forbidden(f"Unknown scope {name}.") from None
            if not principal.has_scope(scope):
                raise Forbidden(f"The {scope.value} scope is required.", slug=ProblemType.INSUFFICIENT_SCOPE)
            return True
        if permission == ADMIN_ROLE_PERMISSION:
            if principal.org_role is not OrgRole.ADMIN:
                raise Forbidden("This operation needs an organization admin.")
            return True
        raise Forbidden(f"Unknown permission {permission}.")
