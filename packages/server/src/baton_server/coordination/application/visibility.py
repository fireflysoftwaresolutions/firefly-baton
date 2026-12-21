"""Which claims a reader may see, and so list or count (D185): a source bound to several projects puts their claims
in one scope, and a reader sees only the claims of projects it may see, and those of no project."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from baton_server.coordination.application.ports import Projects
from baton_server.coordination.domain.claims import Claim
from baton_server.shared.kernel.principal import Principal


async def readable_projects(
    projects: Projects | None, principal: Principal, claims: Iterable[Claim], *, shown: Iterable[Claim] = ()
) -> frozenset[uuid.UUID]:
    """The projects of ``claims`` the reader may see: within its token's project limit and with a role there, each
    project asked once. Without the portfolio (a slice that has none) only the projects of the claims already
    ``shown`` to the reader count, which never shows more than the full check would."""
    wanted = sorted({claim.project_id for claim in claims if claim.project_id is not None})
    if projects is None:
        known = {claim.project_id for claim in shown if claim.project_id is not None}
        return frozenset(project for project in wanted if project in known and principal.can_see_project(project))
    found: set[uuid.UUID] = set()
    for project_id in wanted:
        if principal.can_see_project(project_id) and await projects.role_of(principal, project_id) is not None:
            found.add(project_id)
    return frozenset(found)


def readable(claims: Iterable[Claim], visible: frozenset[uuid.UUID]) -> list[Claim]:
    """The claims of projects the reader may see, and those of no project (D185: no records and no counts of the
    others)."""
    return [claim for claim in claims if claim.project_id is None or claim.project_id in visible]
