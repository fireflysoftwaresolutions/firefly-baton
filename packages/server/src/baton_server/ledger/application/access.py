"""Who may see and change ledger records: the token's scopes and the caller's role on the record's project.

A result belongs to a project or to none; one without a project (a document version recorded for the
organization) is visible to every member of the organization and to service accounts with the read scope.
"""

from __future__ import annotations

import uuid

from pyfly.container import service

from baton_protocol.problems import ProblemType
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.errors import Forbidden, NotFound
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope


def require_scope(principal: Principal, scope: Scope) -> None:
    if not principal.has_scope(scope):
        raise Forbidden(
            f"The token lacks the {scope.value} scope this operation needs.",
            slug=ProblemType.INSUFFICIENT_SCOPE,
            extensions={"scope": scope.value},
        )


@service
class LedgerAccess:
    def __init__(self, portfolio: PortfolioApi) -> None:
        self._portfolio = portfolio

    async def roles(self, principal: Principal) -> dict[uuid.UUID, ProjectRole]:
        return await self._portfolio.roles(principal)

    async def require_visible(self, principal: Principal, project_id: uuid.UUID | None, kind: str) -> ProjectRole:
        """The caller's role on the record's project; 404 when the project is invisible (R1.5)."""
        if project_id is None:
            return ProjectRole.CONTRIBUTOR if principal.member_id is not None else ProjectRole.VIEWER
        role = (await self.roles(principal)).get(project_id)
        if role is None:
            raise NotFound(kind)
        return role

    async def require_contributor(self, principal: Principal, project_id: uuid.UUID | None, kind: str) -> None:
        """Contributors and maintainers record and approve (viewers read); archived projects refuse writes."""
        if project_id is None:
            if principal.member_id is None and principal.service_account_id is None:
                raise Forbidden("Only members and service accounts record ledger facts.")
            return
        await self._portfolio.require_project(principal, project_id, ProjectRole.CONTRIBUTOR, writable=True)
