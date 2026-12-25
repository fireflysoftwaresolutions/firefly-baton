"""Requests, inbox items and mentions on PostgreSQL (data-model.md, "Handoffs and inbox"), as pyfly
``@repository`` classes, one per port and each the one writer of its table.

A request keeps its sender and its answerer whole (``from_*`` and ``answered_by_*``, through
``shared.persistence.attribution``). Request lists are newest first, ``(created_at, id)`` as ``x-baton-sort``
declares, and read their indexes in order: a member's sent requests (``requests_from_ix``) and what it, its teams and
its agents received (``requests_addressee_ix`` on the one addressee). The inbox reads in its own order (D196):
``waiting_since``, ``ends_at`` (both nulls last), ``created_at`` newest first, the id, on ``inbox_items_order_ix``
for open items; the Done tab newest first on ``inbox_items_member_ix``. ``mentions`` is shared: the work context
reads a comment's mentions, and this context alone writes them.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data import Order
from pyfly.data.relational.sqlalchemy import Repository, Specification
from sqlalchemy import Select, and_, delete, func, insert, literal_column, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from baton_server.inbox.adapters.persistence.models import InboxItemModel, RequestModel
from baton_server.inbox.application.ports import (
    Direction,
    DuplicateTakeRequest,
    InboxQuery,
    InboxRepository,
    MentionRepository,
    MentionTarget,
    RequestHistory,
    RequestQuery,
    RequestRepository,
    RequestSubject,
    RequestSubjects,
)
from baton_server.inbox.domain.inbox import InboxItem, InboxKind, lock_warning_prefix
from baton_server.inbox.domain.requests import (
    Addressee,
    DeciderBasis,
    PassedOver,
    PassReason,
    Request,
    RequestKind,
    RequestState,
    TakeFor,
)
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.persistence.attribution import attribution_columns, attribution_of
from baton_server.shared.persistence.models import MentionModel
from baton_server.shared.persistence.pages import after_nulls_last, bound, page_of, position, sort, sort_by
from baton_server.shared.persistence.positions import AsOfKey, AsOfReader, Moment, keyset_as_of
from baton_server.shared.persistence.records import required_text_id, text_fields, text_id, write_versioned
from baton_server.shared.persistence.retryable import sqlstate

FROM = "from_"
ANSWERED_BY = "answered_by_"
OPEN = literal_column(f"'{RequestState.OPEN.value}'")
STEP_SUBJECT = "step:"
"""The ``subject_ref`` prefix of a request about a run step (``step:<stp_ id>``)."""
INBOX_ORDER = sort_by(Order.asc("waiting_since"), Order.asc("ends_at"), Order.desc("created_at"))
"""``listInbox``'s ``x-baton-sort`` (D196): ascending puts nulls last on PostgreSQL, as ``inbox_items_order_ix``."""
INBOX_KEYS = ("waiting_since", "ends_at", "created_at")
INBOX_NULLABLE = frozenset({"waiting_since", "ends_at"})


# -- requests -----------------------------------------------------------------------------------------------------
def _sender(org_id: uuid.UUID, row: RequestModel) -> Attribution:
    sender = attribution_of(org_id, row, prefix=FROM)
    if sender is None:
        raise ValueError(f"request {row.id} has no trust: every request is written with its whole sender")
    return sender


def _request_values(request: Request) -> dict[str, Any]:
    return {
        **attribution_columns(request.sender, prefix=FROM),
        **attribution_columns(request.answered_by, prefix=ANSWERED_BY),
        "org_id": request.org_id,
        "id": request.id,
        "kind": request.kind.value,
        "project_id": request.project_id,
        "subject_ref": request.subject_ref,
        "to_member_id": request.to.member_id,
        "to_team_id": request.to.team_id,
        "to_agent_id": request.to.agent_id,
        "text_id": required_text_id(request.text, "requests.text_id"),
        "due_at": request.due_at,
        "state": request.state.value,
        "answer_text_id": text_id(request.answer_text, "requests.answer_text_id"),
        "answered_at": request.answered_at,
        "created_at": request.created_at,
        "take_for": request.take_for.value if request.take_for is not None else None,
        "decider_basis": request.decider_basis.value if request.decider_basis is not None else None,
        "passed_over": [
            {
                "member": str(passed.member_id),
                "reason": passed.reason.value,
                "until": passed.until.isoformat() if passed.until is not None else None,
            }
            for passed in request.passed_over
        ],
    }


def _passed_over(stored: Any) -> tuple[PassedOver, ...]:
    return tuple(
        PassedOver(
            uuid.UUID(entry["member"]),
            PassReason(entry["reason"]),
            dt.date.fromisoformat(entry["until"]) if entry.get("until") else None,
        )
        for entry in stored or []
    )


def _accepted(row: RequestModel) -> bool | None:
    """A take request's answer, which its state records: answered is accepted, declined is not."""
    if row.kind != RequestKind.TAKE.value:
        return None
    return {RequestState.ANSWERED.value: True, RequestState.DECLINED.value: False}.get(row.state)


TAKE_OPEN_UNIQUE = "requests_take_open_uq"
"""One open take request per requester (a person, or an agent) and unit (R56.7)."""


def _unique(error: IntegrityError, constraint: str) -> bool:
    """Whether ``error`` is a unique violation (23505) of ``constraint``."""
    cause = getattr(error.orig, "__cause__", None)
    return sqlstate(error) == "23505" and constraint in (
        getattr(cause, "constraint_name", None),
        getattr(error.orig, "constraint_name", None),
    )


def _request_criteria(root: Any, org_id: uuid.UUID, query: RequestQuery) -> list[Any]:
    """``listRequests``' filters over the model or a table's columns: sent by the member, received by it, its teams
    or its agents, or both, narrowed by state and project."""
    addressees = sorted({query.member_id, *query.team_ids, *query.agent_ids})
    sent = root.from_member_id == query.member_id
    received = root.addressee_id.in_(addressees)
    sides = {Direction.SENT: sent, Direction.RECEIVED: received}
    criteria: list[Any] = [
        root.org_id == org_id,
        sides[query.direction] if query.direction is not None else or_(sent, received),
    ]
    if query.state is not None:
        criteria.append(root.state == query.state.value)
    if query.project_id is not None:
        criteria.append(root.project_id == query.project_id)
    return criteria


_NEWEST_FIRST = (AsOfKey("created_at", descending=True),)
"""``listRequests``' order as keys of an as_of page: newest first, then the id."""


@repository
class SqlRequests(
    Repository[RequestModel, tuple[uuid.UUID, uuid.UUID]], RequestRepository, RequestHistory, RequestSubjects
):
    """Requests between members, teams and agents (R37). As ``RequestHistory``, the reads that take a ``moment`` read
    ``requests`` and its history as of it (ADR 0036), with the current reads' filters and orders."""

    async def _requests(self, org_id: uuid.UUID, rows: Sequence[RequestModel]) -> list[Request]:
        texts = await text_fields(
            self._require_session(), org_id, [*(row.text_id for row in rows), *(row.answer_text_id for row in rows)]
        )
        return [
            Request(
                id=row.id,
                org_id=row.org_id,
                kind=RequestKind(row.kind),
                project_id=row.project_id,
                subject_ref=row.subject_ref,
                sender=_sender(org_id, row),
                to=Addressee(member_id=row.to_member_id, team_id=row.to_team_id, agent_id=row.to_agent_id),
                text=texts[row.text_id],
                due_at=row.due_at,
                created_at=row.created_at,
                state=RequestState(row.state),
                answered_by=attribution_of(org_id, row, prefix=ANSWERED_BY),
                answer_text=texts[row.answer_text_id] if row.answer_text_id is not None else None,
                answered_at=row.answered_at,
                version=row.version,
                take_for=TakeFor(row.take_for) if row.take_for is not None else None,
                decider_basis=DeciderBasis(row.decider_basis) if row.decider_basis is not None else None,
                passed_over=_passed_over(row.passed_over),
                accepted=_accepted(row),
            )
            for row in rows
        ]

    async def subjects(
        self, org_id: uuid.UUID, request_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, RequestSubject]:
        """Subject and project of the requests of these ids, in one query on the primary key."""
        if not request_ids:
            return {}
        rows = await self._require_session().execute(
            select(RequestModel.id, RequestModel.subject_ref, RequestModel.project_id).where(
                RequestModel.org_id == org_id, RequestModel.id.in_(sorted(set(request_ids)))
            )
        )
        return {row.id: RequestSubject(row.subject_ref, row.project_id) for row in rows}

    async def get(self, org_id: uuid.UUID, request_id: uuid.UUID, *, moment: Moment | None = None) -> Request | None:
        """The request; as of ``moment``, the version valid then (None when it did not exist then)."""
        if moment is not None:
            row = await AsOfReader(self._require_session()).one(
                RequestModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == request_id)
            )
        else:
            row = await self._require_session().get(RequestModel, (org_id, request_id), populate_existing=True)
        found = await self._requests(org_id, [row] if row is not None else [])
        return found[0] if found else None

    async def add(self, request: Request) -> None:
        """Insert; a second open take request of one requester and unit, stored by a concurrent unit first, fails
        ``requests_take_open_uq`` and raises ``DuplicateTakeRequest`` (in a savepoint, so the unit goes on)."""
        session = self._require_session()
        try:
            async with session.begin_nested():
                await session.execute(insert(RequestModel).values(**_request_values(request), version=request.version))
        except IntegrityError as error:
            if _unique(error, TAKE_OPEN_UNIQUE):
                raise DuplicateTakeRequest(str(request.id)) from error
            raise

    async def save(self, request: Request, *, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        values = {name: value for name, value in _request_values(request).items() if name not in ("org_id", "id")}
        await write_versioned(
            self._require_session(),
            RequestModel,
            {"org_id": request.org_id, "id": request.id},
            {**values, "version": request.version},
            based_on=based_on,
        )

    async def list(
        self, org_id: uuid.UUID, query: RequestQuery, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[Request]:
        """``listRequests``: newest first; sent by the member, received by it, its teams or its agents, or both. As
        of ``moment``, the versions valid then, with the same filters, order and cursor form."""
        if moment is not None:
            rows, cursor = await keyset_as_of(
                self._require_session(),
                RequestModel,
                moment,
                lambda t: and_(*_request_criteria(t.c, org_id, query)),
                page,
                org_id=org_id,
                keys=_NEWEST_FIRST,
            )
            return Page(await self._requests(org_id, rows), cursor)
        order = sort("created_at")
        after = position(page, RequestModel, org_id=org_id, sort_property="created_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(*_request_criteria(root, org_id, query))

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        requests = {request.id: request for request in await self._requests(org_id, window.items)}
        return page_of(window, lambda row: requests[row.id], sort_property="created_at")

    async def open_about(
        self, org_id: uuid.UUID, subject_ref: str, *, moment: Moment | None = None
    ) -> Sequence[Request]:
        """The open requests about one subject, oldest first (``requests_open_subject_ix``); as of ``moment``, those
        open then."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                RequestModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.subject_ref == subject_ref, t.c.state == OPEN),
                order_by=lambda c: [c.created_at, c.id],
            )
            return await self._requests(org_id, past)
        rows = list(
            await self._require_session().scalars(
                select(RequestModel)
                .where(
                    RequestModel.org_id == org_id,
                    RequestModel.subject_ref == subject_ref,
                    RequestModel.state == OPEN,
                )
                .order_by(RequestModel.created_at, RequestModel.id)
                .execution_options(populate_existing=True)
            )
        )
        return await self._requests(org_id, rows)

    async def open_take_counts(
        self, org_id: uuid.UUID, subject_refs: Collection[str], *, moment: Moment | None = None
    ) -> Mapping[str, int]:
        """How many open take requests each subject has (``requests_open_subject_ix``), now or as of ``moment``, in
        one statement; a subject with none is left out."""
        if not subject_refs:
            return {}
        wanted, take = sorted(set(subject_refs)), literal_column(f"'{RequestKind.TAKE.value}'")
        if moment is None:
            requests: Any = RequestModel.__table__
        else:
            requests = (
                AsOfReader(self._require_session())
                .union(
                    RequestModel,
                    moment,
                    lambda t: and_(t.c.org_id == org_id, t.c.subject_ref.in_(wanted), t.c.state == OPEN),
                )
                .subquery("requests_then")
            )
        found = requests.c
        rows = await self._require_session().execute(
            select(found.subject_ref, func.count())
            .where(found.org_id == org_id, found.subject_ref.in_(wanted), found.state == OPEN, found.kind == take)
            .group_by(found.subject_ref)
        )
        return {str(subject): int(count) for subject, count in rows}

    async def _open_takes(self, org_id: uuid.UUID, *criteria: Any) -> Sequence[Request]:
        rows = list(
            await self._require_session().scalars(
                select(RequestModel)
                .where(
                    RequestModel.org_id == org_id,
                    *criteria,
                    RequestModel.kind == literal_column(f"'{RequestKind.TAKE.value}'"),
                    RequestModel.state == OPEN,
                )
                .order_by(RequestModel.created_at, RequestModel.id)
                .execution_options(populate_existing=True)
            )
        )
        return await self._requests(org_id, rows)

    async def open_takes_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> Sequence[Request]:
        """One requester's open take requests in a project, a person's own (no agent) or one agent's, oldest first
        (``requests_take_requester_ix``): what the organization's limits count."""
        return await self._open_takes(
            org_id,
            RequestModel.project_id == project_id if project_id is not None else RequestModel.project_id.is_(None),
            RequestModel.from_member_id == member_id,
            RequestModel.from_agent_id == agent_id if agent_id is not None else RequestModel.from_agent_id.is_(None),
        )

    async def open_takes_by(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> Sequence[Request]:
        """The open take requests the member, or one of their agents, sent in ``project_ids`` (every project when
        None; none for an empty collection), oldest first: what a removal withdraws (D190). One read: by
        ``requests_take_requester_ix`` for named projects, by ``requests_take_open_uq`` (the requester first) for
        every project."""
        if project_ids is not None and not project_ids:
            return []
        criteria: list[Any] = [RequestModel.from_member_id == member_id]
        if project_ids is not None:
            criteria.append(RequestModel.project_id.in_(sorted(set(project_ids))))
        return await self._open_takes(org_id, *criteria)

    async def open_takes_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Request]:
        """Every open take request of a project, oldest first (``requests_take_requester_ix``): an archive withdraws
        them."""
        return await self._open_takes(org_id, RequestModel.project_id == project_id)

    async def open_step_approvals(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Request]:
        """The project's open approval requests about a run step (``step:<id>``), oldest first
        (``requests_open_approvals_ix``)."""
        rows = list(
            await self._require_session().scalars(
                select(RequestModel)
                .where(
                    RequestModel.org_id == org_id,
                    RequestModel.project_id == project_id,
                    RequestModel.kind == literal_column(f"'{RequestKind.APPROVAL.value}'"),
                    RequestModel.state == OPEN,
                    func.starts_with(RequestModel.subject_ref, STEP_SUBJECT),
                )
                .order_by(RequestModel.created_at, RequestModel.id)
                .execution_options(populate_existing=True)
            )
        )
        return await self._requests(org_id, rows)

    async def due(self, org_id: uuid.UUID, now: dt.datetime, limit: int) -> Sequence[Request]:
        """Open requests past ``due_at``, earliest first, locked and skipped by another sweeper
        (``requests_open_due_ix``)."""
        rows = list(
            await self._require_session().scalars(
                select(RequestModel)
                .where(RequestModel.org_id == org_id, RequestModel.state == OPEN, RequestModel.due_at <= now)
                .order_by(RequestModel.due_at, RequestModel.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
        )
        return await self._requests(org_id, rows)


# -- inbox items --------------------------------------------------------------------------------------------------
def _item(row: InboxItemModel, texts: Mapping[uuid.UUID, TextField]) -> InboxItem:
    return InboxItem(
        id=row.id,
        org_id=row.org_id,
        member_id=row.member_id,
        kind=InboxKind(row.kind),
        ref_type=row.ref_type,
        ref_id=row.ref_id,
        project_id=row.project_id,
        summary=row.summary,
        created_at=row.created_at,
        group_key=row.group_key,
        taken_by_member_id=row.taken_by_member_id,
        done_at=row.done_at,
        reason=texts.get(row.reason_text_id) if row.reason_text_id is not None else None,
        waiting_since=row.waiting_since,
        ends_at=row.ends_at,
        initiative_id=row.initiative_id,
    )


async def _items(session: AsyncSession, org_id: uuid.UUID, rows: Sequence[InboxItemModel]) -> list[InboxItem]:
    """The items of ``rows`` with their reasons, read in one query."""
    texts = await text_fields(session, org_id, [row.reason_text_id for row in rows])
    return [_item(row, texts) for row in rows]


@repository
class SqlInbox(Repository[InboxItemModel, tuple[uuid.UUID, uuid.UUID]], InboxRepository):
    """Each member's inbox (R37.5): personal state, so items carry no version."""

    async def _where(self, *criteria: Any, order: Sequence[Any] = ()) -> list[InboxItem]:
        rows = await self._require_session().scalars(
            select(InboxItemModel)
            .where(*criteria)
            .order_by(*order, InboxItemModel.id)
            .execution_options(populate_existing=True)
        )
        found = list(rows)
        return await _items(self._require_session(), found[0].org_id, found) if found else []

    async def get(self, org_id: uuid.UUID, item_id: uuid.UUID) -> InboxItem | None:
        found = await self._where(InboxItemModel.org_id == org_id, InboxItemModel.id == item_id)
        return found[0] if found else None

    async def add(self, item: InboxItem) -> None:
        await self._require_session().execute(
            insert(InboxItemModel).values(
                org_id=item.org_id,
                id=item.id,
                member_id=item.member_id,
                kind=item.kind.value,
                ref_type=item.ref_type,
                ref_id=item.ref_id,
                project_id=item.project_id,
                group_key=item.group_key,
                summary=item.summary,
                created_at=item.created_at,
                taken_by_member_id=item.taken_by_member_id,
                done_at=item.done_at,
                reason_text_id=text_id(item.reason, "inbox_items.reason_text_id"),
                waiting_since=item.waiting_since,
                ends_at=item.ends_at,
                initiative_id=item.initiative_id,
            )
        )

    async def save(self, item: InboxItem) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """Stores ``taken_by_member_id``, ``done_at``, the order keys (cleared once done), and the ``summary`` and
        ``created_at`` a standing ask restates (D493)."""
        result = await self._require_session().execute(
            update(InboxItemModel)
            .where(InboxItemModel.org_id == item.org_id, InboxItemModel.id == item.id)
            .values(
                taken_by_member_id=item.taken_by_member_id,
                done_at=item.done_at,
                waiting_since=item.waiting_since,
                ends_at=item.ends_at,
                summary=item.summary,
                created_at=item.created_at,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise LookupError(f"inbox item {item.id} does not exist")

    async def list(self, org_id: uuid.UUID, query: InboxQuery, page: PageRequest) -> Page[InboxItem]:
        """``listInbox`` in its ``x-baton-sort`` (D196), open items through ``inbox_items_order_ix``, with a cursor of
        ``waiting_since``, ``ends_at`` (either may be null) and ``created_at``; the Done tab (``done=True``), whose
        items keep no order keys, newest first through ``inbox_items_member_ix`` with a cursor of ``created_at``.
        Items of projects outside ``visible_projects`` are left out."""
        if query.done:
            return await self._newest_first(org_id, query, page)
        after = position(page, InboxItemModel, org_id=org_id, sort_property=INBOX_KEYS, nullable=INBOX_NULLABLE)
        spec = Specification(self._inbox_filter(org_id, query)) & after_nulls_last(after, INBOX_ORDER, INBOX_NULLABLE)
        window = await self.scroll(INBOX_ORDER, None, size=page.limit, spec=spec)
        rows = page_of(window, lambda row: row, sort_property=INBOX_KEYS, nullable=INBOX_NULLABLE)
        return Page(await _items(self._require_session(), org_id, rows.items), rows.next_cursor)

    async def _newest_first(self, org_id: uuid.UUID, query: InboxQuery, page: PageRequest) -> Page[InboxItem]:
        order = sort("created_at")
        after = position(page, InboxItemModel, org_id=org_id, sort_property="created_at")
        apply = self._inbox_filter(org_id, query)
        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        rows = page_of(window, lambda row: row, sort_property="created_at")
        return Page(await _items(self._require_session(), org_id, rows.items), rows.next_cursor)

    @staticmethod
    def _inbox_filter(org_id: uuid.UUID, query: InboxQuery) -> Any:
        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            criteria: list[Any] = [root.org_id == org_id, root.member_id == query.member_id]
            if query.done is not None:
                criteria.append(root.done_at.is_not(None) if query.done else root.done_at.is_(None))
            if query.kind is not None:
                criteria.append(root.kind == query.kind.value)
            if query.project_id is not None:
                criteria.append(root.project_id == query.project_id)
            if query.visible_projects is not None:
                visible: list[Any] = [root.project_id.is_(None)]
                if query.visible_projects:
                    visible.append(root.project_id.in_(sorted(query.visible_projects)))
                criteria.append(or_(*visible))
            return statement.where(*criteria)

        return apply

    async def group(self, org_id: uuid.UUID, group_key: str) -> Sequence[InboxItem]:
        """The open items of one team fan-out, oldest first (``inbox_items_group_ix``)."""
        return await self._where(
            InboxItemModel.org_id == org_id,
            InboxItemModel.group_key == group_key,
            InboxItemModel.done_at.is_(None),
            order=[InboxItemModel.created_at],
        )

    async def open_for_ref(self, org_id: uuid.UUID, ref_type: str, ref_id: str) -> Sequence[InboxItem]:
        """Open items pointing at one record, oldest first."""
        return await self._where(
            InboxItemModel.org_id == org_id,
            InboxItemModel.ref_type == ref_type,
            InboxItemModel.ref_id == ref_id,
            InboxItemModel.done_at.is_(None),
            order=[InboxItemModel.created_at],
        )

    async def open_lock_warnings(
        self, org_id: uuid.UUID, member_id: uuid.UUID, claim_id: uuid.UUID
    ) -> Sequence[InboxItem]:
        """The member's open lock warnings about one lock, oldest first: its group keys start with the lock's
        prefix (``inbox_items_order_ix`` bounds the read to the member's open items)."""
        return await self._where(
            InboxItemModel.org_id == org_id,
            InboxItemModel.member_id == member_id,
            InboxItemModel.done_at.is_(None),
            InboxItemModel.kind == InboxKind.LOCK_EXPIRING.value,
            InboxItemModel.group_key.startswith(lock_warning_prefix(claim_id), autoescape=True),
            order=[InboxItemModel.created_at],
        )

    async def has_open(
        self, org_id: uuid.UUID, member_id: uuid.UUID, kind: InboxKind, ref_type: str, ref_id: str
    ) -> bool:
        """Whether the member has an open item of this kind for this record (``inbox_items_open_ix``)."""
        found = await self._require_session().scalar(
            select(InboxItemModel.id)
            .where(
                InboxItemModel.org_id == org_id,
                InboxItemModel.member_id == member_id,
                InboxItemModel.done_at.is_(None),
                InboxItemModel.kind == kind.value,
                InboxItemModel.ref_type == ref_type,
                InboxItemModel.ref_id == ref_id,
            )
            .limit(1)
        )
        return found is not None

    async def open_count(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """The member's open items (``inbox_items_open_ix``)."""
        count = await self._require_session().scalar(
            select(func.count()).where(
                InboxItemModel.org_id == org_id,
                InboxItemModel.member_id == member_id,
                InboxItemModel.done_at.is_(None),
            )
        )
        return int(count or 0)


# -- mentions -----------------------------------------------------------------------------------------------------
@repository
class SqlMentions(Repository[MentionModel, tuple[uuid.UUID, uuid.UUID]], MentionRepository):
    """``mentions`` of comments, note sections, plan revisions, handoffs and items, as of each source's latest
    text; this repository is their one writer."""

    async def replace(
        self, org_id: uuid.UUID, source_type: str, source_id: uuid.UUID, targets: Sequence[MentionTarget]
    ) -> None:
        """Make the source's mentions ``targets``, once each: a target still mentioned keeps its row and the time of
        its first mention (its oldest row, should there be two), a target no longer mentioned loses its rows, and a new
        one is inserted, in the given order. The source's transaction-scoped lock comes first, so two saves of one
        source at once (two sections of one note) run one after the other: the second reads the first's rows, and the
        source keeps the last save's mentions only."""
        session = self._require_session()
        await session.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended(f"baton:mentions:{org_id}:{source_type}:{source_id}", 0)
                )
            )
        )
        wanted = list(dict.fromkeys((target.member_id, target.team_id) for target in targets))
        kept: set[tuple[uuid.UUID | None, uuid.UUID | None]] = set()
        gone: list[uuid.UUID] = []
        rows = await session.execute(
            select(MentionModel.id, MentionModel.member_id, MentionModel.team_id)
            .where(
                MentionModel.org_id == org_id,
                MentionModel.source_type == source_type,
                MentionModel.source_id == source_id,
            )
            .order_by(MentionModel.created_at, MentionModel.id)
        )
        for mention_id, member_id, team_id in rows:
            target = (member_id, team_id)
            if target in wanted and target not in kept:
                kept.add(target)
            else:
                gone.append(mention_id)
        if gone:
            await session.execute(delete(MentionModel).where(MentionModel.org_id == org_id, MentionModel.id.in_(gone)))
        for member_id, team_id in (target for target in wanted if target not in kept):
            # one statement each: clock_timestamp() then orders them as written (a mention names a few people)
            await session.execute(
                insert(MentionModel).values(
                    org_id=org_id,
                    id=uuid.uuid4(),
                    source_type=source_type,
                    source_id=source_id,
                    member_id=member_id,
                    team_id=team_id,
                    created_at=func.clock_timestamp(),
                )
            )

    async def for_sources(
        self, org_id: uuid.UUID, source_type: str, source_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[MentionTarget]]:
        """Each source's mentions in the order they were written (``mentions_source_ix``); sources without one are
        left out."""
        if not source_ids:
            return {}
        rows = await self._require_session().execute(
            select(MentionModel.source_id, MentionModel.member_id, MentionModel.team_id)
            .where(
                and_(
                    MentionModel.org_id == org_id,
                    MentionModel.source_type == source_type,
                    MentionModel.source_id.in_(sorted(source_ids)),
                )
            )
            .order_by(MentionModel.source_id, MentionModel.created_at, MentionModel.id)
        )
        found: dict[uuid.UUID, list[MentionTarget]] = {}
        for source_id, member_id, team_id in rows:
            found.setdefault(source_id, []).append(MentionTarget(member_id=member_id, team_id=team_id))
        return found
