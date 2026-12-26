"""State verification on PostgreSQL (R50.8, ADR 0035 decision 8): the ``after`` fold of the journal and the state as
of a position, both page by page in subject id order.

**The fold.** For one subject type, a page is read in two statements. The first takes the next ``limit`` subject
ids that have an entry with ``after`` recorded by the commit time ``C`` of the position ``P``, one probe of
``journal_entries_subject_ix`` per subject (a skip scan), so a subject with thousands of entries costs one probe.
The second finds, for each of them, its latest entry with ``after`` at or before ``P`` by position, then chain,
then sequence: the newest such entry by recording time, read backwards on the same index, and then the entries
recorded in the 30 seconds before it, ordered by their transactions' positions (``journal_transactions`` by
``(org_id, txn_id)``). Every ``after`` is the subject's verified state (D498, ``item.reranked``'s too); one that is
not an object, as a rerank written before D498 named a neighbor there, is folded as it is and compares as a
difference (``journal.domain.state.difference``).
A walk narrowed to a project (or to no project) probes that project's entries on
``journal_entries_project_subject_ix`` instead, so it reads the project's subjects, not the organization's; the
latest entry still decides, so a subject that moved to another project is that project's. The page continues after
its last candidate, so a subject the position or the project filter drops never ends the walk early. Subject ids
are UUIDs in their canonical text, which sorts as the UUIDs do in the database's ``C.UTF-8`` collation, so both
sides of the comparison walk one order.

**The state.** Each family's tables are read as of ``P`` with ``AsOfReader.union_of`` (the tables of other contexts
by name only, as the as_of reader permits), in id order after the page's last id, and projected onto the verified
fields exactly as their writers project them: a claim's ``resource_key`` from its kind and resource columns and its
first pattern, a work item's ``lock_claim`` from its granted ``item:`` claim (on the scope key's indexes), a
handoff's ``claims`` and ``items`` from ``handoff_items``, a step's run filter from the runs of a project.

**The projects.** A walk narrowed one project at a time (the nightly job, past its budget) reads the projects a
subject type's data names on both sides, so a row or an entry of a project nothing else names is still compared: the
projects of its entries with ``after`` (whatever chain holds them: an entry's project is recorded apart from its
chain), one probe of ``journal_entries_project_subject_ix`` per project and one more per project for the type; and
the projects of its rows, one probe of ``<table>_project_id_ix`` per project (a step's are its run's).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import (
    BigInteger,
    ColumnElement,
    CompoundSelect,
    DateTime,
    Integer,
    SmallInteger,
    TableClause,
    Text,
    Uuid,
    and_,
    cast,
    func,
    literal,
    select,
    text,
    union_all,
)
from sqlalchemy.dialects.postgresql import JSONB

from baton_protocol.ids import encode
from baton_server.journal.adapters.persistence.models import JournalEntryModel, JournalTransactionModel
from baton_server.journal.application.ports import AsOf, StateFold, VerifiedState
from baton_server.journal.domain.state import NO_PROJECT, Folded, Stated
from baton_server.shared.persistence.positions import WINDOW, AsOfReader

type Columns = tuple[tuple[str, Any], ...]

_CLAIMS: Final[Columns] = (
    ("org_id", Uuid()),
    ("id", Uuid()),
    ("project_id", Uuid()),
    ("kind", Text()),
    ("state", Text()),
    ("mode", Text()),
    ("lease_class", Text()),
    ("holder_session_id", Uuid()),
    ("holder_member_id", Uuid()),
    ("fencing_token", BigInteger()),
    ("source_id", Uuid()),
    ("branch_scope", Text()),
    ("branch_key", Text()),
    ("doc_uri", Text()),
    ("part_scheme", Text()),
    ("part_value", Text()),
    ("dataset_namespace", Text()),
    ("dataset_name", Text()),
    ("partition", JSONB()),
    ("named_key", Text()),
    ("activity_id", Uuid()),
    ("item_id", Uuid()),
    ("carried_by_handoff_id", Uuid()),
    ("parked_from_handoff_id", Uuid()),
    ("ended_reason", Text()),
    ("successor_claim_id", Uuid()),
    ("version", Integer()),
)
_FIRST_PATTERNS: Final[Columns] = (
    ("org_id", Uuid()),
    ("claim_id", Uuid()),
    ("ord", SmallInteger()),
    ("pattern", Text()),
)
_LOCKS: Final[Columns] = (
    ("org_id", Uuid()),
    ("id", Uuid()),
    ("kind", Text()),
    ("state", Text()),
    ("item_id", Uuid()),
    ("scope_key", BigInteger()),
)
_ITEMS: Final[Columns] = (
    ("org_id", Uuid()),
    ("id", Uuid()),
    ("project_id", Uuid()),
    ("state", Text()),
    ("type", Text()),
    ("template_ref", Text()),
    ("bucket", Text()),
    ("priority", Text()),
    ("assignee_member_id", Uuid()),
    ("assignee_team_id", Uuid()),
    ("assignee_agent_id", Uuid()),
    ("parent_id", Uuid()),
    ("version", Integer()),
)
_HANDOFFS: Final[Columns] = (
    ("org_id", Uuid()),
    ("id", Uuid()),
    ("project_id", Uuid()),
    ("state", Text()),
    ("sender_session_id", Uuid()),
    ("receiver_member_id", Uuid()),
    ("receiver_team_id", Uuid()),
    ("accepting_session_id", Uuid()),
    ("claims_parked_until", DateTime(timezone=True)),
    ("version", Integer()),
)
_CARRIED: Final[Columns] = (("org_id", Uuid()), ("handoff_id", Uuid()), ("kind", Text()), ("ref_id", Uuid()))
_RUNS: Final[Columns] = (
    ("org_id", Uuid()),
    ("id", Uuid()),
    ("project_id", Uuid()),
    ("state", Text()),
    ("owner_member_id", Uuid()),
    ("session_id", Uuid()),
    ("playbook_ref", Text()),
    ("item_id", Uuid()),
    ("version", Integer()),
)
_RUN_PROJECTS: Final[Columns] = (("org_id", Uuid()), ("id", Uuid()), ("project_id", Uuid()))
_STEPS: Final[Columns] = (
    ("org_id", Uuid()),
    ("id", Uuid()),
    ("run_id", Uuid()),
    ("number", Integer()),
    ("state", Text()),
    ("outcome", Text()),
    ("assignee_member_id", Uuid()),
    ("assignee_agent_id", Uuid()),
    ("definition_key", Text()),
    ("instance", Integer()),
    ("version", Integer()),
)
_TABLES: Final[Mapping[str, tuple[str, Columns]]] = {
    "claim": ("claims", _CLAIMS),
    "item": ("work_items", _ITEMS),
    "handoff": ("handoffs", _HANDOFFS),
    "run": ("progress_runs", _RUNS),
    "step": ("run_steps", _STEPS),
}


_SUBJECTS_OF = (
    "WITH RECURSIVE subjects (subject_id) AS ("
    " SELECT (SELECT e.subject_id FROM baton.journal_entries e"
    "  WHERE e.org_id = :org_id{project} AND e.subject_type = :subject_type AND e.recorded_at <= :at"
    "  AND e.payload ? 'after' AND e.subject_id > :after ORDER BY {order}e.subject_id LIMIT 1)"
    " UNION ALL"
    " SELECT (SELECT e.subject_id FROM baton.journal_entries e"
    "  WHERE e.org_id = :org_id{project} AND e.subject_type = :subject_type AND e.recorded_at <= :at"
    "  AND e.payload ? 'after' AND e.subject_id > s.subject_id ORDER BY {order}e.subject_id LIMIT 1)"
    " FROM subjects s WHERE s.subject_id IS NOT NULL"
    ") SELECT subject_id FROM subjects WHERE subject_id IS NOT NULL LIMIT :limit"
)
# The format fills fixed fragments the module chooses; every value is a bound parameter.
_SUBJECTS = text(  # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
    _SUBJECTS_OF.format(project="", order="")
)
"""The next page's subjects, one probe of ``journal_entries_subject_ix`` each (a skip scan): however many entries a
subject has (a claim renewed for days has thousands), a page reads one entry per subject."""
_PROJECT_SUBJECTS = text(  # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
    _SUBJECTS_OF.format(project=" AND e.project_id = :project_id", order="e.project_id, ")
)
_NO_PROJECT_SUBJECTS = text(  # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
    _SUBJECTS_OF.format(project=" AND e.project_id IS NULL", order="e.project_id, ")
)
"""The same skip scan over one project's entries, or over the entries of no project, on
``journal_entries_project_subject_ix`` (0052): a page of a project reads that project's subjects only, so a walk
narrowed to it costs what the project holds rather than what the organization holds. Each probe orders by the project
first, a single value there: ``IS NULL`` does not make it a constant for the planner the way ``=`` does, and ordered
by the subject alone the probe of no project sorted every entry of the type instead of reading the index in order."""

_ENTRY_PROJECTS = text(
    "WITH RECURSIVE projects (project_id) AS ("
    " SELECT (SELECT e.project_id FROM baton.journal_entries e"
    "  WHERE e.org_id = :org_id AND e.project_id IS NOT NULL AND e.payload ? 'after'"
    "  ORDER BY e.project_id LIMIT 1)"
    " UNION ALL"
    " SELECT (SELECT e.project_id FROM baton.journal_entries e"
    "  WHERE e.org_id = :org_id AND e.project_id > p.project_id AND e.payload ? 'after'"
    "  ORDER BY e.project_id LIMIT 1)"
    " FROM projects p WHERE p.project_id IS NOT NULL"
    ") SELECT p.project_id FROM projects p CROSS JOIN LATERAL ("
    " SELECT FROM baton.journal_entries e WHERE e.org_id = :org_id AND e.project_id = p.project_id"
    "  AND e.subject_type = :subject_type AND e.payload ? 'after' LIMIT 1) t"
    " WHERE p.project_id IS NOT NULL ORDER BY p.project_id"
)
"""The projects that entries with ``after`` of a subject type name: a skip scan of the projects on
``journal_entries_project_subject_ix``, one probe each, then one probe of the project's entries of the type, so a
project whose entries are all of other types costs two probes, not a read of its entries. The second probe is a
``LATERAL`` with ``LIMIT 1``: as ``EXISTS`` the planner made it a semi join that read every entry of the type."""

_ROW_PROJECTS_OF = (
    "WITH RECURSIVE projects (project_id) AS ("
    " SELECT (SELECT t.project_id FROM baton.{table} t"
    "  WHERE t.org_id = :org_id AND t.project_id IS NOT NULL ORDER BY t.project_id LIMIT 1)"
    " UNION ALL"
    " SELECT (SELECT t.project_id FROM baton.{table} t"
    "  WHERE t.org_id = :org_id AND t.project_id > p.project_id ORDER BY t.project_id LIMIT 1)"
    " FROM projects p WHERE p.project_id IS NOT NULL"
    ") SELECT project_id FROM projects WHERE project_id IS NOT NULL ORDER BY project_id"
)
# The format fills each verified table's name, fixed by the module; every value is a bound parameter.
_ROW_PROJECTS = {
    subject_type: text(  # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
        _ROW_PROJECTS_OF.format(table=table)
    )
    for subject_type, (table, _) in _TABLES.items()
    if subject_type != "step"
}
"""The projects a type's rows name: a skip scan of ``<table>_project_id_ix`` (0052), one probe per project."""

IDLE_DURING_WALK = "30s"
"""The idle timeout of a unit that waits for a walk: the runtime role's transaction timeout (install.sql), which still
ends it; the walk's 20-second budget, its last statement and the record fit in it."""

_LATEST = text(
    "SELECT c.subject_id, l.after, l.position, l.recorded_at, l.project_id"
    " FROM unnest(CAST(:subjects AS text[])) AS c (subject_id)"
    " CROSS JOIN LATERAL (SELECT e.recorded_at AS top FROM baton.journal_entries e"
    "  JOIN baton.journal_transactions t ON t.org_id = e.org_id AND t.txn_id = e.txn_id"
    "  WHERE e.org_id = :org_id AND e.subject_type = :subject_type AND e.recorded_at <= :at"
    "  AND e.payload ? 'after'"
    "  AND e.subject_id = c.subject_id AND t.position <= :position"
    "  ORDER BY e.recorded_at DESC LIMIT 1) r"
    " CROSS JOIN LATERAL (SELECT e.payload -> 'after' AS after, t.position, e.recorded_at, e.project_id"
    "  FROM baton.journal_entries e JOIN baton.journal_transactions t ON t.org_id = e.org_id AND t.txn_id = e.txn_id"
    "  WHERE e.org_id = :org_id AND e.subject_type = :subject_type AND e.recorded_at <= :at"
    "  AND e.payload ? 'after'"
    "  AND e.subject_id = c.subject_id AND t.position <= :position"
    "  AND e.recorded_at >= r.top - CAST(:window AS interval)"
    "  ORDER BY t.position DESC, e.chain_id DESC, e.seq DESC LIMIT 1) l"
    " ORDER BY c.subject_id"
)
"""Each subject's latest entry with ``after`` at or before the position, whatever its ``after`` holds (one that is no
object is a difference, D498). The newest such entry by
recording time comes first, on the subject index read backwards; the latest by position was recorded at most 30
seconds before it (a transaction commits within 30 seconds of recording, BT002, and positions follow commit times),
so the second probe orders that short range by position, then chain, then sequence."""


def _transaction() -> ColumnElement[bool]:
    entry, transaction = JournalEntryModel, JournalTransactionModel
    return and_(transaction.org_id == entry.org_id, transaction.txn_id == entry.txn_id)


@repository
class SqlStateFold(Repository[JournalEntryModel, uuid.UUID], StateFold):
    async def try_lock(self, org_id: uuid.UUID) -> bool:
        key = func.hashtextextended(literal(f"baton:state-verification:{org_id}"), 0)
        return bool((await self._require_session().execute(select(func.pg_try_advisory_xact_lock(key)))).scalar())

    async def hold_for_walk(self) -> None:
        await self._require_session().execute(
            text("SELECT set_config('idle_in_transaction_session_timeout', :timeout, true)"),
            {"timeout": IDLE_DURING_WALK},
        )

    async def folded(
        self,
        org_id: uuid.UUID,
        subject_type: str,
        moment: AsOf,
        *,
        project_id: uuid.UUID | None,
        after: str | None,
        limit: int,
    ) -> tuple[Sequence[Folded], str | None]:
        if moment.position <= 0:
            return [], None
        session = self._require_session()
        bounds = {"org_id": org_id, "subject_type": subject_type, "at": moment.committed_at}
        page = {**bounds, "after": after or "", "limit": limit}
        if project_id is None:
            statement = _SUBJECTS
        elif project_id == NO_PROJECT:
            statement = _NO_PROJECT_SUBJECTS
        else:
            statement, page = _PROJECT_SUBJECTS, {**page, "project_id": project_id}
        subjects = list((await session.execute(statement, page)).scalars())
        if not subjects:
            return [], None
        rows = await session.execute(
            _LATEST, {**bounds, "position": moment.position, "window": WINDOW, "subjects": subjects}
        )
        wanted = None if project_id == NO_PROJECT else project_id
        folded = [
            Folded(subject=row.subject_id, after=row.after, position=int(row.position), recorded_at=row.recorded_at)
            for row in rows
            if project_id is None or row.project_id == wanted  # a subject that moved belongs to its latest project
        ]
        return folded, subjects[-1] if len(subjects) == limit else None

    async def claims_removed_before(self, org_id: uuid.UUID, moment: AsOf) -> dt.datetime | None:
        if moment.position <= 0:
            return None
        entry, transaction = JournalEntryModel, JournalTransactionModel
        cutoff = cast(entry.payload["cutoff"].astext, DateTime(timezone=True))
        statement = (
            select(func.max(cutoff))
            .select_from(entry)
            .join(transaction, _transaction())
            .where(
                entry.org_id == org_id,
                entry.type == "retention.state_removed",
                entry.recorded_at <= moment.committed_at,
                transaction.position <= moment.position,
                entry.payload["table"].astext == "claims",
            )
        )
        return (await self._require_session().execute(statement)).scalar()

    async def projects(self, org_id: uuid.UUID, subject_type: str) -> Sequence[uuid.UUID]:
        found = await self._require_session().execute(_ENTRY_PROJECTS, {"org_id": org_id, "subject_type": subject_type})
        return list(found.scalars())


def _first(found: Any, limit: int, order: tuple[str, ...]) -> Any:
    """The first ``limit`` rows by id of each half of an as_of read (the current rows, then the history rows): the
    page is among them, and each half stops at its limit on an index in id order. With the limit only outside the
    union, PostgreSQL read every row after the page's start and sorted them, so each page cost what the rest of the
    walk holds (a project's 30,000 claims for each of its 60 pages). A half narrowed to a project orders by
    ``(project_id, id)``, the same order there, so the planner reads ``(org_id, project_id, id)`` in order for no
    project too, where ``IS NULL`` leaves it unable to tell that the index is in id order."""
    if isinstance(found, CompoundSelect):
        return union_all(*(_first(half, limit, order) for half in found.selects))
    return found.order_by(*(found.selected_columns[name] for name in order)).limit(limit)


def _of_project(t: TableClause, project_id: uuid.UUID) -> ColumnElement[bool]:
    """The rows of the project, or of no project for ``NO_PROJECT``."""
    return t.c.project_id.is_(None) if project_id == NO_PROJECT else t.c.project_id == project_id


def resource_key(row: Any, first_pattern: str | None) -> str:
    """The claim's ``resource_key`` (claims.md, the domain's ``Claim.resource_key``) from its stored columns."""
    kind = row.kind
    if kind == "path" and row.source_id is not None:
        branch = "**" if row.branch_key == "**" else row.branch_scope
        return f"path:{encode('src', row.source_id)}@{branch}:{first_pattern or ''}"
    if kind in ("doc", "doc_part"):
        part = (
            f"#{row.part_scheme}:{row.part_value}" if row.part_scheme is not None and row.part_value is not None else ""
        )
        return f"doc:{row.doc_uri}{part}"
    if kind == "dataset":
        if row.dataset_namespace is None or row.dataset_name is None:
            return "dataset:"
        pairs = "".join(f";{key}={value}" for key, value in row.partition or ())
        return f"dataset:{row.dataset_namespace}/{row.dataset_name}{pairs}"
    if kind == "named":
        return f"named:{row.named_key}"
    if kind == "activity" and row.activity_id is not None:
        return f"activity:{encode('act', row.activity_id)}"
    return f"item:{row.item_id}"


@repository
class SqlVerifiedState(Repository[JournalTransactionModel, tuple[uuid.UUID, int]], VerifiedState):
    async def stated(
        self,
        org_id: uuid.UUID,
        subject_type: str,
        moment: AsOf,
        *,
        project_id: uuid.UUID | None,
        after: str | None,
        limit: int,
    ) -> Sequence[Stated]:
        name, columns = _TABLES[subject_type]
        last = uuid.UUID(after) if after is not None else None

        def where(t: TableClause) -> ColumnElement[bool]:
            criteria: list[ColumnElement[bool]] = [t.c.org_id == org_id]
            if last is not None:
                criteria.append(t.c.id > last)
            if project_id is not None:
                if subject_type == "step":
                    criteria.append(t.c.run_id.in_(self._runs_of(org_id, project_id, moment)))
                else:
                    criteria.append(_of_project(t, project_id))
            return and_(*criteria)

        # a narrowed half reads its project's index in order: by the project first, one value (see _first)
        order = ("project_id", "id") if project_id is not None and subject_type != "step" else ("id",)
        rows = await self._as_of(name, columns, moment, where, limit=limit, order=order)
        ids = [row.id for row in rows]
        project = _PROJECTIONS[subject_type]
        extra = await self._extra(org_id, subject_type, moment, ids)
        return [Stated(str(row.id), project(row, extra)) for row in rows]

    async def projects(self, org_id: uuid.UUID, subject_type: str) -> Sequence[uuid.UUID]:
        statement = _ROW_PROJECTS.get(subject_type)
        if statement is None:  # a step: its project is its run's
            return []
        return list((await self._require_session().execute(statement, {"org_id": org_id})).scalars())

    async def _as_of(
        self,
        name: str,
        columns: Columns,
        moment: AsOf,
        where: Callable[[TableClause], ColumnElement[bool]],
        *,
        limit: int | None = None,
        order: tuple[str, ...] = ("id",),
    ) -> list[Any]:
        found: Any = AsOfReader(self._require_session()).union_of(name, columns, moment, where)
        if limit is not None:
            found = _first(found, limit, order)
        union = found.subquery("as_of")
        statement = select(union)
        if limit is not None:
            statement = statement.order_by(union.c.id).limit(limit)
        return list(await self._require_session().execute(statement))

    def _runs_of(self, org_id: uuid.UUID, project_id: uuid.UUID, moment: AsOf) -> Any:
        runs = AsOfReader(self._require_session()).union_of(
            "progress_runs",
            _RUN_PROJECTS,
            moment,
            lambda t: and_(t.c.org_id == org_id, _of_project(t, project_id)),
        )
        return select(runs.subquery("runs").c.id)

    async def _extra(
        self, org_id: uuid.UUID, subject_type: str, moment: AsOf, ids: Sequence[uuid.UUID]
    ) -> Mapping[uuid.UUID, Any]:
        """What a projection reads beside its row: a claim's first pattern, a work item's lock claim, a handoff's
        carried claims and items."""
        if not ids:
            return {}
        if subject_type == "claim":
            rows = await self._as_of(
                "claim_patterns",
                _FIRST_PATTERNS,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.claim_id.in_(ids), t.c.ord == 0),
            )
            return {row.claim_id: row.pattern for row in rows}
        if subject_type == "item":
            keys = [func.hashtextextended(literal(f"baton:claim-scope:{org_id}:item:{item}"), 0) for item in ids]
            rows = await self._as_of(
                "claims",
                _LOCKS,
                moment,
                lambda t: and_(
                    t.c.org_id == org_id,
                    t.c.scope_key.in_(keys),
                    t.c.kind == "item",
                    t.c.state == "granted",
                    t.c.item_id.in_(ids),
                ),
            )
            return {row.item_id: row.id for row in sorted(rows, key=lambda row: row.id)}
        if subject_type == "handoff":
            rows = await self._as_of(
                "handoff_items",
                _CARRIED,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.handoff_id.in_(ids), t.c.kind.in_(("claim", "item"))),
            )
            carried: dict[uuid.UUID, dict[str, list[uuid.UUID]]] = {}
            for row in rows:
                carried.setdefault(row.handoff_id, {"claim": [], "item": []})[row.kind].append(row.ref_id)
            return carried
        return {}


def _claim(row: Any, extra: Mapping[uuid.UUID, Any]) -> dict[str, Any]:
    return {
        "state": row.state,
        "mode": row.mode,
        "lease_class": row.lease_class,
        "holder_session": row.holder_session_id,
        "holder_member": row.holder_member_id,
        "fencing_token": int(row.fencing_token) if row.fencing_token is not None else None,
        "resource_key": resource_key(row, extra.get(row.id)),
        "carried_by": row.carried_by_handoff_id,
        "parked_from_handoff": row.parked_from_handoff_id,
        "ended_reason": row.ended_reason,
        "successor": row.successor_claim_id,
        "version": row.version,
    }


def _item(row: Any, extra: Mapping[uuid.UUID, Any]) -> dict[str, Any]:
    return {
        "state": row.state,
        "type": row.type,
        "template": row.template_ref,
        "bucket": row.bucket,
        "priority": row.priority,
        "assignee_member": row.assignee_member_id,
        "assignee_team": row.assignee_team_id,
        "assignee_agent": row.assignee_agent_id,
        "parent": row.parent_id,
        "lock_claim": extra.get(row.id),
        "version": row.version,
    }


def _handoff(row: Any, extra: Mapping[uuid.UUID, Any]) -> dict[str, Any]:
    carried = extra.get(row.id, {"claim": [], "item": []})
    return {
        "state": row.state,
        "sender_session": row.sender_session_id,
        "receiver_member": row.receiver_member_id,
        "receiver_team": row.receiver_team_id,
        "accepting_session": row.accepting_session_id,
        "claims": sorted(carried["claim"]),
        "items": sorted(carried["item"]),
        "claims_parked_until": row.claims_parked_until,
        "version": row.version,
    }


def _run(row: Any, _: Mapping[uuid.UUID, Any]) -> dict[str, Any]:
    return {
        "state": row.state,
        "owner": row.owner_member_id,
        "session": row.session_id,
        "playbook": row.playbook_ref,
        "item": row.item_id,
        "version": row.version,
    }


def _step(row: Any, _: Mapping[uuid.UUID, Any]) -> dict[str, Any]:
    return {
        "run": row.run_id,
        "number": row.number,
        "state": row.state,
        "outcome": row.outcome,
        "assignee_member": row.assignee_member_id,
        "assignee_agent": row.assignee_agent_id,
        "definition_key": row.definition_key,
        "instance": row.instance,
        "version": row.version,
    }


_PROJECTIONS: Final[Mapping[str, Callable[[Any, Mapping[uuid.UUID, Any]], dict[str, Any]]]] = {
    "claim": _claim,
    "item": _item,
    "handoff": _handoff,
    "run": _run,
    "step": _step,
}
