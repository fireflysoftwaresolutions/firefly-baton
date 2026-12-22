"""Milestones of projects on PostgreSQL (ADR 0045 decision 4, D142; data-model.md "Plans, assignment, the board,
projects and teams"): written once per change, versioned, never deleted; read as a project's list, as the next open
milestone of each project (``Project.next_milestone``, and ``Project.milestone`` for v1 clients), and as their items'
progress.

A milestone's name is unique in its project after NFC normalization (``milestones_name_uq``): the service normalizes
it before it writes, and a second one of the same name, stored by a concurrent unit first, raises
``MilestoneNameTaken`` (in a savepoint, so the unit goes on). At most 200 per project, counted by the service under
the project row's lock. The progress counts read ``work_items`` by ``work_items_milestone_ix``, only in the projects
the reader may see.

:class:`SqlMilestones` implements the portfolio's ``MilestoneRepository`` and ``MilestoneHistory``: the reads that
take a ``moment`` read ``milestones`` and its history as of it (ADR 0036), in the same orders.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import (
    ARRAY,
    Select,
    Uuid,
    and_,
    cast,
    column,
    func,
    insert,
    literal,
    literal_column,
    select,
    table,
    true,
    tuple_,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from baton_server.portfolio.adapters.persistence.models import MilestoneModel
from baton_server.portfolio.application.milestones import MilestoneNameTaken
from baton_server.portfolio.application.ports import MilestoneHistory, MilestoneRepository
from baton_server.portfolio.domain.milestones import Milestone, MilestoneState
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest
from baton_server.shared.persistence.pages import position as keyset_after
from baton_server.shared.persistence.positions import AsOfKey, AsOfReader, Moment, keyset_as_of
from baton_server.shared.persistence.records import text_fields, text_id, write_versioned
from baton_server.shared.persistence.retryable import sqlstate

UNIQUE_VIOLATION = "23505"
OPEN = MilestoneState.OPEN.value
LAST_DAY = dt.date(9999, 12, 31)
"""The sort key of a milestone without a due date: after every dated one."""

# Read-only: work's items (layout.md: a context reads another's tables by name only).
_items = table(
    "work_items", column("org_id"), column("milestone_id"), column("project_id"), column("state"), schema="baton"
)


def _milestone(row: MilestoneModel, texts: Mapping[uuid.UUID, TextField]) -> Milestone:
    return Milestone(
        id=row.id,
        org_id=row.org_id,
        project_id=row.project_id,
        name=row.name,
        created_at=row.created_at,
        due_date=row.due_date,
        description=texts.get(row.description_text_id) if row.description_text_id is not None else None,
        state=MilestoneState(row.state),
        closed_at=row.closed_at,
        version=row.version,
    )


def _changes(milestone: Milestone) -> dict[str, Any]:
    return {
        "name": milestone.name,
        "due_date": milestone.due_date,
        "description_text_id": text_id(milestone.description, "milestones.description_text_id"),
        "state": milestone.state.value,
        "closed_at": milestone.closed_at,
        "version": milestone.version,
    }


def next_open_statement(org_id: uuid.UUID, project_ids: Sequence[uuid.UUID]) -> Select[MilestoneModel]:
    """The next open milestone of each project by due date (none last), then name: one probe of
    ``milestones_next_ix`` per project (a ``LATERAL`` first row), whatever the number of milestones."""
    projects = func.unnest(cast(literal(list(project_ids)), ARRAY(Uuid))).table_valued("project_id").render_derived()
    first = (
        select(MilestoneModel)
        .where(
            MilestoneModel.org_id == org_id,
            MilestoneModel.project_id == projects.c.project_id,
            MilestoneModel.state == OPEN,
        )
        .order_by(MilestoneModel.due_date.asc().nulls_last(), MilestoneModel.name, MilestoneModel.id)
        .limit(1)
        .lateral("first_open")
    )
    return select(aliased(MilestoneModel, first)).select_from(projects).join(first, true())


def progress_statement(
    org_id: uuid.UUID, milestone_ids: Sequence[uuid.UUID], *, visible_projects: Collection[uuid.UUID]
) -> Select[Any, Any, int]:
    """Each milestone's items by state (``work_items_milestone_ix``), in the visible projects only."""
    visible = sorted(visible_projects)
    return (
        select(_items.c.milestone_id, _items.c.state, func.count())
        .where(
            _items.c.org_id == org_id,
            _items.c.milestone_id.in_(milestone_ids),
            _items.c.project_id.in_(visible) if visible else literal_column("false"),
        )
        .group_by(_items.c.milestone_id, _items.c.state)
    )


_DUE_KEYS = (
    AsOfKey("due_key", compute=lambda columns: func.coalesce(columns.due_date, literal(LAST_DAY))),
    AsOfKey("name"),
)
"""The list's order as keys of an as_of page: due date (none last), then name, then id."""


@repository
class SqlMilestones(Repository[MilestoneModel, tuple[uuid.UUID, uuid.UUID]], MilestoneRepository, MilestoneHistory):
    async def _milestones(self, org_id: uuid.UUID, rows: Sequence[MilestoneModel]) -> list[Milestone]:
        texts = await text_fields(self._require_session(), org_id, [row.description_text_id for row in rows])
        return [_milestone(row, texts) for row in rows]

    async def add(self, milestone: Milestone) -> None:
        """``MilestoneNameTaken`` when the project has a milestone of that name."""
        try:
            async with self._require_session().begin_nested():
                await self._require_session().execute(
                    insert(MilestoneModel).values(
                        org_id=milestone.org_id,
                        id=milestone.id,
                        project_id=milestone.project_id,
                        created_at=milestone.created_at,
                        **_changes(milestone),
                    )
                )
        except IntegrityError as error:
            if sqlstate(error) == UNIQUE_VIOLATION:
                raise MilestoneNameTaken from error
            raise

    async def save(self, milestone: Milestone, *, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - a versioned write
        """``StaleVersion`` (412) when the milestone moved since ``based_on``; ``MilestoneNameTaken`` on a rename to
        a name the project has."""
        try:
            async with self._require_session().begin_nested():
                await write_versioned(
                    self._require_session(),
                    MilestoneModel,
                    {"org_id": milestone.org_id, "id": milestone.id},
                    _changes(milestone),
                    based_on=based_on,
                )
        except IntegrityError as error:
            if sqlstate(error) == UNIQUE_VIOLATION:
                raise MilestoneNameTaken from error
            raise

    async def get(
        self, org_id: uuid.UUID, milestone_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Milestone | None:
        """The milestone; as of ``moment``, the version valid then (None when it did not exist then)."""
        if moment is not None:
            row = await AsOfReader(self._require_session()).one(
                MilestoneModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == milestone_id)
            )
        else:
            row = await self._require_session().get(MilestoneModel, (org_id, milestone_id), populate_existing=True)
        return (await self._milestones(org_id, [row]))[0] if row is not None else None

    async def many(self, org_id: uuid.UUID, milestone_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Milestone]:
        """The milestones of ``milestone_ids`` in one read; unknown ids are absent."""
        if not milestone_ids:
            return {}
        rows = list(
            await self._require_session().scalars(
                select(MilestoneModel).where(
                    MilestoneModel.org_id == org_id, MilestoneModel.id.in_(sorted(set(milestone_ids)))
                )
            )
        )
        return {milestone.id: milestone for milestone in await self._milestones(org_id, rows)}

    async def by_name(self, org_id: uuid.UUID, project_id: uuid.UUID, name: str) -> Milestone | None:
        """The project's milestone of that name, NFC as stored (``milestones_name_uq``)."""
        row = await self._require_session().scalar(
            select(MilestoneModel).where(
                MilestoneModel.org_id == org_id, MilestoneModel.project_id == project_id, MilestoneModel.name == name
            )
        )
        return (await self._milestones(org_id, [row]))[0] if row is not None else None

    async def list(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        state: MilestoneState | str | None,
        page: PageRequest,
        *,
        moment: Moment | None = None,
    ) -> Page[Milestone]:
        """A project's milestones by due date (none last), then name and id, in pages (``milestones_project_ix``);
        as of ``moment``, the versions valid then in the same order, with the same cursor form."""
        if moment is not None:
            wanted = MilestoneState(state).value if state is not None else None

            def where(t: Any) -> Any:
                criteria = [t.c.org_id == org_id, t.c.project_id == project_id]
                return and_(*criteria, t.c.state == wanted) if wanted is not None else and_(*criteria)

            past, cursor = await keyset_as_of(
                self._require_session(), MilestoneModel, moment, where, page, org_id=org_id, keys=_DUE_KEYS
            )
            return Page(await self._milestones(org_id, past), cursor)
        after = keyset_after(page, MilestoneModel, org_id=org_id, sort_property=["due_key", "name"])
        criteria: list[Any] = [MilestoneModel.org_id == org_id, MilestoneModel.project_id == project_id]
        if state is not None:
            criteria.append(MilestoneModel.state == MilestoneState(state).value)
        due_key = MilestoneModel.due_key
        if after is not None:
            last_due, last_name, last_id = after.keys["due_key"], after.keys["name"], after.keys["id"]
            criteria.append(
                tuple_(due_key, MilestoneModel.name, MilestoneModel.id) > tuple_(literal(last_due), last_name, last_id)
            )
        rows = list(
            await self._require_session().scalars(
                select(MilestoneModel)
                .where(*criteria)
                .order_by(due_key, MilestoneModel.name, MilestoneModel.id)
                .limit(page.limit + 1)
            )
        )
        kept = rows[: page.limit]
        found = await self._milestones(org_id, kept)
        if len(rows) <= page.limit:
            return Page(found, None)
        last = kept[-1]
        return Page(found, Cursor(((last.due_date or LAST_DAY).isoformat(), last.name), last.id).encode())

    async def count(self, org_id: uuid.UUID, project_id: uuid.UUID) -> int:  # pyright: ignore[reportIncompatibleMethodOverride] - a project's count
        """The project's milestones, any state (the limit of 200)."""
        return int(
            await self._require_session().scalar(
                select(func.count()).where(MilestoneModel.org_id == org_id, MilestoneModel.project_id == project_id)
            )
            or 0
        )

    async def next_open(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> Mapping[uuid.UUID, Milestone]:
        """Each project's next open milestone; projects without one are absent. As of ``moment``, the milestones
        open then, the first of each project in the same order (``DISTINCT ON`` over the versions valid then)."""
        if not project_ids:
            return {}
        wanted = sorted(set(project_ids))
        if moment is None:
            rows = list(await self._require_session().scalars(next_open_statement(org_id, wanted)))
        else:
            rows = await AsOfReader(self._require_session()).models(
                MilestoneModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.project_id.in_(wanted), t.c.state == OPEN),
                order_by=lambda c: [c.project_id, c.due_date.asc().nulls_last(), c.name, c.id],
                first_of=lambda c: [c.project_id],
            )
        return {milestone.project_id: milestone for milestone in await self._milestones(org_id, rows)}

    async def progress(
        self, org_id: uuid.UUID, milestone_ids: Collection[uuid.UUID], *, visible_projects: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Mapping[str, int]]:
        """Each milestone's items by state; the work port's ``milestone_counts`` answers the contract's counts."""
        if not milestone_ids:
            return {}
        found: dict[uuid.UUID, dict[str, int]] = {}
        for milestone_id, state, count in await self._require_session().execute(
            progress_statement(org_id, sorted(set(milestone_ids)), visible_projects=visible_projects)
        ):
            found.setdefault(milestone_id, {})[state] = int(count)
        return found
