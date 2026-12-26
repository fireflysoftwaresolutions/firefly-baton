"""Handoffs and what they carry on PostgreSQL (data-model.md, "Handoffs and inbox"), as a pyfly ``@repository``,
the one writer of ``handoffs`` and ``handoff_items``.

A handoff keeps its sender whole (``sender_*``, through ``shared.persistence.attribution``), its context as the ids
of its stored texts and its carried claims, items and runs as ``handoff_items`` rows, with the claims a revocation
released from it as rows of kind ``released_claim`` (revision 0082). ``lock`` reads the row
``FOR UPDATE`` and is called only after the carried claims' scope locks (claims.md P10 step 2). Lists are newest
first, ``(created_at, id)``; pending, expiring and reminding handoffs are read with the partial indexes' state
predicate as literals.

``HandoffHistory`` reads a handoff and what it carried as of a past moment (ADR 0036) through ``AsOfReader``, with
the filters and the order of the present lists, so a past page has a present page's cursor.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository, Specification
from sqlalchemy import ColumnElement, Select, and_, delete, func, insert, literal_column, or_, select, text

from baton_server.handoffs.adapters.persistence.models import HandoffItemModel, HandoffModel
from baton_server.handoffs.application.ports import HandoffHistory, HandoffQuery, HandoffRepository
from baton_server.handoffs.domain.handoffs import Evidence, Handoff, HandoffState, Receiver, ReceiverKind, SenderKind
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.persistence.attribution import attribution_columns, attribution_of
from baton_server.shared.persistence.pages import bound, page_of, position, sort
from baton_server.shared.persistence.positions import AsOfReader, Moment, page_as_of
from baton_server.shared.persistence.records import write_versioned

SENDER = "sender_"
PENDING = tuple(state.value for state in HandoffState if state.pending)
CARRIED = {"claim": "claim_ids", "item": "item_ids", "run": "run_ids", "released_claim": "released_claim_ids"}


def _words(*values: str) -> list[Any]:
    return [literal_column(f"'{value}'") for value in values]  # enum values (lowercase words), never input


def is_pending(state: Any) -> Any:
    """``state IN ('proposed', 'acknowledged')`` with literals: the predicate of the pending indexes."""
    return state.in_(_words(*PENDING))


def _sender(row: HandoffModel) -> Attribution:
    sender = attribution_of(row.org_id, row, prefix=SENDER)
    if sender is None:
        raise ValueError(f"handoff {row.id} has no sender trust: every handoff is written with its whole sender")
    return sender


def _handoff(row: HandoffModel, carried: dict[str, list[uuid.UUID]]) -> Handoff:
    return Handoff(
        id=row.id,
        org_id=row.org_id,
        project_id=row.project_id,
        sender_kind=SenderKind(row.sender_kind),
        sender=_sender(row),
        receiver=Receiver(
            kind=ReceiverKind(row.receiver_kind),
            member_id=row.receiver_member_id,
            session_id=row.receiver_session_id,
            agent_id=row.receiver_agent_id,
            team_id=row.receiver_team_id,
        ),
        expires_at=row.expires_at,
        created_at=row.created_at,
        state=HandoffState(row.state),
        sender_team_id=row.sender_team_id,
        context={name: uuid.UUID(value) for name, value in (row.context or {}).items()},
        evidence=tuple(Evidence(kind=link["kind"], ref=link["ref"]) for link in row.evidence or []),
        claim_ids=tuple(sorted(carried.get("claim", []))),
        item_ids=tuple(sorted(carried.get("item", []))),
        run_ids=tuple(sorted(carried.get("run", []))),
        released_claim_ids=tuple(sorted(carried.get("released_claim", []))),
        next_reminder_at=row.next_reminder_at,
        acknowledged_at=row.acknowledged_at,
        decided_at=row.decided_at,
        decided_by_member_id=row.decided_by_member_id,
        accepting_session_id=row.accepting_session_id,
        claims_parked_until=row.claims_parked_until,
        decline_reason_text_id=row.decline_reason_text_id,
        dismissed_at=row.dismissed_at,
        version=row.version,
    )


def _mutable(handoff: Handoff) -> dict[str, Any]:
    """The columns a transition changes; who sent it, to whom, its context and what it carries never change."""
    return {
        "state": handoff.state.value,
        "next_reminder_at": handoff.next_reminder_at,
        "acknowledged_at": handoff.acknowledged_at,
        "decided_at": handoff.decided_at,
        "decided_by_member_id": handoff.decided_by_member_id,
        "accepting_session_id": handoff.accepting_session_id,
        "claims_parked_until": handoff.claims_parked_until,
        "decline_reason_text_id": handoff.decline_reason_text_id,
        "dismissed_at": handoff.dismissed_at,
    }


def _listed(columns: Any, org_id: uuid.UUID, query: HandoffQuery) -> list[ColumnElement[bool]]:
    """``listHandoffs``' filters over ``columns``: the model's attributes for the present, a table's columns (``t.c``)
    for the past."""
    criteria: list[ColumnElement[bool]] = [columns.org_id == org_id]
    sides: list[Any] = []
    if query.sent_by_member is not None:
        sides.append(columns.sender_member_id == query.sent_by_member)
    if query.received_by_member is not None:
        sides.append(columns.receiver_member_id == query.received_by_member)
    if query.received_team_ids:
        sides.append(columns.receiver_team_id.in_(sorted(query.received_team_ids)))
    if sides:
        criteria.append(or_(*sides))
    if query.project_id is not None:
        criteria.append(columns.project_id == query.project_id)
    if query.state is not None:
        criteria.append(columns.state == query.state.value)
    if query.pending is not None:
        criteria.append(is_pending(columns.state) if query.pending else ~is_pending(columns.state))
    if query.visible_project_ids is not None:
        visible: list[Any] = [columns.project_id.is_(None)]
        if query.visible_project_ids:
            visible.append(columns.project_id.in_(sorted(query.visible_project_ids)))
        criteria.append(or_(*visible))
    return criteria


@repository
class SqlHandoffs(Repository[HandoffModel, tuple[uuid.UUID, uuid.UUID]], HandoffRepository, HandoffHistory):
    """Handoffs between sessions, members, agents and teams (R35); ``get`` and ``list`` also answer as of a past
    moment (``HandoffHistory``)."""

    async def _handoffs(self, org_id: uuid.UUID, rows: Sequence[HandoffModel]) -> list[Handoff]:
        if not rows:
            return []
        carried: dict[uuid.UUID, dict[str, list[uuid.UUID]]] = {row.id: {} for row in rows}
        for handoff_id, kind, ref_id in await self._require_session().execute(
            select(HandoffItemModel.handoff_id, HandoffItemModel.kind, HandoffItemModel.ref_id).where(
                HandoffItemModel.org_id == org_id, HandoffItemModel.handoff_id.in_(list(carried))
            )
        ):
            carried[handoff_id].setdefault(kind, []).append(ref_id)
        return [_handoff(row, carried[row.id]) for row in rows]

    async def _handoffs_as_of(self, org_id: uuid.UUID, rows: Sequence[HandoffModel], moment: Moment) -> list[Handoff]:
        """Handoffs of past rows, each with what it carried as of ``moment`` (``handoff_items`` and its history)."""
        if not rows:
            return []
        ids = [row.id for row in rows]
        carried: dict[uuid.UUID, dict[str, list[uuid.UUID]]] = {row.id: {} for row in rows}
        for item in await AsOfReader(self._require_session()).models(
            HandoffItemModel,
            moment,
            lambda t: and_(t.c.org_id == org_id, t.c.handoff_id.in_(ids)),
            order_by=lambda c: [c.handoff_id, c.kind, c.ref_id],
        ):
            carried[item.handoff_id].setdefault(item.kind, []).append(item.ref_id)
        return [_handoff(row, carried[row.id]) for row in rows]

    async def _where(
        self, org_id: uuid.UUID, *criteria: Any, order: Sequence[Any] = (), limit: int | None = None
    ) -> list[Handoff]:
        statement = (
            select(HandoffModel)
            .where(HandoffModel.org_id == org_id, *criteria)
            .order_by(*order, HandoffModel.id)
            .execution_options(populate_existing=True)
        )
        if limit is not None:
            statement = statement.limit(limit)
        return await self._handoffs(org_id, list(await self._require_session().scalars(statement)))

    async def add(self, handoff: Handoff) -> None:
        """Insert the handoff and one ``handoff_items`` row per carried claim, item and run."""
        session = self._require_session()
        await session.execute(
            insert(HandoffModel).values(
                **attribution_columns(handoff.sender, prefix=SENDER),
                **_mutable(handoff),
                org_id=handoff.org_id,
                id=handoff.id,
                project_id=handoff.project_id,
                sender_kind=handoff.sender_kind.value,
                sender_team_id=handoff.sender_team_id,
                receiver_kind=handoff.receiver.kind.value,
                receiver_session_id=handoff.receiver.session_id,
                receiver_member_id=handoff.receiver.member_id,
                receiver_agent_id=handoff.receiver.agent_id,
                receiver_team_id=handoff.receiver.team_id,
                context={name: str(text_id) for name, text_id in sorted(handoff.context.items())},
                evidence=[{"kind": link.kind, "ref": link.ref} for link in handoff.evidence],
                expires_at=handoff.expires_at,
                created_at=handoff.created_at,
                version=handoff.version,
            )
        )
        items = [
            {"org_id": handoff.org_id, "handoff_id": handoff.id, "kind": kind, "ref_id": ref_id}
            for kind, field in CARRIED.items()
            for ref_id in sorted(set(getattr(handoff, field)))
        ]
        if items:
            await session.execute(insert(HandoffItemModel), items)

    async def get(self, org_id: uuid.UUID, handoff_id: uuid.UUID, *, moment: Moment | None = None) -> Handoff | None:
        """The handoff; as of ``moment``, the version valid then (None when it did not exist then)."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                HandoffModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == handoff_id)
            )
            found = await self._handoffs_as_of(org_id, [past] if past is not None else [], moment)
        else:
            found = await self._where(org_id, HandoffModel.id == handoff_id)
        return found[0] if found else None

    async def get_many(self, org_id: uuid.UUID, handoff_ids: Collection[uuid.UUID]) -> list[Handoff]:
        """The handoffs of ``handoff_ids`` that exist, read as ``list`` reads a page of them."""
        if not handoff_ids:
            return []
        return await self._where(org_id, HandoffModel.id.in_(sorted(handoff_ids)))

    async def lock(self, org_id: uuid.UUID, handoff_id: uuid.UUID) -> Handoff | None:
        """The handoff with its row ``FOR UPDATE`` (after the carried claims' scope locks)."""
        row = await self._require_session().scalar(
            select(HandoffModel)
            .where(HandoffModel.org_id == org_id, HandoffModel.id == handoff_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        found = await self._handoffs(org_id, [row] if row is not None else [])
        return found[0] if found else None

    async def save(self, handoff: Handoff, *, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """The mutable columns, ``WHERE version = based_on``; ``StaleVersion`` with the stored version otherwise. The
        claims it carries, and those a revocation released from it, are replaced by their difference when they
        changed (a member's removal records the claims its handover carried under the scope locks; a revocation moves
        claims from ``claim`` to ``released_claim``): the missing rows of each kind deleted, the new ones inserted, the
        others kept with their versions; the items and runs it carries never change."""
        session = self._require_session()
        await write_versioned(
            session,
            HandoffModel,
            {"org_id": handoff.org_id, "id": handoff.id},
            {**_mutable(handoff), "version": handoff.version},
            based_on=based_on,
        )
        for kind, wanted in (("claim", set(handoff.claim_ids)), ("released_claim", set(handoff.released_claim_ids))):
            await self._replace_items(session, handoff, kind, wanted)

    @staticmethod
    async def _replace_items(session: Any, handoff: Handoff, kind: str, wanted: set[uuid.UUID]) -> None:
        stored = set(
            await session.scalars(
                select(HandoffItemModel.ref_id).where(
                    HandoffItemModel.org_id == handoff.org_id,
                    HandoffItemModel.handoff_id == handoff.id,
                    HandoffItemModel.kind == kind,
                )
            )
        )
        if gone := sorted(stored - wanted):
            await session.execute(
                delete(HandoffItemModel).where(
                    HandoffItemModel.org_id == handoff.org_id,
                    HandoffItemModel.handoff_id == handoff.id,
                    HandoffItemModel.kind == kind,
                    HandoffItemModel.ref_id.in_(gone),
                )
            )
        if added := sorted(wanted - stored):
            await session.execute(
                insert(HandoffItemModel),
                [
                    {"org_id": handoff.org_id, "handoff_id": handoff.id, "kind": kind, "ref_id": ref_id}
                    for ref_id in added
                ],
            )

    async def list(
        self, org_id: uuid.UUID, query: HandoffQuery, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[Handoff]:
        """``listHandoffs``: newest first, then id; sent, received, or both, through ``handoffs_sender_ix``,
        ``handoffs_receiver_ix`` and ``handoffs_receiver_team_ix``. As of ``moment``, the versions valid then, in the
        same order and with cursors of the same form."""
        if moment is not None:
            past = await page_as_of(
                self._require_session(),
                HandoffModel,
                moment,
                lambda t: and_(*_listed(t.c, org_id, query)),
                page,
                org_id=org_id,
                sort_property="created_at",
                item=lambda row: row,
                descending=True,
            )
            return Page(await self._handoffs_as_of(org_id, list(past.items), moment), past.next_cursor)
        order = sort("created_at")
        after = position(page, HandoffModel, org_id=org_id, sort_property="created_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(*_listed(root, org_id, query))

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        handoffs = {handoff.id: handoff for handoff in await self._handoffs(org_id, window.items)}
        return page_of(window, lambda row: handoffs[row.id], sort_property="created_at")

    async def _due_ids(self, org_id: uuid.UUID, column: Any, at: dt.datetime, limit: int) -> list[uuid.UUID]:
        rows = await self._require_session().scalars(
            select(HandoffModel.id)
            .where(HandoffModel.org_id == org_id, is_pending(HandoffModel.state), column <= at)
            .order_by(column, HandoffModel.id)
            .limit(limit)
        )
        return list(rows)

    async def due(self, org_id: uuid.UUID, at: dt.datetime, limit: int) -> list[uuid.UUID]:
        """Pending handoffs whose window ended by ``at``, earliest first (``handoffs_expiry_ix``); no row lock."""
        return await self._due_ids(org_id, HandoffModel.expires_at, at, limit)

    async def reminders_due(self, org_id: uuid.UUID, at: dt.datetime, limit: int) -> list[uuid.UUID]:
        """Pending handoffs whose reminder is due by ``at``, earliest first (``handoffs_reminder_ix``); no row lock."""
        return await self._due_ids(org_id, HandoffModel.next_reminder_at, at, limit)

    async def due_organizations(self) -> list[uuid.UUID]:
        """Organizations with something due, handoffs and reminders among it (``baton_due_organizations()``, a
        definer function read before any organization is bound)."""
        rows = await self._require_session().scalars(
            text("SELECT id FROM baton.baton_due_organizations() AS due (id) ORDER BY id")
        )
        return list(rows)

    async def since(
        self,
        org_id: uuid.UUID,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None = None,
        *,
        moment: Moment | None = None,
    ) -> list[Handoff]:
        """Handoffs created or decided at or after ``since`` in ``project_ids``, the member's as sender, receiving
        member or decider when ``member_id`` is given; newest first by the later of the two times, then id. As of
        ``moment``, the versions valid then: a handoff decided after it counts by its creation alone."""
        if not project_ids:
            return []
        wanted = list(project_ids)

        def latest(c: Any) -> Any:
            return func.greatest(c.created_at, func.coalesce(c.decided_at, c.created_at))

        def criteria(c: Any) -> list[Any]:
            found: list[Any] = [c.project_id.in_(wanted), or_(c.created_at >= since, c.decided_at >= since)]
            if member_id is not None:
                found.append(
                    or_(
                        c.sender_member_id == member_id,
                        c.receiver_member_id == member_id,
                        c.decided_by_member_id == member_id,
                    )
                )
            return found

        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                HandoffModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, *criteria(t.c)),
                order_by=lambda c: [latest(c).desc(), c.id.desc()],
            )
            return await self._handoffs_as_of(org_id, past, moment)
        return await self._where(
            org_id, *criteria(HandoffModel), order=(latest(HandoffModel).desc(), HandoffModel.id.desc())
        )

    async def pending_for(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        team_ids: Collection[uuid.UUID],
        project_id: uuid.UUID | None,
        limit: int,
    ) -> list[Handoff]:
        """Pending handoffs the member or one of its teams receives, newest first (``handoffs_pending_member_ix``,
        ``handoffs_pending_team_ix``)."""
        receivers: list[Any] = [HandoffModel.receiver_member_id == member_id]
        if team_ids:
            receivers.append(HandoffModel.receiver_team_id.in_(sorted(team_ids)))
        criteria: list[Any] = [is_pending(HandoffModel.state), or_(*receivers)]
        if project_id is not None:
            criteria.append(HandoffModel.project_id == project_id)
        return await self._where(org_id, *criteria, order=[HandoffModel.created_at.desc()], limit=limit)

    async def accepted_for(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID, since: dt.datetime, limit: int
    ) -> list[Handoff]:
        """Handoffs the member accepted in the project since ``since`` and has not dismissed, newest decision first
        (``handoffs_accepted_ix``)."""
        return await self._where(
            org_id,
            HandoffModel.state == literal_column(f"'{HandoffState.ACCEPTED.value}'"),
            HandoffModel.dismissed_at.is_(None),
            HandoffModel.receiver_member_id == member_id,
            HandoffModel.project_id == project_id,
            HandoffModel.decided_at >= since,
            order=[HandoffModel.decided_at.desc()],
            limit=limit,
        )
