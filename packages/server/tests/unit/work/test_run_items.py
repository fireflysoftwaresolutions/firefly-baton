"""The item a step's run serves, as every step's ``WorkUnit`` names it (R57.15, D580): only an item the reader may
see, of a visible project or, with no project, of a visible initiative, with its title, due date and whether it is
overdue."""

import datetime as dt
import uuid
from collections.abc import Sequence

from baton_server.shared.kernel.principal import ProjectRole
from baton_server.shared.kernel.work_units import RunItem
from baton_server.work.application.load import run_items
from baton_server.work.application.ports import Seen
from baton_server.work.domain.items import Actor, ItemType, WorkItem

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
STUDY, FINANCE, LAUNCH, OTHER = (uuid.UUID(int=n, version=4) for n in (1, 2, 3, 4))
NOW = dt.datetime(2026, 12, 23, 9, tzinfo=dt.UTC)


def item(human_id: str, title: str, *, project: uuid.UUID | None, initiative: uuid.UUID | None = None) -> WorkItem:
    created, _ = WorkItem.create(
        id=uuid.uuid4(),
        org_id=ORG,
        human_id=human_id,
        type=ItemType("research"),
        project_id=project,
        initiative_id=initiative,
        title=title,
        actor=Actor(ANA, ProjectRole.CONTRIBUTOR),
        now=NOW,
        due_date=dt.date(2027, 1, 15),
    )
    return created


async def test_a_run_item_is_named_only_when_its_project_or_its_initiative_is_visible() -> None:
    pricing = item("RS-ihu5cyodam75", "EU pricing study", project=STUDY)
    ledger = item("RS-ihu5cyodam76", "Reconcile the finance ledger", project=FINANCE)
    brief = item("RS-ihu5cyodam77", "Launch brief", project=None, initiative=LAUNCH)
    memo = item("RS-ihu5cyodam78", "Board memo", project=None, initiative=OTHER)
    asked: list[list[uuid.UUID]] = []

    async def overdue(org_id: uuid.UUID, items: Sequence[WorkItem]) -> set[uuid.UUID]:
        asked.append([found.id for found in items])
        return {pricing.id}

    seen = Seen(frozenset({STUDY}), initiatives=frozenset({LAUNCH}))
    named = await run_items(ORG, [pricing, ledger, brief, memo], seen, overdue)

    assert named == {
        pricing.id: RunItem("RS-ihu5cyodam75", "EU pricing study", dt.date(2027, 1, 15), True),
        brief.id: RunItem("RS-ihu5cyodam77", "Launch brief", dt.date(2027, 1, 15), False),
    }
    assert sorted(asked[0], key=str) == sorted([pricing.id, brief.id], key=str)
