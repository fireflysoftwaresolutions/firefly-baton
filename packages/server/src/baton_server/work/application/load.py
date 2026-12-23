"""What a reader may see of the work, as My work, its counts and every load read it (R25.7, R57.16, R59.6, D525).

``seen_by`` answers the ``Seen`` of a principal from the portfolio's rights at the time of the call, ``as_of`` reads
included (ADR 0036): the projects the principal may see, the initiatives whose items without a project it may read,
and for runs in no project the member whose own runs and open steps it sees, or every such run for an admin or an
auditor. A token limited to some projects sees no run outside them. Nothing is cached: each read works it out again,
so a step that closes or moves takes its run out of sight at the next read.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence

from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.kernel.work_units import RunItem
from baton_server.work.application.ports import Seen
from baton_server.work.domain.items import WorkItem

type Overdue = Callable[[uuid.UUID, Sequence[WorkItem]], Awaitable[set[uuid.UUID]]]


async def seen_by(portfolio: PortfolioApi, principal: Principal) -> Seen:
    """The principal's ``Seen``, from its visible projects and initiatives now."""
    projects = await portfolio.visible_projects(principal)
    initiatives = await portfolio.initiatives(principal)
    return seen_of(principal, projects, initiatives)


def seen_of(principal: Principal, projects: Collection[uuid.UUID], initiatives: Mapping[uuid.UUID, object]) -> Seen:
    """``Seen`` from the projects and initiatives the caller already read for ``principal``."""
    limited = principal.project_ids is not None
    return Seen(
        projects=frozenset(projects),
        initiatives=frozenset(initiatives),
        member_id=None if limited else principal.member_id,
        every_run=principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR) and not limited,
    )


def item_seen(item: WorkItem, seen: Seen) -> bool:
    """An item the reader may see, by the rule My work's SQL reads (``board.item_seen``): of a visible project, or
    with no project, of a visible initiative."""
    if item.project_id is not None:
        return item.project_id in seen.projects
    return item.initiative_id is not None and item.initiative_id in seen.initiatives


async def run_items(
    org_id: uuid.UUID, items: Iterable[WorkItem], seen: Seen, overdue: Overdue
) -> dict[uuid.UUID, RunItem]:
    """The items steps' runs serve, as a step's ``WorkUnit`` names them, for those the reader may see: each one's
    id, title and due date, and whether that date has fallen due (``overdue``, the reads' moment's answer)."""
    visible = sorted((item for item in items if item_seen(item, seen)), key=lambda item: str(item.id))
    late = await overdue(org_id, visible) if visible else set[uuid.UUID]()
    return {item.id: RunItem(item.human_id, item.title, item.due_date, item.id in late) for item in visible}
