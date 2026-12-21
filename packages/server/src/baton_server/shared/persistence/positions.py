"""Journal positions and ``as_of`` reads (ADR 0036; data-model.md, "Journal positions and history tables").

A writing unit's last statement is ``baton_commit_position()``: the journal adapter registers it with
:func:`journaled` when it appends the unit's entries, and :mod:`synchronization` runs it after every other
before-commit callback and before the live events (the :data:`~synchronization.POSITION` key), so the live lock it
takes is the last lock of the command. The position is published on the unit and on the request
(:data:`POSITION_ATTRIBUTE`), where the web and MCP layers answer it.

An ``as_of`` read runs in one ``REPEATABLE READ READ ONLY`` unit. :func:`resolve` turns the moment into a position
``P`` and its commit time ``C`` (a time ``T`` resolves to the greatest position committed at or before it) and
refuses a moment past the head or before the oldest kept position. :class:`AsOfReader` reads a tracked table as of
``P``: its current rows whose version began at or before ``P``, and its history rows whose version began at or
before ``P`` and ended after it. The times prefilter on btree indexes; only rows whose times fall inside the
30-second window around ``C`` (the longest a writing transaction may run) need their positions looked up.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any, Protocol

from pyfly.context.request_context import RequestContext
from pyfly.data.relational.sqlalchemy import Base
from sqlalchemy import (
    ColumnElement,
    DateTime,
    Select,
    TableClause,
    and_,
    column,
    false,
    literal,
    or_,
    select,
    table,
    text,
)
from sqlalchemy import Uuid as UuidType
from sqlalchemy.ext.asyncio import AsyncSession

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import DomainError
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest
from baton_server.shared.persistence.pages import position as keyset_after
from baton_server.shared.persistence.synchronization import POSITION, before_commit, open_unit

POSITION_ATTRIBUTE = "baton.journal_position"
"""The request attribute that holds the position of the unit that answered: the position a write committed at, the
head a read saw (the MCP answers' ``journal_position``, the ``Baton-Journal-Position`` header)."""

AS_OF_POSITION_ATTRIBUTE = "baton.as_of_position"
"""The request attribute that holds the position an ``as_of`` read resolved to."""

WINDOW = dt.timedelta(seconds=30)
"""The longest a writing transaction may run (BT002): a version that began more than this before ``C`` has a
position at or below ``P``."""

TRACKED: frozenset[str] = frozenset(
    {
        # identity
        "organizations",
        "teams",
        "team_members",
        "members",
        "service_accounts",
        "agents",
        "agent_capabilities",
        "member_capabilities",
        "member_away_periods",
        "devices",
        "delegations",
        "tokens",
        # portfolio and the registry
        "sources",
        "projects",
        "source_bindings",
        "project_grants",
        "note_sections",
        "initiatives",
        "initiative_projects",
        "initiative_contracts",
        "initiative_risks",
        "initiative_sections",
        "policies",
        "delivery_policies",
        "document_aliases",
        "corpus_entries",
        "schema_documents",
        "item_types",
        "milestones",
        # work
        "work_items",
        "work_item_dependencies",
        "labels",
        "work_item_labels",
        "comments",
        "watchers",
        "work_item_roles",
        "board_wip_limits",
        "plans",
        # execution
        "sessions",
        "lanes",
        "activities",
        "progress_runs",
        "run_steps",
        "run_step_roles",
        "step_dependencies",
        "decisions",
        # coordination
        "claims",
        "claim_patterns",
        # ledger
        "results",
        "approvals",
        "findings",
        "citations",
        # handoffs and inbox
        "handoffs",
        "handoff_items",
        "requests",
        # knowledge
        "lessons",
    }
)
"""The tables with a ``<table>_history`` kept by triggers (data-model.md, the tracked tables)."""

INSERT_ONLY: frozenset[str] = frozenset(
    {
        "plan_revisions",
        "plan_anchors",
        "checks",
        "check_citation_outcomes",
        "trace_edges",
        "run_messages",
        "status_blocks",
        "session_log_lines",
        "mentions",
        "run_step_checkpoints",
    }
)
"""Tables whose rows never change: they carry ``sys_from_txn`` and ``sys_from_at`` and no history table."""

_HEAD = text(
    "SELECT coalesce(max(j.position), 0) AS head, min(j.position) AS oldest, "
    "current_setting('transaction_isolation') AS isolation, current_setting('transaction_read_only') AS read_only "
    "FROM baton.journal_transactions j WHERE j.org_id = :org_id"
)
_AT_POSITION = text(
    "SELECT j.position, j.committed_at FROM baton.journal_transactions j "
    "WHERE j.org_id = :org_id AND j.position <= :position ORDER BY j.position DESC LIMIT 1"
)
_AT_TIME = text(
    "SELECT j.position, j.committed_at FROM baton.journal_transactions j "
    "WHERE j.org_id = :org_id AND j.committed_at <= :at ORDER BY j.committed_at DESC, j.position DESC LIMIT 1"
)
_OLDEST = text(
    "SELECT j.committed_at FROM baton.journal_transactions j WHERE j.org_id = :org_id AND j.position = :position"
)
_NOW = text("SELECT now()")
_COMMIT = text("SELECT baton.baton_commit_position()")
_BEFORE_ANY = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)


class AsOfRefused(DomainError):  # noqa: N818 - named for the refusal, like the kernel's problem types
    """A moment the read cannot answer: past the head (``as-of-in-future``) or before the oldest kept position
    (``as-of-before-retention``, with ``oldest_as_of``)."""

    status = 422
    title = "Validation failed"


class Moment(Protocol):
    """A resolved past moment: the journal's ``AsOf`` and :class:`Resolved` both are."""

    @property
    def position(self) -> int: ...
    @property
    def committed_at(self) -> dt.datetime: ...


@dataclass(frozen=True, slots=True)
class Resolved:
    """What :func:`resolve` answers: the position ``P`` the read is answered at, its commit time ``C`` and the head
    the unit saw."""

    position: int
    committed_at: dt.datetime
    head: int


def _publish(attribute: str, position: int) -> None:
    request = RequestContext.current()
    if request is not None:
        request.set(attribute, position)


async def commit_position(session: AsyncSession) -> int:
    """``baton_commit_position()`` in the open unit: the unit's position, the same one on a repeat."""
    position = int((await session.execute(_COMMIT)).scalar_one())
    open_unit().attributes[POSITION_ATTRIBUTE] = position
    _publish(POSITION_ATTRIBUTE, position)
    return position


_JOURNALED = "baton.journaled"


def journaled(session: AsyncSession) -> None:
    """Register the open unit's position as its last statement but the live events (once per unit)."""

    async def allocate() -> None:
        await commit_position(session)

    open_unit().attributes[_JOURNALED] = True
    before_commit(POSITION, allocate)


def will_commit_position() -> bool:
    """Whether the open unit appended journal entries, and so ends with its position."""
    return bool(open_unit().attributes.get(_JOURNALED))


async def head(session: AsyncSession, org_id: uuid.UUID) -> int:
    """The organization's head position (0 before its first position), published as the unit's position."""
    position = int((await session.execute(_HEAD, {"org_id": org_id})).one().head)
    _publish(POSITION_ATTRIBUTE, position)
    return position


@dataclass(frozen=True, slots=True)
class Extent:
    """What ``as_of`` can read for an organization: its head position, its oldest kept position and that position's
    commit time (0, 0 and None before its first position)."""

    head: int
    oldest: int
    oldest_committed_at: dt.datetime | None


_EXTENT = text(
    "SELECT coalesce(max(j.position), 0) AS head, coalesce(min(j.position), 0) AS oldest, "
    "(SELECT o.committed_at FROM baton.journal_transactions o WHERE o.org_id = :org_id "
    " ORDER BY o.position LIMIT 1) AS oldest_committed_at "
    "FROM baton.journal_transactions j WHERE j.org_id = :org_id"
)


async def extent(session: AsyncSession, org_id: uuid.UUID) -> Extent:
    """The head, the oldest kept position and its commit time, in one statement (``getMeta``'s journal block); the
    head is published as the unit's position, as :func:`head` does."""
    row = (await session.execute(_EXTENT, {"org_id": org_id})).one()
    found = Extent(int(row.head), int(row.oldest), row.oldest_committed_at)
    _publish(POSITION_ATTRIBUTE, found.head)
    return found


async def resolve(session: AsyncSession, org_id: uuid.UUID, as_of: int | dt.datetime) -> Resolved:
    """The position and commit time of ``as_of`` for the organization, in the open read-only snapshot.

    A position resolves to itself (the organization's state at it is its greatest position at or below it); a time
    to the greatest position committed at or before it. Past the head, or a time after the transaction's start,
    answers ``as-of-in-future``; below the oldest kept position ``as-of-before-retention`` with ``oldest_as_of``.
    """
    state = (await session.execute(_HEAD, {"org_id": org_id})).one()
    if state.isolation != "repeatable read" or state.read_only != "on":
        raise RuntimeError("an as_of read runs in one REPEATABLE READ READ ONLY unit")
    current, oldest = int(state.head), state.oldest
    _publish(POSITION_ATTRIBUTE, current)
    if isinstance(as_of, bool) or not isinstance(as_of, int | dt.datetime):
        raise TypeError("as_of is a journal position or a time")
    if isinstance(as_of, int):
        if as_of > current:
            raise AsOfRefused(
                f"Position {as_of} is past the journal's head ({current}).", slug=ProblemType.AS_OF_IN_FUTURE
            )
        found = (await session.execute(_AT_POSITION, {"org_id": org_id, "position": as_of})).first()
        requested_position = as_of
    else:
        if as_of.tzinfo is None:
            raise ValueError("as_of times carry their offset")
        now = (await session.execute(_NOW)).scalar_one()
        if as_of > now:
            raise AsOfRefused("The time is in the future.", slug=ProblemType.AS_OF_IN_FUTURE)
        found = (await session.execute(_AT_TIME, {"org_id": org_id, "at": as_of})).first()
        requested_position = int(found.position) if found is not None else 0
    if oldest is not None and (found is None or int(found.position) < int(oldest)):
        oldest_at = (await session.execute(_OLDEST, {"org_id": org_id, "position": oldest})).scalar_one()
        raise AsOfRefused(
            "The moment is older than the oldest kept journal position.",
            slug=ProblemType.AS_OF_BEFORE_RETENTION,
            extensions={"oldest_as_of": oldest_at.isoformat(), "oldest_position": int(oldest)},
        )
    if found is None:  # an organization without any position yet: nothing it holds has a version
        resolved = Resolved(0, _BEFORE_ANY, current)
    else:
        resolved = Resolved(int(found.position), found.committed_at, current)
    _publish(AS_OF_POSITION_ATTRIBUTE, requested_position if isinstance(as_of, int) else resolved.position)
    return resolved


_VERSION_COLUMNS = frozenset({"sys_from_txn", "sys_from_at"})


@cache
def _tables(name: str, columns: tuple[tuple[str, Any], ...]) -> tuple[TableClause, TableClause]:
    """Lightweight tables of a tracked table and its history: the model's columns (the version columns last) and,
    in history, the columns that ended the version."""
    columns = tuple((n, t) for n, t in columns if n not in _VERSION_COLUMNS)

    def version() -> tuple[Any, Any]:  # a column clause belongs to one table
        return column("sys_from_txn", UuidType()), column("sys_from_at", DateTime(timezone=True))

    current = table(name, *(column(n, t) for n, t in columns), *version(), schema="baton")
    history = table(
        f"{name}_history",
        *(column(n, t) for n, t in columns),
        *version(),
        column("sys_to_txn", UuidType()),
        column("sys_to_at", DateTime(timezone=True)),
        schema="baton",
    )
    return current, history


def _position_of(org: ColumnElement[Any], txn: ColumnElement[Any]) -> Any:
    transactions = table("journal_transactions", column("org_id"), column("txn_id"), column("position"), schema="baton")
    return (
        select(transactions.c.position)
        .where(transactions.c.org_id == org, transactions.c.txn_id == txn)
        .scalar_subquery()
    )


class AsOfReader:
    """Reads tracked tables as of a resolved moment, in the open ``REPEATABLE READ READ ONLY`` unit.

    ``where`` receives the table of each half (current, then history) and answers the caller's filter over its
    columns (``lambda t: and_(t.c.org_id == org, t.c.project_id == project)``), so both halves filter alike. Rows come
    back as transient model instances (never attached to the session), so a repository maps a past row with the
    projection it uses for a current one; the caller orders them by its contract's sort keys, the id last.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def at(self, org_id: uuid.UUID, as_of: int | dt.datetime) -> Resolved:
        return await resolve(self._session, org_id, as_of)

    @staticmethod
    def _columns(model: type[Base]) -> tuple[tuple[str, Any], ...]:
        mapped: Sequence[Any] = list(model.__table__.columns)
        return tuple((c.name, c.type) for c in mapped)

    @staticmethod
    def _keys(model: type[Base]) -> dict[str, str]:
        """Column name to the model's attribute name."""
        mapper = model.__mapper__
        return {c.name: mapper.get_property_by_column(c).key for c in model.__table__.columns}

    def union(
        self, model: type[Base], moment: Moment, where: Callable[[TableClause], ColumnElement[bool]]
    ) -> Select[Any]:
        """The model's columns from the current rows and the history rows valid at ``moment``."""
        return self.union_of(model.__tablename__, self._columns(model), moment, where)

    def union_of(
        self,
        name: str,
        columns: tuple[tuple[str, Any], ...],
        moment: Moment,
        where: Callable[[TableClause], ColumnElement[bool]],
    ) -> Select[Any]:
        """:meth:`union` for a tracked table named by its name and the ``(column, type)`` pairs to read: how a context
        reads, as of a moment, a table another context owns (by name only, never through its model)."""
        if name not in TRACKED and name not in INSERT_ONLY:
            raise ValueError(f"{name} keeps no versions: an as_of read cannot answer it")
        current, history = _tables(name, columns)
        position = literal(moment.position)
        at = moment.committed_at
        org = "id" if name == "organizations" else "org_id"

        def began(t: TableClause) -> ColumnElement[bool]:
            if moment.position <= 0:
                return false()
            return and_(
                t.c.sys_from_at <= at,
                or_(t.c.sys_from_at <= at - WINDOW, _position_of(t.c[org], t.c.sys_from_txn) <= position),
            )

        names = [n for n, _ in columns]
        live = select(*(current.c[n] for n in names)).where(where(current), began(current))
        if name in INSERT_ONLY:
            return live
        past = select(*(history.c[n] for n in names)).where(
            where(history),
            history.c.sys_to_at > at - WINDOW,
            began(history),
            or_(history.c.sys_to_at > at + WINDOW, _position_of(history.c[org], history.c.sys_to_txn) > position),
        )
        return live.union_all(past)

    async def models[M: Base](
        self,
        model: type[M],
        moment: Moment,
        where: Callable[[TableClause], ColumnElement[bool]],
        *,
        order_by: Callable[[Any], Sequence[Any]] | None = None,
        limit: int | None = None,
    ) -> list[M]:
        """The rows of :meth:`union` as transient ``model`` instances, ordered by ``order_by(columns)``."""
        rows = self.union(model, moment, where).subquery("as_of")
        statement: Select[Any] = select(rows)
        if order_by is not None:
            statement = statement.order_by(*order_by(rows.c))
        if limit is not None:
            statement = statement.limit(limit)
        result = await self._session.execute(statement)
        keys = self._keys(model)
        return [model(**{keys[name]: value for name, value in row._mapping.items()}) for row in result]

    async def one[M: Base](
        self, model: type[M], moment: Moment, where: Callable[[TableClause], ColumnElement[bool]]
    ) -> M | None:
        """The one row ``where`` names as of ``moment``, or None when it did not exist then (404
        ``did_not_exist_as_of``)."""
        found = await self.models(model, moment, where, limit=2)
        if len(found) > 1:
            raise RuntimeError(f"{model.__tablename__}: more than one version valid at one position")
        return found[0] if found else None


async def page_as_of[M: Base, T](
    session: AsyncSession,
    model: type[M],
    moment: Moment,
    where: Callable[[TableClause], ColumnElement[bool]],
    page: PageRequest,
    *,
    org_id: uuid.UUID,
    sort_property: str,
    item: Callable[[M], T],
    descending: bool = False,
) -> Page[T]:
    """One keyset page of a tracked table as of ``moment``: the rows :meth:`AsOfReader.models` reads, ordered by
    ``sort_property`` in the list's direction and then by id, after the cursor's row; the cursor has the form a
    current page's has (``pages.page_of``), so a client pages the past as it pages the present."""
    after = keyset_after(page, model, org_id=org_id, sort_property=sort_property)

    def bounded(t: TableClause) -> ColumnElement[bool]:
        if after is None:
            return where(t)
        last, last_id = after.keys[sort_property], after.keys["id"]
        column = t.c[sort_property]
        beyond = column < last if descending else column > last
        return and_(where(t), or_(beyond, and_(column == last, t.c.id > last_id)))

    def order(columns: Any) -> Sequence[Any]:
        key = columns[sort_property]
        return [key.desc() if descending else key.asc(), columns.id.asc()]

    rows = await AsOfReader(session).models(model, moment, bounded, order_by=order, limit=page.limit + 1)
    kept = rows[: page.limit]
    items = [item(row) for row in kept]
    if len(rows) <= page.limit:
        return Page(items, None)
    last_row = kept[-1]
    value = getattr(last_row, sort_property)
    key = value.isoformat() if isinstance(value, dt.date) else str(value) if isinstance(value, uuid.UUID) else value
    return Page(items, Cursor((key,), getattr(last_row, "id")).encode())  # noqa: B009 - every paged model has an id
