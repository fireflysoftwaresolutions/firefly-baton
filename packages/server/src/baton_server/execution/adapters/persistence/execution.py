"""Sessions, lanes, activities, progress runs with their steps, step checkpoints, decisions, run messages, status
blocks, the session log, session notices and client events on PostgreSQL (data-model.md, "Execution" and "Playbook
runs and checkpoints"), as pyfly ``@repository`` classes.

One class per port, each the one writer of its table. :class:`SqlSessions` also implements coordination's
``SessionLeases``, so the lease a claim procedure extends goes through the same writer as the heartbeat. Versioned
rows are written with a guarded update (shared.persistence.records). Texts are referenced by id and read back as
``TextField`` values. Fields the domain derives are computed here and never written: an activity's active time from
its active intervals (the ledger writes them), a step's approval from the run's decisions.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from decimal import Decimal
from typing import Any

from pyfly.container import repository
from pyfly.data import Mapper
from pyfly.data.relational.sqlalchemy import Repository, Specification
from pyfly.data.relational.upsert import insert_if_absent
from sqlalchemy import (
    ARRAY,
    DateTime,
    Select,
    Table,
    Text,
    Uuid,
    and_,
    any_,
    cast,
    column,
    delete,
    exists,
    func,
    insert,
    literal,
    literal_column,
    or_,
    select,
    table,
    text,
    true,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, TSTZRANGE, distinct_on
from sqlalchemy.orm import aliased

from baton_protocol.problems import ProblemType
from baton_server.coordination.application.api import SessionHolder, SessionLeases, SessionTarget
from baton_server.execution.adapters.persistence.models import (
    ActivityModel,
    ClientEventModel,
    DecisionModel,
    LaneModel,
    ProgressRunModel,
    RunMessageModel,
    RunStepCheckpointModel,
    RunStepModel,
    RunStepRoleModel,
    SessionLogLineModel,
    SessionModel,
    StatusBlockModel,
    StepDependencyModel,
)
from baton_server.execution.application.ports import (
    ActivityRepository,
    AgentSessionStarts,
    CheckpointRepository,
    ClientEventLog,
    DecisionRepository,
    DecisionsSeen,
    ItemRuns,
    LaneRepository,
    MemberSessions,
    MessageRepository,
    NoticeQueue,
    PlannedWork,
    PlanRuns,
    RunningSteps,
    RunPlans,
    RunRepository,
    RunsSeen,
    SessionFilter,
    SessionLogRepository,
    SessionRepository,
    SessionStepRuns,
    StatusRepository,
    UnverifiedStep,
    UnverifiedSteps,
)
from baton_server.execution.domain.calibration import BLOCK, runs_after_the_last_block
from baton_server.execution.domain.sessions import (
    EndReason,
    Lane,
    LaneOutcome,
    Liveness,
    PartKind,
    Session,
    SessionLogLine,
    SessionState,
    StatusBlock,
    WorkPlace,
)
from baton_server.execution.domain.work import (
    Activity,
    ActivityState,
    CheckpointCause,
    Decision,
    DecisionState,
    Evidence,
    Notice,
    Performer,
    ProgressRun,
    RunInput,
    RunMessage,
    RunMode,
    RunState,
    Step,
    StepCheckpoint,
    StepState,
)
from baton_server.shared.kernel.assignment import DIRECT_HOST, Holder, HolderKind
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.errors import Conflict, StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.persistence.models import SessionNoticeModel
from baton_server.shared.persistence.pages import bound, cursor_of, page_of, position, sort
from baton_server.shared.persistence.positions import AsOfKey, AsOfReader, Moment, keyset_as_of, page_as_of
from baton_server.shared.persistence.records import required_text_id, text_fields, text_id, write_versioned

LIVE = (SessionState.ACTIVE.value, SessionState.IDLE.value, SessionState.STALE.value)
OPEN_ACTIVITY = (ActivityState.RUNNING.value, ActivityState.PAUSED.value)
LIVE_RUN = (RunState.RUNNING.value, RunState.BLOCKED.value)
UNFINISHED_RUN = (*LIVE_RUN, RunState.ORPHANED.value)
"""A run whose steps may still be resumed: live, or orphaned by its session's end until a session carries it."""
_OPEN_STEP_STATES = (
    StepState.PENDING.value,
    StepState.RUNNING.value,
    StepState.BLOCKED.value,
    StepState.UNVERIFIED.value,
)
"""A step a removal hands over: pending, running, blocked or unverified (``run_steps_assignee_ix``' predicate)."""

# Read-only: claims (coordination writes them) and active intervals (the ledger writes them).
_claims = table("claims", column("org_id"), column("holder_session_id"), column("state"), schema="baton")
_CLAIM_COLUMNS = (("org_id", Uuid()), ("holder_session_id", Uuid()), ("state", Text()))
"""The columns of coordination's ``claims`` a session's count reads, by name (as of a moment through its history)."""
_entries = table(
    "journal_entries",
    *(
        column(name)
        for name in (
            "org_id",
            "type",
            "subject_type",
            "subject_id",
            "recorded_at",
            "trust",
            "member_id",
            "agent_id",
            "device_id",
            "device_label",
            "session_id",
            "lane_id",
            "service_account_id",
            "on_behalf_member_id",
        )
    ),
    schema="baton",
)
"""The journal's entries a run's start is read from, by name (layout.md): never through the journal's models."""
_approvals = table(
    "approvals",
    column("org_id"),
    column("target_kind"),
    column("target_id"),
    column("verdict"),
    column("created_at"),
    schema="baton",
)
_agents = table(
    "agents", column("org_id"), column("id"), column("member_id"), column("service_account_id"), schema="baton"
)
"""Read-only: the person of each agent that holds a step's role (identity writes agents)."""
_ACTING_MEMBER = literal_column("nullif(current_setting('baton.member_id', true), '')::uuid")
"""The member the unit acts for (its transaction settings), recorded as who added a role."""
_intervals = table(
    "active_intervals", column("org_id"), column("activity_id"), column("period", TSTZRANGE), schema="baton"
)
_documents = table("schema_documents", column("org_id"), column("ref"), column("digest"), schema="baton")
"""Read-only: the digest of the playbook version a run pins (the registry writes its documents)."""
_organizations = table(
    "organizations", column("id", Uuid()), column("idle_after_minutes"), column("stale_end_minutes"), schema="baton"
)
"""Read-only: an organization's idle time and stale end, which the sweeper's due read offsets by (identity writes
them)."""


def _enum_or_none[E](kind: type[E], value: str | None) -> E | None:
    return kind(value) if value is not None else None  # type: ignore[call-arg]


_mapper = Mapper()
_mapper.register_projection(
    SessionModel,
    Session,
    transforms={
        "liveness": lambda row: Liveness(row.liveness),
        "trust": lambda row: TrustLevel(row.trust),
        "state": lambda row: SessionState(row.state),
        "end_reason": lambda row: _enum_or_none(EndReason, row.end_reason),
        "client_seq_high": lambda row: int(row.client_seq_high),
        "place": lambda row: _place(row),
    },
)


def _place(row: Any) -> WorkPlace | None:
    """A session's or a log line's place (ADR 0044 decision 11); None when neither its source nor its part is known."""
    if row.place_source_id is None and row.place_part_kind is None:
        return None
    return WorkPlace(
        source_id=row.place_source_id,
        part_kind=PartKind(row.place_part_kind) if row.place_part_kind is not None else None,
        part_label=row.place_part_label,
    )


def _place_values(place: WorkPlace | None) -> dict[str, Any]:
    return {
        "place_source_id": place.source_id if place is not None else None,
        "place_part_kind": place.part_kind.value if place is not None and place.part_kind is not None else None,
        "place_part_label": place.part_label if place is not None else None,
    }


_mapper.register_projection(
    LaneModel,
    Lane,
    transforms={
        "scope_patterns": lambda row: tuple(row.scope_patterns),
        "outcome": lambda row: _enum_or_none(LaneOutcome, row.outcome),
    },
)


def _session_values(session: Session) -> dict[str, Any]:
    return {
        "org_id": session.org_id,
        "id": session.id,
        "member_id": session.member_id,
        "service_account_id": session.service_account_id,
        "on_behalf_member_id": session.on_behalf_member_id,
        "agent_id": session.agent_id,
        "device_id": session.device_id,
        "project_id": session.project_id,
        "source_id": session.source_id,
        "host_kind": session.host_kind,
        "host_session_id": session.host_session_id,
        "host_detected": session.host_detected,
        "host_version": session.host_version,
        "hooks_state": session.hooks_state,
        "liveness": session.liveness.value,
        "enforcement_cap": session.enforcement_cap,
        "trust": session.trust.value,
        "branch": session.branch,
        "state": session.state.value,
        "started_at": session.started_at,
        "last_heartbeat_at": session.last_heartbeat_at,
        "last_activity_at": session.last_activity_at,
        "lease_end": session.lease_end,
        "stale_since": session.stale_since,
        "turn_started_at": session.turn_started_at,
        "ended_at": session.ended_at,
        "end_reason": session.end_reason.value if session.end_reason is not None else None,
        "forked_from_session_id": session.forked_from_session_id,
        "client_seq_high": session.client_seq_high,
        "surface": session.surface,
        "outage_from": session.outage_from,
        **_place_values(session.place),
    }


def _key(model: Any) -> dict[str, Any]:
    return {"org_id": model.org_id, "id": model.id}


def live_of_members_statement(org_id: uuid.UUID, member_ids: Sequence[uuid.UUID]) -> Select[SessionModel]:
    """The sessions of the members that have not ended (active, idle, stale), by member, start time and id, on
    ``sessions_live_member_ix`` (its predicate as a literal, so every plan may use it)."""
    return (
        select(SessionModel)
        .where(
            SessionModel.org_id == org_id,
            SessionModel.member_id.in_(list(member_ids)),
            SessionModel.state != literal_column(f"'{SessionState.ENDED.value}'"),
        )
        .order_by(SessionModel.member_id, SessionModel.started_at, SessionModel.id)
    )


def latest_runs_statement(org_id: uuid.UUID, item_ids: Sequence[uuid.UUID]) -> Select[ProgressRunModel]:
    """The latest run of each item by start time, then id: one probe of ``progress_runs_item_ix`` per item (a
    ``LATERAL`` first row), whatever the number of runs."""
    items = func.unnest(cast(literal(list(item_ids)), ARRAY(Uuid))).table_valued("item_id").render_derived()
    latest = (
        select(ProgressRunModel)
        .where(ProgressRunModel.org_id == org_id, ProgressRunModel.item_id == items.c.item_id)
        .order_by(ProgressRunModel.started_at.desc(), ProgressRunModel.id.desc())
        .limit(1)
        .lateral("latest_run")
    )
    return select(aliased(ProgressRunModel, latest)).select_from(items).join(latest, true())


def running_steps_statement(
    org_id: uuid.UUID, member_ids: Sequence[uuid.UUID], agent_ids: Sequence[uuid.UUID]
) -> Select[uuid.UUID, uuid.UUID | None, uuid.UUID | None]:
    """Running steps whose responsible person or agent is among those given, by step id: one bitmap of
    ``run_steps_assignee_ix`` and ``run_steps_agent_ix`` (the open-step predicate as a literal state)."""
    sides: list[Any] = []
    if member_ids:
        sides.append(RunStepModel.assignee_member_id.in_(list(member_ids)))
    if agent_ids:
        sides.append(RunStepModel.assignee_agent_id.in_(list(agent_ids)))
    return (
        select(RunStepModel.id, RunStepModel.assignee_member_id, RunStepModel.assignee_agent_id)
        .where(
            RunStepModel.org_id == org_id,
            RunStepModel.state == literal_column(f"'{StepState.RUNNING.value}'"),
            or_(*sides) if sides else literal_column("false"),
        )
        .order_by(RunStepModel.id)
    )


def unverified_steps_statement(
    org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID, *, limit: int
) -> Select[*tuple[Any, ...]]:
    """The unverified steps of the project's unfinished runs held by the member or one of the member's agents,
    newest run first and by number within a run, each with its newest checkpoint's time and the count of them all
    (``UnverifiedSteps.unverified_of``). The member's agents are one array, read once, so each side of the holder's
    OR probes its partial index (``run_steps_assignee_ix``, ``run_steps_agent_ix``), whose predicate the literal
    state matches in a generic plan too; an ``IN`` subquery under the OR would filter a scan of every step instead.
    PostgreSQL looks up the newest checkpoint after the sort and the limit, so only of the steps returned."""
    agents = func.array(
        select(_agents.c.id).where(_agents.c.org_id == org_id, _agents.c.member_id == member_id).scalar_subquery()
    )
    newest = (
        select(func.max(RunStepCheckpointModel.recorded_at))
        .where(
            RunStepCheckpointModel.org_id == org_id,
            RunStepCheckpointModel.step_id == RunStepModel.id,
        )
        .scalar_subquery()
    )
    return (
        select(
            RunStepModel.id,
            RunStepModel.run_id,
            RunStepModel.number,
            RunStepModel.name,
            newest.label("checkpoint_at"),
            func.count().over().label("total"),
        )
        .join(
            ProgressRunModel,
            and_(ProgressRunModel.org_id == RunStepModel.org_id, ProgressRunModel.id == RunStepModel.run_id),
        )
        .where(
            RunStepModel.org_id == org_id,
            RunStepModel.state == literal_column(f"'{StepState.UNVERIFIED.value}'"),
            or_(RunStepModel.assignee_member_id == member_id, RunStepModel.assignee_agent_id == any_(agents)),
            ProgressRunModel.project_id == project_id,
            ProgressRunModel.state.in_([literal_column(f"'{state}'") for state in UNFINISHED_RUN]),
        )
        .order_by(RunStepModel.run_id.desc(), RunStepModel.number, RunStepModel.id)
        .limit(max(limit, 1))
    )


def _session_criteria(root: Any, org_id: uuid.UUID, session_filter: SessionFilter) -> list[Any]:
    """A session list's filter over a model's columns or a table's (``t.c``), now and as of a moment alike."""
    criteria: list[Any] = [root.org_id == org_id]
    for name, value in (
        ("project_id", session_filter.project_id),
        ("member_id", session_filter.member_id),
        ("device_id", session_filter.device_id),
    ):
        if value is not None:
            criteria.append(getattr(root, name) == value)
    states = [state.value for state in session_filter.states]
    if session_filter.ended_since is not None:
        criteria.append(
            or_(root.state.in_(states), and_(root.state == "ended", root.ended_at >= session_filter.ended_since))
        )
    elif states:
        criteria.append(root.state.in_(states))
    return criteria


@repository
class SqlSessions(
    Repository[SessionModel, tuple[uuid.UUID, uuid.UUID]],
    SessionRepository,
    SessionLeases,
    MemberSessions,
    AgentSessionStarts,
):
    """``SessionRepository``, ``MemberSessions``, ``AgentSessionStarts`` and coordination's ``SessionLeases``: the
    one writer of ``sessions``."""

    async def get(self, org_id: uuid.UUID, session_id: uuid.UUID, *, moment: Moment | None = None) -> Session | None:
        """The session now, or as it stood at ``moment`` (None when it did not exist then, ADR 0036)."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                SessionModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == session_id)
            )
            return _mapper.project(past, Session) if past is not None else None
        row = await self._require_session().get(SessionModel, (org_id, session_id), populate_existing=True)
        return _mapper.project(row, Session) if row is not None else None

    async def locked(self, org_id: uuid.UUID, session_id: uuid.UUID) -> Session | None:
        """The session ``FOR UPDATE``: the read waits for a unit that changes its row, and then reads its commit."""
        row = await self._require_session().get(
            SessionModel, (org_id, session_id), populate_existing=True, with_for_update=True
        )
        return _mapper.project(row, Session) if row is not None else None

    async def locked_many(self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]) -> list[Session]:
        """The sessions ``FOR UPDATE`` in id order, in one statement (``ORDER BY id`` locks the rows in that order);
        unknown ids are left out."""
        if not session_ids:
            return []
        rows = await self._require_session().scalars(
            select(SessionModel)
            .where(SessionModel.org_id == org_id, SessionModel.id.in_(sorted(set(session_ids))))
            .order_by(SessionModel.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return [_mapper.project(row, Session) for row in rows]

    async def many(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, Session]:
        """The sessions of ``session_ids`` in one query; unknown ids are left out. As of ``moment``, the versions
        valid then (sessions that did not exist then are left out)."""
        if not session_ids:
            return {}
        if moment is not None:
            wanted = list(dict.fromkeys(session_ids))
            past = await AsOfReader(self._require_session()).models(
                SessionModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(wanted))
            )
            return {row.id: _mapper.project(row, Session) for row in past}
        rows = await self._require_session().scalars(
            select(SessionModel).where(
                SessionModel.org_id == org_id, SessionModel.id.in_(list(dict.fromkeys(session_ids)))
            )
        )
        return {row.id: _mapper.project(row, Session) for row in rows}

    async def find_live(
        self, org_id: uuid.UUID, device_id: uuid.UUID | None, host_kind: str, host_session_id: str
    ) -> Session | None:
        """The live session of a host session on a device (``sessions_host_uq``)."""
        row = await self._require_session().scalar(
            select(SessionModel).where(
                SessionModel.org_id == org_id,
                SessionModel.device_id.is_(None) if device_id is None else SessionModel.device_id == device_id,
                SessionModel.host_kind == host_kind,
                SessionModel.host_session_id == host_session_id,
                SessionModel.state != SessionState.ENDED.value,
            )
        )
        return _mapper.project(row, Session) if row is not None else None

    async def add(self, session: Session) -> None:
        await self._require_session().execute(
            insert(SessionModel).values(**_session_values(session), version=session.version)
        )

    async def save(self, session: Session) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """Write the session over the row at ``session.version`` and move the version on."""
        values = _session_values(session)
        await write_versioned(
            self._require_session(),
            SessionModel,
            _key(session),
            {**values, "version": session.version + 1},
            based_on=session.version,
        )
        session.version += 1

    async def heartbeat(self, session: Session) -> None:
        """One update of ``last_heartbeat_at``, ``last_activity_at``, ``lease_end`` (never shrinking), ``state`` and
        the client's ``turn_started_at``, kept as reported (R50.1)."""
        await self._require_session().execute(
            update(SessionModel)
            .where(SessionModel.org_id == session.org_id, SessionModel.id == session.id)
            .values(
                last_heartbeat_at=session.last_heartbeat_at,
                last_activity_at=session.last_activity_at,
                turn_started_at=session.turn_started_at,
                lease_end=func.greatest(SessionModel.lease_end, session.lease_end),
                state=session.state.value,
                stale_since=session.stale_since,
            )
            .execution_options(synchronize_session=False)
        )

    async def list(
        self, org_id: uuid.UUID, session_filter: SessionFilter, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[Session]:
        """Newest first by ``(started_at, id)``; as of ``moment``, the versions valid then, in the same order and with
        cursors of the same form."""
        if moment is not None:
            return await page_as_of(
                self._require_session(),
                SessionModel,
                moment,
                lambda t: and_(*_session_criteria(t.c, org_id, session_filter)),
                page,
                org_id=org_id,
                sort_property="started_at",
                item=lambda row: _mapper.project(row, Session),
                descending=True,
            )
        order = sort("started_at")
        after = position(page, SessionModel, org_id=org_id, sort_property="started_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(*_session_criteria(root, org_id, session_filter))

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        return page_of(window, lambda row: _mapper.project(row, Session), sort_property="started_at")

    async def others_live_in_project(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        *,
        besides_session: uuid.UUID,
        member_id: uuid.UUID | None,
        limit: int,
        direct: bool | None = None,
    ) -> tuple[list[Session], int]:
        """The newest ``limit`` live sessions of the project but ``besides_session``, in ``list``'s order (newest
        ``started_at`` first, then id), of ``member_id`` only when given, with ``direct`` only the direct sessions
        (host kind ``direct``) or only the others, and how many there are: one read on ``sessions_live_project_ix``,
        the count a window over the same rows (the briefing's other sessions, R29.4)."""
        criteria: list[Any] = [
            SessionModel.org_id == org_id,
            SessionModel.project_id == project_id,
            SessionModel.state.in_(list(LIVE)),
            SessionModel.id != besides_session,
        ]
        if member_id is not None:
            criteria.append(SessionModel.member_id == member_id)
        if direct is not None:
            criteria.append(SessionModel.host_kind == DIRECT_HOST if direct else SessionModel.host_kind != DIRECT_HOST)
        rows = (
            await self._require_session().execute(
                select(SessionModel, func.count().over().label("total"))
                .where(*criteria)
                .order_by(SessionModel.started_at.desc(), SessionModel.id)
                .limit(max(limit, 1))
            )
        ).all()
        total = int(rows[0].total) if rows else 0
        return [_mapper.project(row[0], Session) for row in rows][: max(limit, 0)], total

    async def due_organizations(self) -> list[uuid.UUID]:
        """Organizations with a due lease, a stale heartbeat or a stale end (``baton_due_organizations``, a definer
        resolver: the sweeper reads it before it binds each organization)."""
        rows = await self._require_session().scalars(text("SELECT baton.baton_due_organizations()"))
        return list(rows)

    async def due(self, org_id: uuid.UUID, at: dt.datetime, limit: int) -> list[Session]:
        """Live sessions whose idle, stale or end timer can have run out, whole, in one statement: the lease ended
        (``sessions_lease_due_ix``), the heartbeat stopped (``sessions_heartbeat_ix``), active past the
        organization's idle time since the last activity (``sessions_active_activity_ix``), or stale for at least the
        organization's stale end (``sessions_stale_ix``); the domain decides each one, and a chat session's stale end
        counts from its connector claims' lease too, which only makes it later. An organization whose times cannot be
        read offsets by none, so every active or stale session is a candidate then.

        Every session this reads has something to do, so a pass of ``limit`` sessions in id order leaves no session
        waiting on the ones before it. Rows are locked ``FOR NO KEY UPDATE SKIP LOCKED``: replicas sweeping at once
        take different sessions, and the foreign key checks of claims, activities and lanes on a held session
        (``FOR KEY SHARE``) do not wait for the sweep, whose saves never change a session's key."""

        def minutes(name: str) -> Any:
            setting = select(getattr(_organizations.c, name)).where(_organizations.c.id == org_id).scalar_subquery()
            return literal(at, DateTime(timezone=True)) - func.make_interval(0, 0, 0, 0, 0, func.coalesce(setting, 0))

        statement = (
            select(SessionModel)
            .where(
                SessionModel.org_id == org_id,
                or_(
                    and_(SessionModel.state != "ended", SessionModel.lease_end <= at),
                    and_(
                        SessionModel.state.in_(("active", "idle")),
                        SessionModel.liveness == Liveness.HEARTBEAT.value,
                        SessionModel.last_heartbeat_at < at - dt.timedelta(seconds=90),
                    ),
                    and_(
                        SessionModel.state == "active", SessionModel.last_activity_at <= minutes("idle_after_minutes")
                    ),
                    and_(SessionModel.state == "stale", SessionModel.stale_since <= minutes("stale_end_minutes")),
                ),
            )
            .order_by(SessionModel.id)
            .limit(limit)
            .with_for_update(skip_locked=True, key_share=True)
            .execution_options(populate_existing=True)
        )
        return [_mapper.project(row, Session) for row in (await self._require_session().execute(statement)).scalars()]

    async def live_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[Session]]:
        """Each member's sessions that have not ended, by start time then id, in one read; members without one are
        absent."""
        if not member_ids:
            return {}
        found: dict[uuid.UUID, list[Session]] = {}
        for row in await self._require_session().scalars(live_of_members_statement(org_id, sorted(set(member_ids)))):
            if row.member_id is not None:
                found.setdefault(row.member_id, []).append(_mapper.project(row, Session))
        return found

    async def previous_start(self, org_id: uuid.UUID, session: Session) -> dt.datetime | None:
        """One probe of ``sessions_member_ix`` (org, member, start), the agent filtered among its person's sessions."""
        return await self._require_session().scalar(
            select(SessionModel.started_at)
            .where(
                SessionModel.org_id == org_id,
                SessionModel.member_id == session.member_id,
                SessionModel.agent_id == session.agent_id,
                SessionModel.id != session.id,
                or_(
                    SessionModel.started_at < session.started_at,
                    and_(SessionModel.started_at == session.started_at, SessionModel.id < session.id),
                ),
            )
            .order_by(SessionModel.started_at.desc(), SessionModel.id.desc())
            .limit(1)
        )

    async def live_of_device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> list[uuid.UUID]:
        rows = await self._require_session().scalars(
            select(SessionModel.id)
            .where(SessionModel.org_id == org_id, SessionModel.device_id == device_id, SessionModel.state != "ended")
            .order_by(SessionModel.id)
        )
        return list(rows)

    async def live_of_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[uuid.UUID]:
        rows = await self._require_session().scalars(
            select(SessionModel.id)
            .where(SessionModel.org_id == org_id, SessionModel.member_id == member_id, SessionModel.state != "ended")
            .order_by(SessionModel.id)
        )
        return list(rows)

    async def claims_held(
        self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, int]:
        """Granted claims per session (``claims_session_live_ix``), now or as of ``moment`` (coordination's
        ``claims`` and its history, by name); sessions with none are left out."""
        if not session_ids:
            return {}
        wanted = list(dict.fromkeys(session_ids))
        claims: Any = _claims
        if moment is not None:
            claims = (
                AsOfReader(self._require_session())
                .union_of(
                    "claims",
                    _CLAIM_COLUMNS,
                    moment,
                    lambda t: and_(t.c.org_id == org_id, t.c.holder_session_id.in_(wanted), t.c.state == "granted"),
                )
                .subquery("claims_as_of")
            )
        rows = await self._require_session().execute(
            select(claims.c.holder_session_id, func.count())
            .where(claims.c.org_id == org_id, claims.c.holder_session_id.in_(wanted), claims.c.state == "granted")
            .group_by(claims.c.holder_session_id)
        )
        return {row[0]: int(row[1]) for row in rows}

    # -- SessionLeases (coordination) ------------------------------------------------------------------------------
    async def extend(
        self, org_id: uuid.UUID, session_id: uuid.UUID, lease_time: dt.timedelta, at: dt.datetime
    ) -> dt.datetime:
        """``lease_end = GREATEST(lease_end, at + lease_time)`` of a live session; returns the lease end. The update
        checks in the same statement that the session has not ended, so a grant that waited for the row of a session
        another unit ended (a revocation) fails as ``session-ended`` instead of committing a lease past its end
        (D514)."""
        lease_end = await self._require_session().scalar(
            update(SessionModel)
            .where(
                SessionModel.org_id == org_id,
                SessionModel.id == session_id,
                SessionModel.state != SessionState.ENDED.value,
            )
            .values(lease_end=func.greatest(SessionModel.lease_end, at + lease_time))
            .returning(SessionModel.lease_end)
            .execution_options(synchronize_session=False)
        )
        if lease_end is not None:
            return lease_end
        if await self.get(org_id, session_id) is None:
            raise LookupError(f"session {session_id} does not exist")
        raise Conflict(ProblemType.SESSION_ENDED, "The session has ended; start a new one to claim.")

    async def end(self, org_id: uuid.UUID, session_id: uuid.UUID, at: dt.datetime) -> None:
        """``lease_end = at, state = 'ended'``, run by the first batch of a session end after its scope locks."""
        await self._require_session().execute(
            update(SessionModel)
            .where(SessionModel.org_id == org_id, SessionModel.id == session_id)
            .values(lease_end=at, state=SessionState.ENDED.value, ended_at=func.coalesce(SessionModel.ended_at, at))
            .execution_options(synchronize_session=False)
        )

    async def eligible(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        project_id: uuid.UUID,
        at: dt.datetime,
        exclude_session_id: uuid.UUID | None,
    ) -> list[SessionTarget]:
        """Sessions of the member in the project, not ended, whose lease runs past ``at``, other than
        ``exclude_session_id``, read ``FOR SHARE`` (P10 step 3; ``sessions_live_member_ix``)."""
        criteria: list[Any] = [
            SessionModel.org_id == org_id,
            SessionModel.member_id == member_id,
            SessionModel.project_id == project_id,
            SessionModel.state != SessionState.ENDED.value,
            SessionModel.lease_end > at,
        ]
        if exclude_session_id is not None:
            criteria.append(SessionModel.id != exclude_session_id)
        rows = await self._require_session().execute(
            select(
                SessionModel.id,
                SessionModel.host_kind,
                SessionModel.state,
                SessionModel.last_activity_at,
                SessionModel.started_at,
                SessionModel.place_source_id,
            )
            .where(*criteria)
            .order_by(SessionModel.last_activity_at.desc(), SessionModel.started_at.desc(), SessionModel.id)
            .with_for_update(read=True)
        )
        return [
            SessionTarget(row.id, row.host_kind, row.state, row.last_activity_at, row.started_at, row.place_source_id)
            for row in rows
        ]

    async def active(self, org_id: uuid.UUID, session_id: uuid.UUID) -> bool:
        state = await self._require_session().scalar(
            select(SessionModel.state).where(SessionModel.org_id == org_id, SessionModel.id == session_id)
        )
        return state == SessionState.ACTIVE.value

    async def project_of(self, org_id: uuid.UUID, session_id: uuid.UUID) -> uuid.UUID | None:
        """The project of a session that has not ended; None for an ended or unknown session, or one in no
        project."""
        return await self._require_session().scalar(
            select(SessionModel.project_id).where(
                SessionModel.org_id == org_id,
                SessionModel.id == session_id,
                SessionModel.state != literal_column(f"'{SessionState.ENDED.value}'"),
            )
        )

    async def holder_of(self, org_id: uuid.UUID, session_id: uuid.UUID) -> SessionHolder | None:
        """The member, the service account and the agent of a session that has not ended; None for an ended or
        unknown one."""
        row = (
            await self._require_session().execute(
                select(SessionModel.member_id, SessionModel.service_account_id, SessionModel.agent_id).where(
                    SessionModel.org_id == org_id,
                    SessionModel.id == session_id,
                    SessionModel.state != literal_column(f"'{SessionState.ENDED.value}'"),
                )
            )
        ).first()
        return SessionHolder(row.member_id, row.service_account_id, row.agent_id) if row is not None else None

    async def on_branch(
        self, org_id: uuid.UUID, source_id: uuid.UUID, branch: str
    ) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
        """Sessions not ended whose current branch in the source is ``branch``, and their members (the live
        sessions of the organization, ``sessions_live_member_ix``)."""
        rows = await self._require_session().execute(
            select(SessionModel.id, SessionModel.member_id).where(
                SessionModel.org_id == org_id,
                SessionModel.state != literal_column(f"'{SessionState.ENDED.value}'"),
                SessionModel.source_id == source_id,
                SessionModel.branch == branch,
            )
        )
        sessions: set[uuid.UUID] = set()
        members: set[uuid.UUID] = set()
        for session_id, member_id in rows:
            sessions.add(session_id)
            if member_id is not None:
                members.add(member_id)
        return sessions, members


def _lane_values(lane: Lane) -> dict[str, Any]:
    return {
        "org_id": lane.org_id,
        "id": lane.id,
        "session_id": lane.session_id,
        "label": lane.label,
        "agent_type": lane.agent_type,
        "host_agent_id": lane.host_agent_id,
        "step_id": lane.step_id,
        "scope_patterns": list(lane.scope_patterns),
        "started_at": lane.started_at,
        "ended_at": lane.ended_at,
        "outcome": lane.outcome.value if lane.outcome is not None else None,
    }


@repository
class SqlLanes(Repository[LaneModel, tuple[uuid.UUID, uuid.UUID]], LaneRepository):
    async def get(self, org_id: uuid.UUID, lane_id: uuid.UUID) -> Lane | None:
        row = await self._require_session().get(LaneModel, (org_id, lane_id), populate_existing=True)
        return _mapper.project(row, Lane) if row is not None else None

    async def find_live(self, org_id: uuid.UUID, session_id: uuid.UUID, host_agent_id: str) -> Lane | None:
        """The live lane of a host sub-agent (``lanes_host_uq``)."""
        row = await self._require_session().scalar(
            select(LaneModel).where(
                LaneModel.org_id == org_id,
                LaneModel.session_id == session_id,
                LaneModel.host_agent_id == host_agent_id,
                LaneModel.ended_at.is_(None),
            )
        )
        return _mapper.project(row, Lane) if row is not None else None

    async def add(self, lane: Lane) -> None:
        await self._require_session().execute(insert(LaneModel).values(_lane_values(lane)))

    async def save(self, lane: Lane) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        values = _lane_values(lane)
        await self._require_session().execute(
            update(LaneModel)
            .where(LaneModel.org_id == lane.org_id, LaneModel.id == lane.id)
            .values({name: value for name, value in values.items() if name not in ("org_id", "id")})
            .execution_options(synchronize_session=False)
        )

    async def live_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Lane]:
        return (await self.live_of_sessions(org_id, [session_id])).get(session_id, [])

    async def live_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, list[Lane]]:
        """The live lanes of each session, by start, now or as of ``moment``; sessions without one are left out."""
        if not session_ids:
            return {}
        wanted = list(dict.fromkeys(session_ids))
        rows: Any
        if moment is not None:
            rows = await AsOfReader(self._require_session()).models(
                LaneModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.session_id.in_(wanted), t.c.ended_at.is_(None)),
                order_by=lambda c: [c.session_id, c.started_at, c.id],
            )
        else:
            rows = await self._require_session().scalars(
                select(LaneModel)
                .where(LaneModel.org_id == org_id, LaneModel.session_id.in_(wanted), LaneModel.ended_at.is_(None))
                .order_by(LaneModel.session_id, LaneModel.started_at, LaneModel.id)
            )
        found: dict[uuid.UUID, list[Lane]] = {}
        for row in rows:
            found.setdefault(row.session_id, []).append(_mapper.project(row, Lane))
        return found

    async def many(
        self, org_id: uuid.UUID, lane_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, Lane]:
        """The lanes of ``lane_ids``; as of ``moment``, the versions valid then."""
        if not lane_ids:
            return {}
        if moment is not None:
            wanted = list(dict.fromkeys(lane_ids))
            past = await AsOfReader(self._require_session()).models(
                LaneModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(wanted))
            )
            return {row.id: _mapper.project(row, Lane) for row in past}
        rows = await self._require_session().scalars(
            select(LaneModel).where(LaneModel.org_id == org_id, LaneModel.id.in_(list(dict.fromkeys(lane_ids))))
        )
        return {row.id: _mapper.project(row, Lane) for row in rows}


def _activity_values(activity: Activity) -> dict[str, Any]:
    return {
        "org_id": activity.org_id,
        "id": activity.id,
        "session_id": activity.session_id,
        "lane_id": activity.lane_id,
        "item_id": activity.item_id,
        "step_id": activity.step_id,
        "title": activity.title,
        "state": activity.state.value,
        "started_at": activity.started_at,
        "paused_at": activity.paused_at,
        "ended_at": activity.ended_at,
        "running_since": activity.running_since,
    }


def _active_ms() -> Any:
    """The milliseconds of the activity's active intervals (the ledger records them; 0 without any)."""
    length = func.upper(_intervals.c.period) - func.lower(_intervals.c.period)
    return (
        select(func.coalesce(func.sum(func.extract("epoch", length) * 1000), 0))
        .where(_intervals.c.org_id == ActivityModel.org_id, _intervals.c.activity_id == ActivityModel.id)
        .scalar_subquery()
    )


def _activity(row: Any) -> Activity:
    """An activity of a row of :func:`_activities`: the model, then ``active_ms``."""
    return _activity_of(row[0], row.active_ms)


def _activity_of(model: ActivityModel, active_ms: Any) -> Activity:
    return Activity(
        org_id=model.org_id,
        id=model.id,
        session_id=model.session_id,
        item_id=model.item_id,
        title=model.title,
        started_at=model.started_at,
        lane_id=model.lane_id,
        step_id=model.step_id,
        state=ActivityState(model.state),
        paused_at=model.paused_at,
        ended_at=model.ended_at,
        active_ms=int(active_ms),
        resumed_at=None,
        running_since=model.running_since,
        changed_at=model.sys_from_at,
    )


def _activities() -> Select[*tuple[Any, ...]]:
    return select(ActivityModel, _active_ms().label("active_ms"))


@repository
class SqlActivities(Repository[ActivityModel, tuple[uuid.UUID, uuid.UUID]], ActivityRepository):
    async def get(self, org_id: uuid.UUID, activity_id: uuid.UUID, *, moment: Moment | None = None) -> Activity | None:
        """The activity; as of ``moment``, as it stood then, its active time cut at the moment's commit time (None
        when it did not exist then)."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                ActivityModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == activity_id)
            )
            found = await self._spent_by(org_id, [past] if past is not None else [], moment.committed_at)
            return found[0] if found else None
        row = (
            await self._require_session().execute(
                _activities().where(ActivityModel.org_id == org_id, ActivityModel.id == activity_id)
            )
        ).first()
        return _activity(row) if row is not None else None

    async def _spent_by(self, org_id: uuid.UUID, models: Sequence[ActivityModel], at: dt.datetime) -> list[Activity]:
        """Activities of past rows, in their order, each with the active time its intervals held by ``at``."""
        if not models:
            return []
        length = func.least(func.upper(_intervals.c.period), at) - func.lower(_intervals.c.period)
        spent = await self._require_session().execute(
            select(_intervals.c.activity_id, func.coalesce(func.sum(func.extract("epoch", length) * 1000), 0))
            .where(
                _intervals.c.org_id == org_id,
                _intervals.c.activity_id.in_([model.id for model in models]),
                func.lower(_intervals.c.period) < at,
            )
            .group_by(_intervals.c.activity_id)
        )
        active = {row[0]: row[1] for row in spent}
        return [_activity_of(model, active.get(model.id, 0)) for model in models]

    async def add(self, activity: Activity) -> None:
        await self._require_session().execute(insert(ActivityModel).values(_activity_values(activity)))

    async def save(self, activity: Activity) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        values = _activity_values(activity)
        await self._require_session().execute(
            update(ActivityModel)
            .where(ActivityModel.org_id == activity.org_id, ActivityModel.id == activity.id)
            .values({name: value for name, value in values.items() if name not in ("org_id", "id")})
            .execution_options(synchronize_session=False)
        )

    async def many(self, org_id: uuid.UUID, activity_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Activity]:
        if not activity_ids:
            return {}
        rows = (
            await self._require_session().execute(
                _activities().where(
                    ActivityModel.org_id == org_id, ActivityModel.id.in_(list(dict.fromkeys(activity_ids)))
                )
            )
        ).all()
        return {row[0].id: _activity(row) for row in rows}

    async def current_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, Activity]:
        """The newest running or paused activity of each session (``activities_session_ix``); as of ``moment``, as it
        stood then, its active time cut at the moment's commit time."""
        if not session_ids:
            return {}
        if moment is not None:
            return await self._current_as_of(org_id, list(dict.fromkeys(session_ids)), moment)
        rows = (
            await self._require_session().execute(
                _activities()
                .where(
                    ActivityModel.org_id == org_id,
                    ActivityModel.session_id.in_(list(dict.fromkeys(session_ids))),
                    ActivityModel.state.in_(OPEN_ACTIVITY),
                )
                .order_by(ActivityModel.session_id, ActivityModel.started_at.desc(), ActivityModel.id)
                .ext(distinct_on(ActivityModel.session_id))
            )
        ).all()
        return {row[0].session_id: _activity(row) for row in rows}

    async def _current_as_of(
        self, org_id: uuid.UUID, session_ids: list[uuid.UUID], moment: Moment
    ) -> dict[uuid.UUID, Activity]:
        session = self._require_session()
        models = await AsOfReader(session).models(
            ActivityModel,
            moment,
            lambda t: and_(t.c.org_id == org_id, t.c.session_id.in_(session_ids), t.c.state.in_(OPEN_ACTIVITY)),
            first_of=lambda c: [c.session_id],
            order_by=lambda c: [c.session_id, c.started_at.desc(), c.id],
        )
        if not models:
            return {}
        return {activity.session_id: activity for activity in await self._spent_by(org_id, models, moment.committed_at)}

    async def open_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Activity]:
        """Running and paused activities of the session (``activities_session_ix``)."""
        rows = (
            await self._require_session().execute(
                _activities()
                .where(
                    ActivityModel.org_id == org_id,
                    ActivityModel.session_id == session_id,
                    ActivityModel.state.in_(OPEN_ACTIVITY),
                )
                .order_by(ActivityModel.started_at, ActivityModel.id)
            )
        ).all()
        return [_activity(row) for row in rows]

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        item_id: uuid.UUID | None = None,
        session_id: uuid.UUID | None = None,
        states: tuple[str, ...] | None = None,
        moment: Moment | None = None,
    ) -> Page[Activity]:
        """Newest first by ``(started_at, id)`` (``activities_item_ix`` for an item); as of ``moment``, the versions
        valid then, their active time cut at its commit time, with cursors of the same form."""

        def criteria(root: Any) -> list[Any]:
            found: list[Any] = [root.org_id == org_id]
            if item_id is not None:
                found.append(root.item_id == item_id)
            if session_id is not None:
                found.append(root.session_id == session_id)
            if states:
                found.append(root.state.in_(list(states)))
            return found

        if moment is not None:
            rows, cursor = await keyset_as_of(
                self._require_session(),
                ActivityModel,
                moment,
                lambda t: and_(*criteria(t.c)),
                page,
                org_id=org_id,
                keys=[AsOfKey("started_at", descending=True)],
            )
            return Page(await self._spent_by(org_id, rows, moment.committed_at), cursor)
        order = sort("started_at")
        after = position(page, ActivityModel, org_id=org_id, sort_property="started_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(*criteria(root))

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        rows = (
            await self._require_session().execute(
                _activities().where(ActivityModel.org_id == org_id, ActivityModel.id.in_([m.id for m in window.items]))
            )
        ).all()
        by_id = {row[0].id: _activity(row) for row in rows}
        return page_of(window, lambda model: by_id[model.id], sort_property="started_at")


def _evidence_json(evidence: Evidence | None) -> dict[str, Any] | None:
    if evidence is None:
        return None
    return {
        "glyph": evidence.glyph,
        "text_id": str(text_id(evidence.text, "run_steps.evidence")) if evidence.text is not None else None,
        "result_ids": [str(result) for result in evidence.results],
    }


def _minutes(value: float | None) -> Decimal | None:
    """Active minutes as the column keeps them: one decimal (``numeric(10,1)``)."""
    return Decimal(str(round(value, 1))) if value is not None else None


def _first_close() -> Any:
    """A step's first close: ``first_closed_at``, or ``closed_at`` for a step closed only before it was kept (0084)."""
    return func.coalesce(RunStepModel.first_closed_at, RunStepModel.closed_at).label("closed")


def _run_of_step() -> Any:
    return and_(ProgressRunModel.org_id == RunStepModel.org_id, ProgressRunModel.id == RunStepModel.run_id)


def _sampled() -> Any:
    """When a step of a done run becomes a calibration sample: the later of its first close and its run's end. A step
    closed in a month its run outlives is a sample of the month the run ends, so it never joins, or renumbers, the
    blocks of a month that is already final (C-SN-07)."""
    return func.greatest(func.coalesce(RunStepModel.first_closed_at, RunStepModel.closed_at), ProgressRunModel.ended_at)


def _samples(org_id: uuid.UUID, project_id: uuid.UUID, kind: str, end: dt.datetime) -> Any:
    """A project's calibration samples of ``kind`` sampled before ``end``: ``(closed, first_closed, rank, id,
    estimate, item, started)``, the steps of done runs (rank 0) and the done runs (rank 1). ``closed`` numbers them: a
    step's is ``_sampled``, a run's its end; ``first_closed`` is the step's first close, up to which its time counts, or
    the run's end; ``started`` is the run's start."""
    first = func.coalesce(RunStepModel.first_closed_at, RunStepModel.closed_at)
    sampled = _sampled()
    steps = (
        select(
            sampled.label("closed"),
            first.label("first_closed"),
            literal(0).label("rank"),
            RunStepModel.id.label("id"),
            RunStepModel.estimate_minutes.label("estimate_minutes"),
            literal(None, Uuid()).label("item_id"),
            ProgressRunModel.started_at.label("started"),
        )
        .join(ProgressRunModel, _run_of_step())
        .where(
            RunStepModel.org_id == org_id,
            RunStepModel.kind_of_work == kind,
            first.isnot(None),
            sampled < end,
            ProgressRunModel.project_id == project_id,
            ProgressRunModel.state == RunState.DONE.value,
        )
    )
    runs = select(
        ProgressRunModel.ended_at.label("closed"),
        ProgressRunModel.ended_at.label("first_closed"),
        literal(1).label("rank"),
        ProgressRunModel.id.label("id"),
        ProgressRunModel.estimate_minutes.label("estimate_minutes"),
        ProgressRunModel.item_id.label("item_id"),
        ProgressRunModel.started_at.label("started"),
    ).where(
        ProgressRunModel.org_id == org_id,
        ProgressRunModel.project_id == project_id,
        ProgressRunModel.kind_of_work == kind,
        ProgressRunModel.state == RunState.DONE.value,
        ProgressRunModel.ended_at < end,
    )
    return union_all(steps, runs)


def _by_close(row: PlannedWork) -> tuple[dt.datetime, int, uuid.UUID]:
    """By close, a step before a run closed at the same moment, then by id: the samples' numbering order."""
    return (row.closed_at or dt.datetime.min.replace(tzinfo=dt.UTC), 0 if row.kind == "step" else 1, row.id)


def _step_values(run: ProgressRun, step: Step) -> dict[str, Any]:
    return {
        "org_id": run.org_id,
        "id": step.id,
        "run_id": run.id,
        "number": step.number,
        "name": step.name,
        "kind_of_work": step.kind_of_work,
        "estimate_minutes": step.estimate_minutes,
        "state": step.state.value,
        "assignee_member_id": step.assignee_member_id,
        "assignee_agent_id": step.assignee_agent_id,
        "assignee_lane_id": step.assignee_lane_id,
        "assignee_team_id": step.assignee_team_id,
        "accountable_member_id": step.accountable_member_id,
        "scope_patterns": list(step.scope_patterns),
        "evidence": _evidence_json(step.evidence),
        "skip_reason_text_id": text_id(step.skip_reason, "run_steps.skip_reason_text_id"),
        "needs_recheck": step.needs_recheck,
        "started_at": step.started_at,
        "closed_at": step.closed_at,
        "first_closed_at": step.first_closed_at,
        "active_minutes": _minutes(step.active_minutes),
        "version": step.version,
        "definition_key": step.definition_key,
        "instance": step.instance,
        "performer": step.performer.body() if step.performer is not None else None,
        "optional": step.optional,
        "outcome": step.outcome,
        "session_id": step.session_id,
        "part_text_id": text_id(step.part, "run_steps.part_text_id"),
    }


def _performer(body: dict[str, Any] | None) -> Performer | None:
    """``run_steps.performer``: ``{"role": …}`` or ``{"capability": …}``, null for a step without a playbook."""
    if body is None:
        return None
    return Performer(role=body.get("role"), capability=body.get("capability"))


INPUT_TEXT = "text_id"
"""A free-text input (``text``, ``long_text``, ``uri``) is kept by the id of its stored text; any other by its value."""


def _inputs_json(run: ProgressRun) -> dict[str, dict[str, Any]]:
    """``progress_runs.inputs``: ``{name: {"kind": k, "text_id": id}}`` for free text, ``{name: {"kind": k, "value":
    v}}`` for an id, a date or a number; never the text itself (data-model.md)."""
    kept: dict[str, dict[str, Any]] = {}
    for value in run.inputs:
        if value.text is not None:
            kept[value.name] = {"kind": value.kind, INPUT_TEXT: str(text_id(value.text, "progress_runs.inputs"))}
        else:
            kept[value.name] = {"kind": value.kind, "value": value.value}
    return kept


def _input_text_ids(inputs: dict[str, dict[str, Any]] | None) -> list[uuid.UUID]:
    return [uuid.UUID(entry[INPUT_TEXT]) for entry in (inputs or {}).values() if entry.get(INPUT_TEXT)]


def _inputs(inputs: dict[str, dict[str, Any]] | None, texts: dict[uuid.UUID, TextField]) -> tuple[RunInput, ...]:
    """The run's inputs by name: a JSON object keeps no key order, so the playbook's order is not kept."""
    found: list[RunInput] = []
    for name, entry in sorted((inputs or {}).items()):
        if entry.get(INPUT_TEXT):
            found.append(RunInput(name, entry["kind"], text=texts[uuid.UUID(entry[INPUT_TEXT])]))
        else:
            found.append(RunInput(name, entry["kind"], value=entry.get("value")))
    return tuple(found)


CONSULTED, INFORMED = "consulted", "informed"


def _holder(row: Any, people: dict[uuid.UUID, uuid.UUID | None]) -> Holder:
    if row.agent_id is not None:
        return Holder.agent(row.agent_id, person=people.get(row.agent_id))
    if row.team_id is not None:
        return Holder.team(row.team_id)
    return Holder.person(row.member_id)


_AGENT_COLUMNS = (("org_id", Uuid()), ("id", Uuid()), ("member_id", Uuid()))
_APPROVAL_COLUMNS = (
    ("org_id", Uuid()),
    ("id", Uuid()),
    ("target_kind", Text()),
    ("target_id", Uuid()),
    ("verdict", Text()),
    ("created_at", DateTime(timezone=True)),
)
"""The columns of the ledger's ``approvals`` a run reads, by name (as of a moment through its history)."""


async def _step_roles(
    session: Any, org_id: uuid.UUID, step_ids: Sequence[uuid.UUID], moment: Moment | None = None
) -> dict[uuid.UUID, list[tuple[str, Holder]]]:
    """The consulted and the informed of each step (``run_step_roles``), an agent with its person; as of ``moment``,
    the rows and agents valid then."""
    if not step_ids:
        return {}
    wanted = list(step_ids)
    if moment is None:
        rows = list(
            await session.scalars(
                select(RunStepRoleModel)
                .where(RunStepRoleModel.org_id == org_id, RunStepRoleModel.step_id.in_(wanted))
                .order_by(RunStepRoleModel.step_id, RunStepRoleModel.role, RunStepRoleModel.holder_id)
            )
        )
    else:
        rows = await AsOfReader(session).models(
            RunStepRoleModel,
            moment,
            lambda t: and_(t.c.org_id == org_id, t.c.step_id.in_(wanted)),
            order_by=lambda c: [c.step_id, c.role, c.holder_id],
        )
    agent_ids = sorted({row.agent_id for row in rows if row.agent_id is not None})
    people: dict[uuid.UUID, uuid.UUID | None] = {}
    if agent_ids:
        statement: Any = select(_agents.c.id, _agents.c.member_id).where(
            _agents.c.org_id == org_id, _agents.c.id.in_(agent_ids)
        )
        if moment is not None:
            statement = AsOfReader(session).union_of(
                "agents", _AGENT_COLUMNS, moment, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(agent_ids))
            )
        people = {row.id: row.member_id for row in await session.execute(statement)}
    found: dict[uuid.UUID, list[tuple[str, Holder]]] = {}
    for row in rows:
        found.setdefault(row.step_id, []).append((row.role, _holder(row, people)))
    return found


def _role_row(org_id: uuid.UUID, step_id: uuid.UUID, role: str, holder: Holder) -> dict[str, Any]:
    kind = holder.kind
    return {
        "org_id": org_id,
        "step_id": step_id,
        "role": role,
        "member_id": holder.member_id if kind is HolderKind.PERSON else None,
        "team_id": holder.team_id if kind is HolderKind.TEAM else None,
        "agent_id": holder.agent_id if kind is HolderKind.AGENT else None,
        "created_by_member_id": _ACTING_MEMBER,
    }


async def _write_step_roles(session: Any, org_id: uuid.UUID, steps: Sequence[Step]) -> None:
    """The steps' consulted and informed as their difference from the stored rows: removed rows deleted (their
    versions kept by history), new ones inserted with the acting member as who added them."""
    if not steps:
        return
    stored = {
        (row.step_id, row.role, row.holder_id)
        for row in await session.scalars(
            select(RunStepRoleModel).where(
                RunStepRoleModel.org_id == org_id, RunStepRoleModel.step_id.in_([step.id for step in steps])
            )
        )
    }
    wanted: dict[tuple[uuid.UUID, str, uuid.UUID], Holder] = {}
    for step in steps:
        for role, holders in ((CONSULTED, step.consulted), (INFORMED, step.informed)):
            for holder in holders:
                wanted[(step.id, role, holder.id)] = holder
    for step_id, role, holder_id in sorted(stored - set(wanted)):
        await session.execute(
            delete(RunStepRoleModel).where(
                RunStepRoleModel.org_id == org_id,
                RunStepRoleModel.step_id == step_id,
                RunStepRoleModel.role == role,
                RunStepRoleModel.holder_id == holder_id,
            )
        )
    added = sorted(set(wanted) - stored)
    if added:
        await session.execute(
            insert(RunStepRoleModel).values(
                [
                    _role_row(org_id, step_id, role, wanted[(step_id, role, holder_id)])
                    for step_id, role, holder_id in added
                ]
            )
        )


def _run_values(run: ProgressRun) -> dict[str, Any]:
    return {
        "org_id": run.org_id,
        "id": run.id,
        "session_id": run.session_id,
        "owner_member_id": run.owner_member_id,
        "project_id": run.project_id,
        "goal_text_id": required_text_id(run.goal, "progress_runs.goal_text_id"),
        "mode": run.mode.value,
        "kind_of_work": run.kind_of_work,
        "estimate_minutes": run.estimate_minutes,
        "state": run.state.value,
        "started_at": run.started_at,
        "ended_at": run.ended_at,
        "ended_by_member_id": run.ended_by_member_id,
        "end_reason_text_id": text_id(run.end_reason, "progress_runs.end_reason_text_id"),
        "actual_active_minutes": _minutes(run.actual_active_minutes),
        "plan_id": run.plan_id,
        "item_id": run.item_id,
        "playbook_ref": run.playbook_ref,
        "playbook_digest": _playbook_digest(run),
        "inputs": _inputs_json(run),
    }


def _playbook_digest(run: ProgressRun) -> Any:
    """The digest of the pinned playbook version, read from its registry row in the same statement (null without a
    playbook; an unknown version leaves it null, which ``progress_runs_playbook_ck`` and the reference refuse)."""
    if run.playbook_ref is None:
        return None
    return (
        select(_documents.c.digest)
        .where(_documents.c.org_id == run.org_id, _documents.c.ref == run.playbook_ref)
        .scalar_subquery()
    )


def runs_seen(run: Any, seen: RunsSeen) -> Any:
    """The runs ``seen``'s reader may see, as ``sees_run`` decides it for one run (D525, D592): of a visible project;
    in no project, the reader's own and, unless a token limits the reader to some projects, those with an open step
    whose responsible person is the reader, themselves or beside one of their agents or lanes (R54.1,
    ``run_steps_assignee_ix``)."""
    sides: list[Any] = []
    if seen.projects:
        sides.append(run.project_id.in_(sorted(seen.projects)))
    if seen.member_id is not None:
        owned = run.owner_member_id == seen.member_id
        responsible = exists().where(
            RunStepModel.org_id == run.org_id,
            RunStepModel.run_id == run.id,
            RunStepModel.state.in_([literal_column(f"'{state}'") for state in _OPEN_STEP_STATES]),
            RunStepModel.assignee_member_id == seen.member_id,
        )
        sides.append(and_(run.project_id.is_(None), or_(owned, responsible) if seen.responsible else owned))
    return or_(*sides) if sides else literal_column("false")


@repository
class SqlRuns(
    Repository[ProgressRunModel, tuple[uuid.UUID, uuid.UUID]],
    RunRepository,
    RunPlans,
    RunningSteps,
    PlanRuns,
    ItemRuns,
    SessionStepRuns,
    UnverifiedSteps,
):
    """Progress runs with their steps and step dependencies; a run and its steps are written together. Also
    ``RunningSteps`` (the team view's running steps), ``PlanRuns`` (a plan's runs), ``ItemRuns`` (the latest run
    of each card of a board page), ``SessionStepRuns`` (the runs whose running steps a session runs) and
    ``UnverifiedSteps`` (the steps a member's next session names, R52.8)."""

    async def _runs(
        self, org_id: uuid.UUID, models: Sequence[ProgressRunModel], moment: Moment | None = None
    ) -> list[ProgressRun]:
        """Runs of ``models`` with their steps, dependencies, roles and approvals: the current ones, or as of
        ``moment`` the rows of every table valid then (texts are shared by id, so one read serves both)."""
        if not models:
            return []
        session = self._require_session()
        reader = AsOfReader(session)
        run_ids = [model.id for model in models]
        if moment is None:
            steps = list(
                await session.scalars(
                    select(RunStepModel)
                    .where(RunStepModel.org_id == org_id, RunStepModel.run_id.in_(run_ids))
                    .order_by(RunStepModel.run_id, RunStepModel.number)
                )
            )
        else:
            steps = await reader.models(
                RunStepModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.run_id.in_(run_ids)),
                order_by=lambda c: [c.run_id, c.number],
            )
        step_ids = [step.id for step in steps]
        dependencies: dict[uuid.UUID, list[uuid.UUID]] = {}
        if step_ids:
            if moment is None:
                edges = list(
                    await session.scalars(
                        select(StepDependencyModel).where(
                            StepDependencyModel.org_id == org_id, StepDependencyModel.step_id.in_(step_ids)
                        )
                    )
                )
            else:
                edges = await reader.models(
                    StepDependencyModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.step_id.in_(step_ids))
                )
            for edge in edges:
                dependencies.setdefault(edge.step_id, []).append(edge.depends_on)
        approvals: dict[uuid.UUID, bool] = {}
        decisions: Any = cast_table(DecisionModel)
        if moment is not None:
            decisions = reader.union(
                DecisionModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.run_id.in_(run_ids))
            ).subquery("decisions")
        for approves, state in await session.execute(
            select(decisions.c.approves_step_ids, decisions.c.state).where(
                decisions.c.org_id == org_id, decisions.c.run_id.in_(run_ids)
            )
        ):
            for step_id in approves:
                approvals[step_id] = approvals.get(step_id, False) or state == DecisionState.TAKEN.value
        if step_ids:  # approveStep's verdicts (the ledger's approvals): the latest of each step counts
            verdicts: Any = _approvals
            if moment is not None:
                verdicts = reader.union_of(
                    "approvals",
                    _APPROVAL_COLUMNS,
                    moment,
                    lambda t: and_(t.c.org_id == org_id, t.c.target_kind == "step", t.c.target_id.in_(step_ids)),
                ).subquery("approvals")
            for step_id, verdict in await session.execute(
                select(verdicts.c.target_id, verdicts.c.verdict)
                .where(
                    verdicts.c.org_id == org_id,
                    verdicts.c.target_kind == "step",
                    verdicts.c.target_id.in_(step_ids),
                )
                .order_by(verdicts.c.target_id, verdicts.c.created_at.desc())
                .ext(distinct_on(verdicts.c.target_id))
            ):
                approvals[step_id] = approvals.get(step_id, False) or verdict == "approved"
        texts = await text_fields(
            session,
            org_id,
            [model.goal_text_id for model in models]
            + [model.end_reason_text_id for model in models]
            + [step.skip_reason_text_id for step in steps]
            + [step.part_text_id for step in steps]
            + [
                uuid.UUID(step.evidence["text_id"])
                for step in steps
                if step.evidence is not None and step.evidence.get("text_id")
            ]
            + [text for model in models for text in _input_text_ids(model.inputs)],
        )
        roles = await _step_roles(session, org_id, step_ids, moment)
        numbers = {step.id: step.number for step in steps}
        by_run: dict[uuid.UUID, list[Step]] = {}
        for step in steps:
            evidence = step.evidence
            by_run.setdefault(step.run_id, []).append(
                Step(
                    id=step.id,
                    number=step.number,
                    name=step.name,
                    kind_of_work=step.kind_of_work,
                    estimate_minutes=step.estimate_minutes,
                    depends_on=tuple(sorted(numbers[other] for other in dependencies.get(step.id, []))),
                    state=StepState(step.state),
                    assignee_member_id=step.assignee_member_id,
                    assignee_agent_id=step.assignee_agent_id,
                    assignee_lane_id=step.assignee_lane_id,
                    assignee_team_id=step.assignee_team_id,
                    accountable_member_id=step.accountable_member_id,
                    consulted=frozenset(holder for role, holder in roles.get(step.id, ()) if role == CONSULTED),
                    informed=frozenset(holder for role, holder in roles.get(step.id, ()) if role == INFORMED),
                    scope_patterns=tuple(step.scope_patterns),
                    evidence=Evidence(
                        glyph=evidence["glyph"],
                        text=texts.get(uuid.UUID(evidence["text_id"])) if evidence.get("text_id") else None,
                        results=tuple(uuid.UUID(result) for result in evidence.get("result_ids", [])),
                    )
                    if evidence is not None
                    else None,
                    skip_reason=texts.get(step.skip_reason_text_id) if step.skip_reason_text_id else None,
                    needs_recheck=step.needs_recheck,
                    needs_approval=step.id in approvals,
                    approved=approvals.get(step.id, False),
                    started_at=step.started_at,
                    closed_at=step.closed_at,
                    first_closed_at=step.first_closed_at,
                    active_minutes=float(step.active_minutes) if step.active_minutes is not None else None,
                    version=step.version,
                    definition_key=step.definition_key,
                    instance=step.instance,
                    performer=_performer(step.performer),
                    optional=step.optional,
                    outcome=step.outcome,
                    session_id=step.session_id,
                    part=texts.get(step.part_text_id) if step.part_text_id else None,
                )
            )
        return [
            ProgressRun(
                org_id=model.org_id,
                id=model.id,
                session_id=model.session_id,
                owner_member_id=model.owner_member_id,
                goal=texts[model.goal_text_id],
                started_at=model.started_at,
                project_id=model.project_id,
                mode=RunMode(model.mode),
                kind_of_work=model.kind_of_work,
                estimate_minutes=model.estimate_minutes,
                state=RunState(model.state),
                steps=by_run.get(model.id, []),
                ended_at=model.ended_at,
                actual_active_minutes=float(model.actual_active_minutes)
                if model.actual_active_minutes is not None
                else None,
                version=model.version,
                ended_by_member_id=model.ended_by_member_id,
                end_reason=texts.get(model.end_reason_text_id) if model.end_reason_text_id else None,
                plan_id=model.plan_id,
                item_id=model.item_id,
                playbook_ref=model.playbook_ref,
                playbook_digest=model.playbook_digest.hex() if model.playbook_digest is not None else None,
                inputs=_inputs(model.inputs, texts),
            )
            for model in models
        ]

    async def get(self, org_id: uuid.UUID, run_id: uuid.UUID, *, moment: Moment | None = None) -> ProgressRun | None:
        """The run with its steps; as of ``moment``, the run, steps and dependencies as they stood then (None when it
        did not exist then)."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                ProgressRunModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == run_id)
            )
            runs = await self._runs(org_id, [past] if past is not None else [], moment)
            return runs[0] if runs else None
        model = await self._require_session().get(ProgressRunModel, (org_id, run_id), populate_existing=True)
        runs = await self._runs(org_id, [model] if model is not None else [])
        return runs[0] if runs else None

    async def run_projects(
        self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        """Each run's project (None for a run of no project), in one read of the runs alone, without their steps;
        unknown ids are absent."""
        if not run_ids:
            return {}
        rows = await self._require_session().execute(
            select(ProgressRunModel.id, ProgressRunModel.project_id).where(
                ProgressRunModel.org_id == org_id, ProgressRunModel.id.in_(sorted(set(run_ids)))
            )
        )
        return {row.id: row.project_id for row in rows}

    async def in_flight_ids(self, org_id: uuid.UUID, project_id: uuid.UUID) -> list[uuid.UUID]:
        """The ids of the project's running and blocked runs, by id, in one read of the ids alone: an index-only scan
        of ``progress_runs_in_flight_ix``, whose predicate the states written in the SQL match in every plan."""
        rows = await self._require_session().scalars(
            select(ProgressRunModel.id)
            .where(
                ProgressRunModel.org_id == org_id,
                ProgressRunModel.project_id == project_id,
                ProgressRunModel.state.in_([literal_column(f"'{state}'") for state in LIVE_RUN]),
            )
            .order_by(ProgressRunModel.id)
        )
        return list(rows)

    async def run_plans(self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        if not run_ids:
            return {}
        rows = await self._require_session().execute(
            select(ProgressRunModel.id, ProgressRunModel.plan_id).where(
                ProgressRunModel.org_id == org_id,
                ProgressRunModel.id.in_(sorted(set(run_ids))),
                ProgressRunModel.plan_id.is_not(None),
            )
        )
        return {row.id: row.plan_id for row in rows}

    async def live_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> ProgressRun | None:
        """The session's running or blocked run (``progress_runs_live_uq``)."""
        model = await self._require_session().scalar(
            select(ProgressRunModel).where(
                ProgressRunModel.org_id == org_id,
                ProgressRunModel.session_id == session_id,
                ProgressRunModel.state.in_(LIVE_RUN),
            )
        )
        runs = await self._runs(org_id, [model] if model is not None else [])
        return runs[0] if runs else None

    async def started_by(
        self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[Attribution, dt.datetime]]:
        """Who started each run and when, as its ``run.started`` entry attributes it, in one read of the journal
        (``journal_entries_subject_ix``, one probe per partition); a run whose start entry was erased is absent."""
        if not run_ids:
            return {}
        rows = await self._require_session().execute(
            select(_entries)
            .where(
                _entries.c.org_id == org_id,
                _entries.c.subject_type == "run",
                _entries.c.subject_id.in_(sorted(str(run_id) for run_id in set(run_ids))),
                _entries.c.type == "run.started",
            )
            .order_by(_entries.c.subject_id, _entries.c.recorded_at)
            .ext(distinct_on(_entries.c.subject_id))
        )
        return {
            uuid.UUID(row.subject_id): (
                Attribution(
                    org_id=org_id,
                    trust=TrustLevel(row.trust),
                    member_id=row.member_id,
                    agent_id=row.agent_id,
                    device_id=row.device_id,
                    device_label=DeviceLabel(row.device_label) if row.device_label is not None else None,
                    session_id=row.session_id,
                    lane_id=row.lane_id,
                    service_account_id=row.service_account_id,
                    on_behalf_of=row.on_behalf_member_id,
                ),
                row.recorded_at,
            )
            for row in rows
        }

    async def live_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, ProgressRun]:
        """The running or blocked run of each session (``progress_runs_live_uq``), now or as of ``moment``."""
        if not session_ids:
            return {}
        if moment is not None:
            wanted = list(dict.fromkeys(session_ids))
            past = await AsOfReader(self._require_session()).models(
                ProgressRunModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.session_id.in_(wanted), t.c.state.in_(LIVE_RUN)),
            )
            return {run.session_id: run for run in await self._runs(org_id, past, moment) if run.session_id is not None}
        models = list(
            await self._require_session().scalars(
                select(ProgressRunModel).where(
                    ProgressRunModel.org_id == org_id,
                    ProgressRunModel.session_id.in_(list(dict.fromkeys(session_ids))),
                    ProgressRunModel.state.in_(LIVE_RUN),
                )
            )
        )
        return {run.session_id: run for run in await self._runs(org_id, models) if run.session_id is not None}

    async def running_steps_of(
        self, org_id: uuid.UUID, *, member_ids: Collection[uuid.UUID], agent_ids: Collection[uuid.UUID]
    ) -> list[tuple[uuid.UUID, uuid.UUID | None, uuid.UUID | None]]:
        """``(step id, assignee member, assignee agent)`` of the running steps of those people and agents, by step
        id, in one read (:func:`running_steps_statement`)."""
        if not member_ids and not agent_ids:
            return []
        rows = await self._require_session().execute(
            running_steps_statement(org_id, sorted(set(member_ids)), sorted(set(agent_ids)))
        )
        return [(row[0], row[1], row[2]) for row in rows]

    async def agents_at_work(
        self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        """The agents among those given that ran a session in one of the projects (any session the table keeps), or
        are the responsible agent of an open step of a run in one of them, in one read (R46.9, D530)."""
        if not agent_ids or not project_ids:
            return frozenset()
        agents, projects = sorted(set(agent_ids)), sorted(set(project_ids))
        sessions = select(SessionModel.agent_id).where(
            SessionModel.org_id == org_id, SessionModel.project_id.in_(projects), SessionModel.agent_id.in_(agents)
        )
        steps = (
            select(RunStepModel.assignee_agent_id)
            .join(
                ProgressRunModel,
                and_(ProgressRunModel.org_id == RunStepModel.org_id, ProgressRunModel.id == RunStepModel.run_id),
            )
            .where(
                RunStepModel.org_id == org_id,
                RunStepModel.assignee_agent_id.in_(agents),
                RunStepModel.state.in_([literal_column(f"'{state}'") for state in _OPEN_STEP_STATES]),
                ProgressRunModel.project_id.in_(projects),
            )
        )
        found = await self._require_session().scalars(sessions.union(steps))
        return frozenset(agent for agent in found if agent is not None)

    async def latest_runs_of_items(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, ProgressRun]:
        """Each item's latest run (:func:`latest_runs_statement`) with its steps; items without a run are absent."""
        if not item_ids:
            return {}
        models = list(await self._require_session().scalars(latest_runs_statement(org_id, sorted(set(item_ids)))))
        return {run.item_id: run for run in await self._runs(org_id, models) if run.item_id is not None}

    async def runs_of_plan(
        self, org_id: uuid.UUID, plan_id: uuid.UUID, *, moment: Moment | None = None
    ) -> list[ProgressRun]:
        """Every run of the plan, any state, with its steps, by start time then id (``progress_runs_plan_ix``); as
        of ``moment``, the runs and steps as they stood then (``progress_runs``, ``run_steps`` and the tables of
        their dependencies, roles and approvals, with their history), in the same order."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                ProgressRunModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.plan_id == plan_id),
                order_by=lambda c: [c.started_at, c.id],
            )
            return await self._runs(org_id, past, moment)
        models = list(
            await self._require_session().scalars(
                select(ProgressRunModel)
                .where(ProgressRunModel.org_id == org_id, ProgressRunModel.plan_id == plan_id)
                .order_by(ProgressRunModel.started_at, ProgressRunModel.id)
            )
        )
        return await self._runs(org_id, models)

    async def running_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[ProgressRun]:
        """The runs not yet finished with a running step whose session is ``session_id``, with their steps, by id:
        what the session's end stops (ADR 0037). A run that ended with a reason keeps the steps it ran as they were,
        so nothing stops them. The steps are found on ``run_steps_session_ix``, whose predicate the literal state
        matches in a generic plan too."""
        running = select(RunStepModel.run_id).where(
            RunStepModel.org_id == org_id,
            RunStepModel.session_id == session_id,
            RunStepModel.state == literal_column(f"'{StepState.RUNNING.value}'"),
        )
        models = list(
            await self._require_session().scalars(
                select(ProgressRunModel)
                .where(
                    ProgressRunModel.org_id == org_id,
                    ProgressRunModel.id.in_(running),
                    ProgressRunModel.state.notin_([state.value for state in RunState if state.finished]),
                )
                .order_by(ProgressRunModel.id)
            )
        )
        return await self._runs(org_id, models)

    async def running_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> list[ProgressRun]:
        """:meth:`running_of_session` for several sessions in one read (``run_steps_session_ix``), by id: the runs
        whose running steps the sessions run, which their rows name (R16.24). As of ``moment``, the steps running
        then and their runs as they stood then."""
        if not session_ids:
            return []
        if moment is not None:
            reader, wanted = AsOfReader(self._require_session()), sorted(set(session_ids))
            steps = await reader.models(
                RunStepModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.session_id.in_(wanted), t.c.state == StepState.RUNNING.value),
            )
            run_ids = sorted({step.run_id for step in steps})
            unfinished = [state.value for state in RunState if not state.finished]
            past = await reader.models(
                ProgressRunModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.id.in_(run_ids), t.c.state.in_(unfinished)),
                order_by=lambda c: [c.id],
            )
            return await self._runs(org_id, past, moment) if run_ids else []
        running = select(RunStepModel.run_id).where(
            RunStepModel.org_id == org_id,
            RunStepModel.session_id.in_(sorted(set(session_ids))),
            RunStepModel.state == literal_column(f"'{StepState.RUNNING.value}'"),
        )
        models = list(
            await self._require_session().scalars(
                select(ProgressRunModel)
                .where(
                    ProgressRunModel.org_id == org_id,
                    ProgressRunModel.id.in_(running),
                    ProgressRunModel.state.notin_([state.value for state in RunState if state.finished]),
                )
                .order_by(ProgressRunModel.id)
            )
        )
        return await self._runs(org_id, models)

    async def at_work(self, org_id: uuid.UUID, session_id: uuid.UUID) -> bool:
        """Whether a step or an activity runs in the session, in one round trip."""
        step = select(RunStepModel.id).where(
            RunStepModel.org_id == org_id,
            RunStepModel.session_id == session_id,
            RunStepModel.state == literal_column(f"'{StepState.RUNNING.value}'"),
        )
        activity = select(ActivityModel.id).where(
            ActivityModel.org_id == org_id,
            ActivityModel.session_id == session_id,
            ActivityModel.state == ActivityState.RUNNING.value,
        )
        found = await self._require_session().scalar(select(or_(exists(step), exists(activity))))
        return bool(found)

    async def with_open_steps_of(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[ProgressRun]:
        """The running and blocked runs, in ``project_ids`` (every project when None; none for an empty collection),
        with an open step (pending, running, blocked or unverified) whose responsible is the member or one of the
        member's agents, with their steps, by id: what a removal hands over (D190). The steps are found on
        ``run_steps_assignee_ix`` and ``run_steps_agent_ix``."""
        if project_ids is not None and not project_ids:
            return []
        session = self._require_session()
        agent_ids = list(
            await session.scalars(
                select(_agents.c.id).where(
                    _agents.c.org_id == org_id,
                    func.coalesce(_agents.c.member_id, _agents.c.service_account_id) == member_id,
                    _agents.c.member_id == member_id,
                )
            )
        )
        holders = [RunStepModel.assignee_member_id == member_id]
        if agent_ids:
            holders.append(RunStepModel.assignee_agent_id.in_(sorted(agent_ids)))
        held = select(RunStepModel.run_id).where(
            RunStepModel.org_id == org_id,
            RunStepModel.state.in_([literal_column(f"'{state}'") for state in _OPEN_STEP_STATES]),
            or_(*holders),
        )
        criteria: list[Any] = [
            ProgressRunModel.org_id == org_id,
            ProgressRunModel.state.in_([literal_column(f"'{state}'") for state in LIVE_RUN]),
            ProgressRunModel.id.in_(held),
        ]
        if project_ids is not None:
            criteria.append(ProgressRunModel.project_id.in_(sorted(set(project_ids))))
        models = list(await session.scalars(select(ProgressRunModel).where(*criteria).order_by(ProgressRunModel.id)))
        return await self._runs(org_id, models)

    async def unverified_of(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID, *, limit: int
    ) -> tuple[list[UnverifiedStep], int]:
        """The unverified steps of the project's running, blocked and orphaned runs (a session's end orphans the run
        it owns) held by the member or one of the member's agents, newest run first and by number within a run, each
        with its newest checkpoint's time, the count a window over the same rows: one read (``run_steps_assignee_ix``,
        ``run_steps_agent_ix``, and one probe of ``run_step_checkpoints_step_ix`` per step shown)."""
        statement = unverified_steps_statement(org_id, member_id, project_id, limit=limit)
        rows = (await self._require_session().execute(statement)).all()
        total = int(rows[0].total) if rows else 0
        found = [UnverifiedStep(row.id, row.run_id, row.number, row.name, row.checkpoint_at) for row in rows]
        return found[: max(limit, 0)], total

    async def step_sites(
        self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID | None, str | None, int | None]]:
        """Each step's ``(run_id, project_id, kind_of_work, estimate_minutes)``: the step's own kind and estimate,
        the run's project."""
        if not step_ids:
            return {}
        rows = await self._require_session().execute(
            select(
                RunStepModel.id,
                RunStepModel.run_id,
                ProgressRunModel.project_id,
                RunStepModel.kind_of_work,
                RunStepModel.estimate_minutes,
            )
            .join(
                ProgressRunModel,
                and_(ProgressRunModel.org_id == RunStepModel.org_id, ProgressRunModel.id == RunStepModel.run_id),
            )
            .where(RunStepModel.org_id == org_id, RunStepModel.id.in_(list(dict.fromkeys(step_ids))))
        )
        return {row[0]: (row[1], row[2], row[3], row[4]) for row in rows}

    async def run_starts(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, dt.datetime]:
        """Each step's run's ``started_at``, through the steps' and the runs' primary keys."""
        if not step_ids:
            return {}
        rows = await self._require_session().execute(
            select(RunStepModel.id, ProgressRunModel.started_at)
            .join(
                ProgressRunModel,
                and_(ProgressRunModel.org_id == RunStepModel.org_id, ProgressRunModel.id == RunStepModel.run_id),
            )
            .where(RunStepModel.org_id == org_id, RunStepModel.id.in_(list(dict.fromkeys(step_ids))))
        )
        return {row[0]: row[1] for row in rows}

    async def closed_between(
        self,
        org_id: uuid.UUID,
        *,
        project_ids: Collection[uuid.UUID],
        run_id: uuid.UUID | None,
        kind_of_work: str | None,
        start: dt.datetime,
        end: dt.datetime,
    ) -> list[PlannedWork]:
        """Two reads and the run rows' steps: the steps by first close in the window, through the projects' runs and
        each run's steps, and the done runs by end on ``progress_runs_calibration_ix``. A step calibrates in the
        window only when its run ended in it too, since it is a sample of the month its run ends (``_sampled``)."""
        if not project_ids:
            return []
        projects = sorted(set(project_ids))
        closed = _first_close()
        steps = (
            select(
                RunStepModel.id,
                RunStepModel.estimate_minutes,
                RunStepModel.kind_of_work,
                ProgressRunModel.project_id,
                ProgressRunModel.state,
                ProgressRunModel.ended_at,
                closed,
                ProgressRunModel.started_at,
            )
            .join(ProgressRunModel, _run_of_step())
            .where(
                RunStepModel.org_id == org_id, closed >= start, closed < end, ProgressRunModel.project_id.in_(projects)
            )
        )
        runs: list[Any] = [
            ProgressRunModel.org_id == org_id,
            ProgressRunModel.state == RunState.DONE.value,
            ProgressRunModel.ended_at >= start,
            ProgressRunModel.ended_at < end,
            ProgressRunModel.project_id.in_(projects),
        ]
        if run_id is not None:
            steps = steps.where(RunStepModel.run_id == run_id)
            runs.append(ProgressRunModel.id == run_id)
        if kind_of_work is not None:
            steps = steps.where(RunStepModel.kind_of_work == kind_of_work)
            runs.append(ProgressRunModel.kind_of_work == kind_of_work)
        session = self._require_session()
        found = [
            PlannedWork(
                "step",
                step_id,
                estimate,
                kind,
                frozenset({step_id}),
                calibrates=state == RunState.DONE.value and (ended is None or ended < end),
                closed_at=at,
                project_id=project_id,
                run_started_at=started,
            )
            for step_id, estimate, kind, project_id, state, ended, at, started in await session.execute(steps)
        ]
        done = await session.execute(
            select(
                ProgressRunModel.id,
                ProgressRunModel.estimate_minutes,
                ProgressRunModel.kind_of_work,
                ProgressRunModel.item_id,
                ProgressRunModel.ended_at,
                ProgressRunModel.project_id,
                ProgressRunModel.started_at,
            ).where(*runs)
        )
        found += await self._run_rows(org_id, [tuple(row) for row in done])
        return sorted(found, key=_by_close)

    async def last_blocks(
        self, org_id: uuid.UUID, kinds: Collection[tuple[uuid.UUID, str]], end: dt.datetime
    ) -> dict[tuple[uuid.UUID, str], list[PlannedWork]]:
        """Per kind, one count of its samples and one read of its last complete block at an offset, both over the
        steps of the project's done runs (``run_steps (org_id, run_id, number)``) and its done runs of the kind
        (``progress_runs_calibration_ix``), numbered as ``_samples`` says; each sample's ``closed_at`` is its own
        close, up to which its time counts."""
        session = self._require_session()
        blocks: dict[tuple[uuid.UUID, str], list[PlannedWork]] = {}
        for project_id, kind in dict.fromkeys(kinds):
            samples = _samples(org_id, project_id, kind, end).subquery()
            complete = (await session.execute(select(func.count()).select_from(samples))).scalar_one() // BLOCK
            if not complete:
                continue
            rows = await session.execute(
                select(
                    samples.c.first_closed,
                    samples.c.rank,
                    samples.c.id,
                    samples.c.estimate_minutes,
                    samples.c.item_id,
                    samples.c.started,
                )
                .order_by(samples.c.closed, samples.c.rank, samples.c.id)
                .offset((complete - 1) * BLOCK)
                .limit(BLOCK)
            )
            block: list[PlannedWork] = []
            runs: list[tuple[Any, ...]] = []
            numbered: dict[uuid.UUID, int] = {}
            for at, rank, sample_id, estimate, item_id, started in rows:
                numbered[sample_id] = len(numbered)
                if rank == 0:
                    block.append(
                        PlannedWork(
                            "step",
                            sample_id,
                            estimate,
                            kind,
                            frozenset({sample_id}),
                            closed_at=at,
                            project_id=project_id,
                            run_started_at=started,
                        )
                    )
                else:
                    runs.append((sample_id, estimate, kind, item_id, at, project_id, started))
            blocks[project_id, kind] = sorted(
                [*block, *await self._run_rows(org_id, runs)], key=lambda sample: numbered[sample.id]
            )
        return blocks

    async def _run_rows(self, org_id: uuid.UUID, runs: Sequence[tuple[Any, ...]]) -> list[PlannedWork]:
        """``(id, estimate, kind of work, item, end, project, start)`` of done runs as their rows, with their steps."""
        if not runs:
            return []
        steps: dict[uuid.UUID, set[uuid.UUID]] = {}
        for run_id, step_id in await self._require_session().execute(
            select(RunStepModel.run_id, RunStepModel.id).where(
                RunStepModel.org_id == org_id, RunStepModel.run_id.in_([run[0] for run in runs])
            )
        ):
            steps.setdefault(run_id, set()).add(step_id)
        return [
            PlannedWork(
                "run",
                run_id,
                estimate,
                kind,
                frozenset(steps.get(run_id, ())),
                item_id,
                closed_at=ended_at,
                project_id=project_id,
                run_started_at=started_at,
            )
            for run_id, estimate, kind, item_id, ended_at, project_id, started_at in runs
        ]

    async def _write_steps(self, run: ProgressRun, existing: set[uuid.UUID]) -> None:
        session = self._require_session()
        for step in run.steps:
            values = _step_values(run, step)
            if step.id in existing:
                await session.execute(
                    update(RunStepModel)
                    .where(RunStepModel.org_id == run.org_id, RunStepModel.id == step.id)
                    .values({name: value for name, value in values.items() if name not in ("org_id", "id", "run_id")})
                    .execution_options(synchronize_session=False)
                )
            else:
                await session.execute(insert(RunStepModel).values(values))
        by_number = {step.number: step.id for step in run.steps}
        wanted = {(step.id, by_number[number]) for step in run.steps for number in step.depends_on}
        step_ids = [step.id for step in run.steps]
        stored: set[tuple[uuid.UUID, uuid.UUID]] = set()
        if step_ids:
            stored = {
                (edge.step_id, edge.depends_on)
                for edge in await session.scalars(
                    select(StepDependencyModel).where(
                        StepDependencyModel.org_id == run.org_id, StepDependencyModel.step_id.in_(step_ids)
                    )
                )
            }
        for step_id, depends_on in sorted(stored - wanted):
            await session.execute(
                delete(StepDependencyModel).where(
                    StepDependencyModel.org_id == run.org_id,
                    StepDependencyModel.step_id == step_id,
                    StepDependencyModel.depends_on == depends_on,
                )
            )
        await _write_step_roles(session, run.org_id, run.steps)
        if wanted - stored:
            await session.execute(
                insert(StepDependencyModel),
                [
                    {"org_id": run.org_id, "step_id": step_id, "depends_on": depends_on}
                    for step_id, depends_on in sorted(wanted - stored)
                ],
            )

    async def add(self, run: ProgressRun) -> None:
        await self._require_session().execute(insert(ProgressRunModel).values(**_run_values(run), version=run.version))
        await self._write_steps(run, set())

    async def save(self, run: ProgressRun, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """Write the run and its steps; ``StaleVersion`` with the run's own version when the run or one of its steps
        moved since ``based_on``, the ``ProgressRun.revision`` the write read.

        The run row is locked first, so a concurrent write of the run waits for this one and its own check, a
        statement later in READ COMMITTED, sees what this one committed: of two writes read from one revision, one
        commits. The run's plan is not written here (``move_to_plan``)."""
        session = self._require_session()
        current = await session.scalar(
            select(ProgressRunModel.version)
            .where(ProgressRunModel.org_id == run.org_id, ProgressRunModel.id == run.id)
            .with_for_update()
        )
        if current is None:
            raise LookupError(f"progress_runs {_key(run)} does not exist")
        steps = await session.scalar(
            select(func.coalesce(func.sum(RunStepModel.version), 0)).where(
                RunStepModel.org_id == run.org_id, RunStepModel.run_id == run.id
            )
        )
        if int(current) + int(steps or 0) != based_on:
            raise StaleVersion(int(current))
        values = _run_values(run)
        await session.execute(
            update(ProgressRunModel)
            .where(ProgressRunModel.org_id == run.org_id, ProgressRunModel.id == run.id)
            .values(
                {
                    **{k: v for k, v in values.items() if k not in ("org_id", "id", "plan_id")},
                    "version": run.version,
                }
            )
            .execution_options(synchronize_session=False)
        )
        existing = set(
            await session.scalars(
                select(RunStepModel.id).where(RunStepModel.org_id == run.org_id, RunStepModel.run_id == run.id)
            )
        )
        await self._write_steps(run, existing)

    async def move_to_plan(self, org_id: uuid.UUID, run_id: uuid.UUID, plan_id: uuid.UUID | None) -> None:
        """Only the run's plan: no field of its verified state, so it moves no version, and a step write read before
        the move never moves the run back (``save`` leaves the plan alone)."""
        await self._require_session().execute(
            update(ProgressRunModel)
            .where(ProgressRunModel.org_id == org_id, ProgressRunModel.id == run_id)
            .values(plan_id=plan_id)
            .execution_options(synchronize_session=False)
        )

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        session_id: uuid.UUID | None = None,
        member_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        states: tuple[str, ...] | None = None,
        owner_member_id: uuid.UUID | None = None,
        item_id: uuid.UUID | None = None,
        seen: RunsSeen | None = None,
        moment: Moment | None = None,
    ) -> Page[ProgressRun]:
        """Newest first by ``(started_at, id)``; ``member_id`` and ``owner_member_id`` both name the owner;
        ``item_id`` the runs that serve that item (``progress_runs_item_ix``); ``seen`` only the runs that reader
        may see, in the query, so a page of runs the reader may not see never hides a later one. As of ``moment``,
        the runs that matched then, as they stood then (who may see them is decided now), with the same cursors."""

        def criteria(root: Any) -> list[Any]:
            found: list[Any] = [root.org_id == org_id]
            if session_id is not None:
                found.append(root.session_id == session_id)
            if item_id is not None:
                found.append(root.item_id == item_id)
            for owner in {member_id, owner_member_id} - {None}:
                found.append(root.owner_member_id == owner)
            if project_id is not None:
                found.append(root.project_id == project_id)
            if states:
                found.append(root.state.in_(list(states)))
            if seen is not None and not seen.every:
                found.append(runs_seen(root, seen))
            return found

        if moment is not None:
            rows, cursor = await keyset_as_of(
                self._require_session(),
                ProgressRunModel,
                moment,
                lambda t: and_(*criteria(t.c)),
                page,
                org_id=org_id,
                keys=[AsOfKey("started_at", descending=True)],
            )
            return Page(await self._runs(org_id, rows, moment), cursor)
        order = sort("started_at")
        after = position(page, ProgressRunModel, org_id=org_id, sort_property="started_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(*criteria(root))

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        runs = {run.id: run for run in await self._runs(org_id, window.items)}
        return page_of(window, lambda model: runs[model.id], sort_property="started_at")

    async def calibration(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, kind_of_work: str | None
    ) -> list[tuple[int, float, uuid.UUID]]:
        """``(estimate_minutes, actual_active_minutes, owner)`` of the last complete block of done runs that have
        both, numbered by their close (``ended_at``, then id), newest first; none before the first block completes
        (``progress_runs_calibration_ix``)."""
        finished = (
            ProgressRunModel.org_id == org_id,
            ProgressRunModel.project_id.is_(None) if project_id is None else ProgressRunModel.project_id == project_id,
            ProgressRunModel.kind_of_work.is_(None)
            if kind_of_work is None
            else ProgressRunModel.kind_of_work == kind_of_work,
            ProgressRunModel.state == RunState.DONE.value,
            ProgressRunModel.estimate_minutes.is_not(None),
            ProgressRunModel.actual_active_minutes.is_not(None),
        )
        session = self._require_session()
        filling = runs_after_the_last_block(
            (await session.execute(select(func.count()).select_from(ProgressRunModel).where(*finished))).scalar_one()
        )
        if filling is None:
            return []
        rows = await session.execute(
            select(
                ProgressRunModel.estimate_minutes,
                ProgressRunModel.actual_active_minutes,
                ProgressRunModel.owner_member_id,
            )
            .where(*finished)
            .order_by(ProgressRunModel.ended_at.desc(), ProgressRunModel.id.desc())
            .offset(filling)
            .limit(BLOCK)
        )
        return [
            (int(estimate), float(actual), owner)
            for estimate, actual, owner in rows
            if estimate is not None and actual is not None
        ]


def _decision_values(decision: Decision) -> dict[str, Any]:
    return {
        "org_id": decision.org_id,
        "id": decision.id,
        "run_id": decision.run_id,
        "project_id": decision.project_id,
        "initiative_id": decision.initiative_id,
        "question_text_id": required_text_id(decision.question, "decisions.question_text_id"),
        "options": [{"letter": letter, "text": label} for letter, label in decision.options],
        "recommended": decision.recommended,
        "mode": decision.mode.value,
        "addressee_member_id": decision.addressee_member_id,
        "approves_step_ids": list(decision.approves_step_ids),
        "state": decision.state.value,
        "chosen": decision.chosen,
        "automatic": decision.automatic,
        "decided_by_member_id": decision.decided_by_member_id,
        "decided_at": decision.decided_at,
        "asked_by_session_id": decision.asked_by_session_id,
        "asked_by_lane_id": decision.asked_by_lane_id,
        "created_at": decision.created_at,
        "due_at": decision.due_at,
    }


@repository
class SqlDecisions(Repository[DecisionModel, tuple[uuid.UUID, uuid.UUID]], DecisionRepository):
    async def _decisions(self, org_id: uuid.UUID, models: Sequence[DecisionModel]) -> list[Decision]:
        texts = await text_fields(self._require_session(), org_id, [model.question_text_id for model in models])
        return [
            Decision(
                org_id=model.org_id,
                id=model.id,
                question=texts[model.question_text_id],
                options=tuple((option["letter"], option["text"]) for option in model.options),
                recommended=model.recommended,
                mode=RunMode(model.mode),
                created_at=model.created_at,
                run_id=model.run_id,
                project_id=model.project_id,
                initiative_id=model.initiative_id,
                addressee_member_id=model.addressee_member_id,
                approves_step_ids=tuple(model.approves_step_ids),
                state=DecisionState(model.state),
                chosen=model.chosen,
                automatic=model.automatic,
                decided_by_member_id=model.decided_by_member_id,
                decided_at=model.decided_at,
                asked_by_session_id=model.asked_by_session_id,
                asked_by_lane_id=model.asked_by_lane_id,
                version=model.version,
                due_at=model.due_at,
            )
            for model in models
        ]

    async def many(self, org_id: uuid.UUID, decision_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Decision]:
        if not decision_ids:
            return {}
        models = list(
            await self._require_session().scalars(
                select(DecisionModel).where(
                    DecisionModel.org_id == org_id, DecisionModel.id.in_(list(dict.fromkeys(decision_ids)))
                )
            )
        )
        return {decision.id: decision for decision in await self._decisions(org_id, models)}

    async def get(self, org_id: uuid.UUID, decision_id: uuid.UUID, *, moment: Moment | None = None) -> Decision | None:
        """The decision; as of ``moment``, as it stood then (None when it did not exist then)."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                DecisionModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == decision_id)
            )
            found = await self._decisions(org_id, [past] if past is not None else [])
            return found[0] if found else None
        model = await self._require_session().get(DecisionModel, (org_id, decision_id), populate_existing=True)
        found = await self._decisions(org_id, [model] if model is not None else [])
        return found[0] if found else None

    async def add(self, decision: Decision) -> None:
        await self._require_session().execute(
            insert(DecisionModel).values(**_decision_values(decision), version=decision.version)
        )

    async def save(self, decision: Decision, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        values = _decision_values(decision)
        await write_versioned(
            self._require_session(),
            DecisionModel,
            _key(decision),
            {**{k: v for k, v in values.items() if k not in ("org_id", "id")}, "version": decision.version},
            based_on=based_on,
        )

    async def waiting_of_run(self, org_id: uuid.UUID, run_id: uuid.UUID, *, moment: Moment | None = None) -> int:
        """The run's open decisions; as of ``moment``, those open then."""
        if moment is not None:
            open_then = AsOfReader(self._require_session()).union(
                DecisionModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.run_id == run_id, t.c.state == DecisionState.OPEN.value),
            )
            counted = await self._require_session().scalar(select(func.count()).select_from(open_then.subquery()))
            return int(counted or 0)
        return int(
            await self._require_session().scalar(
                select(func.count()).where(
                    DecisionModel.org_id == org_id,
                    DecisionModel.run_id == run_id,
                    DecisionModel.state == DecisionState.OPEN.value,
                )
            )
            or 0
        )

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        run_id: uuid.UUID | None = None,
        addressee_member_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        states: tuple[str, ...] | None = None,
        moment: Moment | None = None,
        seen: DecisionsSeen | None = None,
    ) -> Page[Decision]:
        """Newest first by ``(created_at, id)``; as of ``moment``, the decisions that matched then, as they stood.

        With ``seen`` and neither a run nor a project, the decisions of initiatives are those ``seen`` names. Each kind
        is its own read after the cursor: the decisions of runs and projects; those of the reader's initiatives, which
        walk ``decisions_initiative_ix`` (in its order for one initiative); and those addressed to the reader in any
        other initiative. The page is the newest of the three."""

        def criteria(root: Any) -> list[Any]:
            found: list[Any] = [root.org_id == org_id]
            if run_id is not None:
                found.append(root.run_id == run_id)
            if addressee_member_id is not None:
                found.append(root.addressee_member_id == addressee_member_id)
            if project_id is not None:
                found.append(root.project_id == project_id)
            if states:
                found.append(root.state.in_(list(states)))
            return found

        if seen is None or run_id is not None or project_id is not None:
            return await self._newest_first(org_id, page, criteria, moment)
        initiatives = sorted(seen.initiatives)
        reads: list[Callable[[Any], Sequence[Any]]] = [lambda root: [*criteria(root), root.initiative_id.is_(None)]]
        if initiatives:
            reads.append(lambda root: [*criteria(root), root.initiative_id.in_(initiatives)])
        if seen.member_id is not None and addressee_member_id in (None, seen.member_id):

            def addressed(root: Any) -> Sequence[Any]:
                other = [root.initiative_id.not_in(initiatives)] if initiatives else []
                return [
                    *criteria(root),
                    root.addressee_member_id == seen.member_id,
                    root.initiative_id.is_not(None),
                    *other,
                ]

            reads.append(addressed)
        return _newest_of([await self._newest_first(org_id, page, read, moment) for read in reads], page.limit)

    async def _newest_first(
        self, org_id: uuid.UUID, page: PageRequest, criteria: Callable[[Any], Sequence[Any]], moment: Moment | None
    ) -> Page[Decision]:
        if moment is not None:
            rows, cursor = await keyset_as_of(
                self._require_session(),
                DecisionModel,
                moment,
                lambda t: and_(*criteria(t.c)),
                page,
                org_id=org_id,
                keys=[AsOfKey("created_at", descending=True)],
            )
            return Page(await self._decisions(org_id, rows), cursor)
        order = sort("created_at")
        after = position(page, DecisionModel, org_id=org_id, sort_property="created_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(*criteria(root))

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        decisions = {decision.id: decision for decision in await self._decisions(org_id, window.items)}
        return page_of(window, lambda model: decisions[model.id], sort_property="created_at")


def _newest_of(pages: Sequence[Page[Decision]], limit: int) -> Page[Decision]:
    """One page of pages read after the same cursor: their ``limit`` newest decisions by ``(created_at, id)``, and a
    cursor after the last of them when any page had more, or the pages hold more than one page's worth."""
    if len(pages) == 1:
        return pages[0]
    newest = sorted((decision for found in pages for decision in found.items), key=lambda decision: decision.id)
    newest.sort(key=lambda decision: decision.created_at, reverse=True)  # stable: the id breaks a tie, ascending
    kept = newest[:limit]
    if not kept or (len(newest) <= limit and all(found.next_cursor is None for found in pages)):
        return Page(kept, None)
    return Page(kept, cursor_of([kept[-1].created_at], kept[-1].id))


def _message_values(message: RunMessage) -> dict[str, Any]:
    return {
        "org_id": message.org_id,
        "id": message.id,
        "run_id": message.run_id,
        "kind": message.kind,
        "from_session_id": message.from_session_id,
        "from_lane_id": message.from_lane_id,
        "from_member_id": message.from_member_id,
        "to_lane_id": message.to_lane_id,
        "to_member_id": message.to_member_id,
        "in_reply_to": message.in_reply_to,
        "text_id": required_text_id(message.text, "run_messages.text_id"),
        "created_at": message.created_at,
        "acknowledged_at": message.acknowledged_at,
    }


@repository
class SqlRunMessages(Repository[RunMessageModel, tuple[uuid.UUID, uuid.UUID]], MessageRepository):
    async def _messages(self, org_id: uuid.UUID, models: Sequence[RunMessageModel]) -> list[RunMessage]:
        texts = await text_fields(self._require_session(), org_id, [model.text_id for model in models])
        return [
            RunMessage(
                org_id=model.org_id,
                id=model.id,
                run_id=model.run_id,
                kind=model.kind,
                text=texts[model.text_id],
                created_at=model.created_at,
                from_session_id=model.from_session_id,
                from_lane_id=model.from_lane_id,
                from_member_id=model.from_member_id,
                to_lane_id=model.to_lane_id,
                to_member_id=model.to_member_id,
                in_reply_to=model.in_reply_to,
                acknowledged_at=model.acknowledged_at,
            )
            for model in models
        ]

    async def get(self, org_id: uuid.UUID, message_id: uuid.UUID) -> RunMessage | None:
        model = await self._require_session().get(RunMessageModel, (org_id, message_id), populate_existing=True)
        found = await self._messages(org_id, [model] if model is not None else [])
        return found[0] if found else None

    async def add(self, message: RunMessage) -> None:
        await self._require_session().execute(insert(RunMessageModel).values(_message_values(message)))

    async def save(self, message: RunMessage) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """A message changes only when it is acknowledged."""
        await self._require_session().execute(
            update(RunMessageModel)
            .where(RunMessageModel.org_id == message.org_id, RunMessageModel.id == message.id)
            .values(acknowledged_at=message.acknowledged_at)
            .execution_options(synchronize_session=False)
        )

    async def of_run(
        self,
        org_id: uuid.UUID,
        run_id: uuid.UUID,
        page: PageRequest,
        *,
        unacknowledged: bool = False,
        to_lane_id: uuid.UUID | None = None,
        moment: Moment | None = None,
    ) -> Page[RunMessage]:
        """Oldest first by ``(created_at, id)``: a conversation reads in order (``run_messages_unacked_ix`` for the
        unacknowledged ones of a lane). As of ``moment``, the messages sent by then; an acknowledgment, a time kept in
        place, counts once it came by the moment's commit time."""
        if moment is not None:
            at = moment.committed_at

            def past(t: Any) -> Any:
                found: list[Any] = [t.c.org_id == org_id, t.c.run_id == run_id]
                if unacknowledged:
                    found.append(or_(t.c.acknowledged_at.is_(None), t.c.acknowledged_at > at))
                if to_lane_id is not None:
                    found.append(t.c.to_lane_id == to_lane_id)
                return and_(*found)

            rows, cursor = await keyset_as_of(
                self._require_session(),
                RunMessageModel,
                moment,
                past,
                page,
                org_id=org_id,
                keys=[AsOfKey("created_at")],
            )
            for row in rows:  # transient rows: the acknowledgment as it stood then
                if row.acknowledged_at is not None and row.acknowledged_at > at:
                    row.acknowledged_at = None
            return Page(await self._messages(org_id, rows), cursor)
        order = sort("created_at", descending=False)
        after = position(page, RunMessageModel, org_id=org_id, sort_property="created_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            criteria: list[Any] = [root.org_id == org_id, root.run_id == run_id]
            if unacknowledged:
                criteria.append(root.acknowledged_at.is_(None))
            if to_lane_id is not None:
                criteria.append(root.to_lane_id == to_lane_id)
            return statement.where(*criteria)

        spec: Specification[RunMessageModel] = Specification(apply)
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        messages = {message.id: message for message in await self._messages(org_id, window.items)}
        return page_of(window, lambda model: messages[model.id], sort_property="created_at")


def _checkpoint_values(checkpoint: StepCheckpoint) -> dict[str, Any]:
    return {
        "org_id": checkpoint.org_id,
        "id": checkpoint.id,
        "run_id": checkpoint.run_id,
        "step_id": checkpoint.step_id,
        "activity_id": checkpoint.activity_id,
        "cause": checkpoint.cause.value,
        "note_text_id": text_id(checkpoint.note, "run_step_checkpoints.note_text_id"),
        "result_ids": list(checkpoint.result_ids),
        "claim_ids": list(checkpoint.claim_ids),
        "session_id": checkpoint.session_id,
        "recorded_at": checkpoint.recorded_at,
    }


@repository
class SqlCheckpoints(Repository[RunStepCheckpointModel, tuple[uuid.UUID, uuid.UUID]], CheckpointRepository):
    """The checkpoints of run steps and activities (``run_step_checkpoints``, ADR 0037): insert-only and kept with
    their runs, so a read as of a moment reads the rows whose insert its journal position covers. Every read of a
    step's checkpoints is on ``run_step_checkpoints_step_ix`` (org, step, ``recorded_at`` descending, id), of an
    activity's on ``run_step_checkpoints_activity_ix``."""

    async def _checkpoints(self, org_id: uuid.UUID, models: Sequence[RunStepCheckpointModel]) -> list[StepCheckpoint]:
        texts = await text_fields(self._require_session(), org_id, [model.note_text_id for model in models])
        return [
            StepCheckpoint(
                org_id=model.org_id,
                id=model.id,
                run_id=model.run_id,
                step_id=model.step_id,
                cause=CheckpointCause(model.cause),
                recorded_at=model.recorded_at,
                note=texts[model.note_text_id] if model.note_text_id is not None else None,
                result_ids=tuple(model.result_ids),
                claim_ids=tuple(model.claim_ids),
                session_id=model.session_id,
                activity_id=model.activity_id,
            )
            for model in models
        ]

    async def add(self, checkpoint: StepCheckpoint) -> None:
        await self._require_session().execute(insert(RunStepCheckpointModel).values(_checkpoint_values(checkpoint)))

    async def latest_of_steps(
        self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, StepCheckpoint]:
        """Each step's newest checkpoint (``recorded_at``, then the greater id), steps without one absent: one
        index probe per step (a lateral ``LIMIT 1``), however many checkpoints a step has."""
        found = await self._newest(org_id, RunStepCheckpointModel.step_id, step_ids)
        return {checkpoint.step_id: checkpoint for checkpoint in found if checkpoint.step_id is not None}

    async def latest_of_activities(
        self, org_id: uuid.UUID, activity_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, StepCheckpoint]:
        """Each activity's newest checkpoint, as ``latest_of_steps`` reads a step's."""
        found = await self._newest(org_id, RunStepCheckpointModel.activity_id, activity_ids)
        return {checkpoint.activity_id: checkpoint for checkpoint in found if checkpoint.activity_id is not None}

    async def _newest(self, org_id: uuid.UUID, subject: Any, ids: Collection[uuid.UUID]) -> list[StepCheckpoint]:
        if not ids:
            return []
        wanted = (
            func.unnest(literal(list(dict.fromkeys(ids)), ARRAY(Uuid())))
            .table_valued("subject_id")
            .render_derived(name="wanted")
        )
        newest = (
            select(RunStepCheckpointModel)
            .where(RunStepCheckpointModel.org_id == org_id, subject == wanted.c.subject_id)
            .order_by(RunStepCheckpointModel.recorded_at.desc(), RunStepCheckpointModel.id.desc())
            .limit(1)
            .lateral("newest")
        )
        row = aliased(RunStepCheckpointModel, newest)
        models = list(await self._require_session().scalars(select(row).select_from(wanted).join(newest, true())))
        return await self._checkpoints(org_id, models)

    async def of_step(
        self, org_id: uuid.UUID, step_id: uuid.UUID, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[StepCheckpoint]:
        """Newest first by ``(recorded_at, id)``, the id ascending (``listStepCheckpoints``' ``x-baton-sort``); as of
        ``moment``, the checkpoints whose insert its journal position covers (a filter by ``recorded_at`` alone would
        take one a unit recorded before the position and committed after it). A past page's cursor has the form a
        current page's has."""
        session = self._require_session()
        if moment is not None:
            past = await page_as_of(
                session,
                RunStepCheckpointModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.step_id == step_id),
                page,
                org_id=org_id,
                sort_property="recorded_at",
                item=lambda model: model,
                descending=True,
            )
            then = {checkpoint.id: checkpoint for checkpoint in await self._checkpoints(org_id, list(past.items))}
            return Page([then[model.id] for model in past.items], past.next_cursor)
        order = sort("recorded_at")
        after = position(page, RunStepCheckpointModel, org_id=org_id, sort_property="recorded_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(root.org_id == org_id, root.step_id == step_id)

        spec: Specification[RunStepCheckpointModel] = Specification(apply)
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        found = {checkpoint.id: checkpoint for checkpoint in await self._checkpoints(org_id, window.items)}
        return page_of(window, lambda model: found[model.id], sort_property="recorded_at")


@repository
class SqlStatusBlocks(Repository[StatusBlockModel, tuple[uuid.UUID, uuid.UUID]], StatusRepository):
    async def add(self, block: StatusBlock) -> None:
        await self._require_session().execute(
            insert(StatusBlockModel).values(
                org_id=block.org_id,
                id=block.id,
                session_id=block.session_id,
                project_id=block.project_id,
                text_id=required_text_id(block.text, "status_blocks.text_id"),
                posted_at=block.posted_at,
            )
        )

    async def _blocks(self, org_id: uuid.UUID, statement: Select[Any]) -> list[StatusBlock]:
        return await self._of_models(org_id, list(await self._require_session().scalars(statement)))

    async def _of_models(self, org_id: uuid.UUID, models: Sequence[StatusBlockModel]) -> list[StatusBlock]:
        texts = await text_fields(self._require_session(), org_id, [model.text_id for model in models])
        return [
            StatusBlock(
                org_id=model.org_id,
                id=model.id,
                session_id=model.session_id,
                project_id=model.project_id,
                text=texts[model.text_id],
                posted_at=model.posted_at,
            )
            for model in models
        ]

    async def latest(
        self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, StatusBlock]:
        """The newest block of each session (``status_blocks_session_ix``, one index probe per session); as of
        ``moment``, the newest posted by then."""
        if not session_ids:
            return {}
        if moment is not None:
            wanted = list(dict.fromkeys(session_ids))
            past = await AsOfReader(self._require_session()).models(
                StatusBlockModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.session_id.in_(wanted)),
                first_of=lambda c: [c.session_id],
                order_by=lambda c: [c.session_id, c.posted_at.desc(), c.id.desc()],
            )
            return {block.session_id: block for block in await self._of_models(org_id, past)}
        newest = (
            select(StatusBlockModel)
            .where(StatusBlockModel.org_id == org_id, StatusBlockModel.session_id.in_(list(dict.fromkeys(session_ids))))
            .order_by(StatusBlockModel.session_id, StatusBlockModel.posted_at.desc(), StatusBlockModel.id.desc())
            .ext(distinct_on(StatusBlockModel.session_id))
        )
        return {block.session_id: block for block in await self._blocks(org_id, newest)}

    async def latest_of_projects(
        self, org_id: uuid.UUID, project_ids: Sequence[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, StatusBlock]:
        """The newest block of each project (``status_blocks_project_ix``); projects without one are left out. As
        of ``moment``, the newest posted by then."""
        if not project_ids:
            return {}
        if moment is not None:
            wanted = list(dict.fromkeys(project_ids))
            past = await AsOfReader(self._require_session()).models(
                StatusBlockModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.project_id.in_(wanted)),
                first_of=lambda c: [c.project_id],
                order_by=lambda c: [c.project_id, c.posted_at.desc(), c.id.desc()],
            )
            return {
                block.project_id: block for block in await self._of_models(org_id, past) if block.project_id is not None
            }
        newest = (
            select(StatusBlockModel)
            .where(StatusBlockModel.org_id == org_id, StatusBlockModel.project_id.in_(list(dict.fromkeys(project_ids))))
            .order_by(StatusBlockModel.project_id, StatusBlockModel.posted_at.desc(), StatusBlockModel.id.desc())
            .ext(distinct_on(StatusBlockModel.project_id))
        )
        return {block.project_id: block for block in await self._blocks(org_id, newest) if block.project_id is not None}


@repository
class SqlSessionLog(Repository[SessionLogLineModel, tuple[uuid.UUID, uuid.UUID]], SessionLogRepository):
    async def add(self, line: SessionLogLine) -> None:
        await self._require_session().execute(
            insert(SessionLogLineModel).values(
                org_id=line.org_id,
                id=line.id,
                project_id=line.project_id,
                session_id=line.session_id,
                member_id=line.member_id,
                device_id=line.device_id,
                agent_id=line.agent_id,
                branch=line.branch,
                outcome_text_id=required_text_id(line.outcome, "session_log_lines.outcome_text_id"),
                commits=list(line.commits),
                at=line.at,
                imported=line.imported,
                **_place_values(line.place),
            )
        )

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        project_id: uuid.UUID | None = None,
        member_id: uuid.UUID | None = None,
        since: dt.datetime | None = None,
        until: dt.datetime | None = None,
        moment: Moment | None = None,
    ) -> Page[SessionLogLine]:
        """Newest first by ``(at, id)`` (``session_log_lines_project_ix`` for a project); as of ``moment``, the lines
        written by then, with cursors of the same form."""

        def criteria(root: Any) -> list[Any]:
            found: list[Any] = [root.org_id == org_id]
            if project_id is not None:
                found.append(root.project_id == project_id)
            if member_id is not None:
                found.append(root.member_id == member_id)
            if since is not None:
                found.append(root.at >= since)
            if until is not None:
                found.append(root.at < until)
            return found

        if moment is not None:
            rows, cursor = await keyset_as_of(
                self._require_session(),
                SessionLogLineModel,
                moment,
                lambda t: and_(*criteria(t.c)),
                page,
                org_id=org_id,
                keys=[AsOfKey("at", descending=True)],
            )
            return Page(await self._lines(org_id, rows), cursor)
        order = sort("at")
        after = position(page, SessionLogLineModel, org_id=org_id, sort_property="at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(*criteria(root))

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        lines = {line.id: line for line in await self._lines(org_id, window.items)}
        return page_of(window, lambda model: lines[model.id], sort_property="at")

    async def _lines(self, org_id: uuid.UUID, models: Sequence[SessionLogLineModel]) -> list[SessionLogLine]:
        texts = await text_fields(self._require_session(), org_id, [model.outcome_text_id for model in models])
        return [
            SessionLogLine(
                org_id=model.org_id,
                id=model.id,
                project_id=model.project_id,
                outcome=texts[model.outcome_text_id],
                at=model.at,
                session_id=model.session_id,
                member_id=model.member_id,
                device_id=model.device_id,
                agent_id=model.agent_id,
                branch=model.branch,
                commits=tuple(model.commits),
                imported=model.imported,
                place=_place(model),
            )
            for model in models
        ]


_NOTICE_ID = literal_column(
    "encode(set_bit(set_bit(overlay(uuid_send(gen_random_uuid()) placing "
    "substring(int8send((extract(epoch FROM clock_timestamp()) * 1000)::bigint) FROM 3) FROM 1 FOR 6), 52, 1), 53, 1), "
    "'hex')::uuid",
    Uuid,
)
"""A version 7 id per row of an INSERT ... SELECT, as the revisions' backfills make them: the time in milliseconds,
then random bits."""

_TEXT_KEYS = frozenset({"summary", "ref"})


def _facts(payload: dict[str, Any]) -> dict[str, str] | None:
    """What a notice keeps besides its summary and ref: the ids of one that keeps ids (D812), else nothing."""
    facts = {key: value for key, value in payload.items() if key not in _TEXT_KEYS}
    return facts or None


@repository
class SqlNotices(Repository[SessionNoticeModel, tuple[uuid.UUID, uuid.UUID]], NoticeQueue):
    """Session notices: delivered once, oldest first; kept 7 days after for the cleanup. A notice that names people
    keeps their ids, and its text is rendered when it is taken (D812)."""

    async def add(self, notice: Notice) -> None:
        payload: dict[str, Any] = {"ref": notice.ref}
        payload.update(notice.facts if notice.facts is not None else {"summary": notice.summary})
        await self._require_session().execute(
            insert(SessionNoticeModel).values(
                org_id=notice.org_id,
                id=notice.id,
                session_id=notice.session_id,
                kind=notice.kind,
                payload=payload,
                created_at=notice.created_at,
            )
        )

    @staticmethod
    def _on_place(
        org_id: uuid.UUID, project_id: uuid.UUID, source_id: uuid.UUID, besides_member: uuid.UUID
    ) -> list[Any]:
        """Live sessions of the project on the source whose member is another than ``besides_member``
        (``sessions_live_project_ix``); a session with no member, whose ``member_id <> …`` is null, never matches."""
        return [
            SessionModel.org_id == org_id,
            SessionModel.project_id == project_id,
            SessionModel.state.in_(list(LIVE)),
            SessionModel.source_id == source_id,
            SessionModel.member_id != besides_member,
        ]

    async def live_branches(
        self, org_id: uuid.UUID, project_id: uuid.UUID, source_id: uuid.UUID, *, besides_member: uuid.UUID
    ) -> frozenset[str]:
        rows = await self._require_session().scalars(
            select(SessionModel.branch).distinct().where(*self._on_place(org_id, project_id, source_id, besides_member))
        )
        return frozenset(branch for branch in rows if branch is not None)

    async def add_overlaps(
        self,
        org_id: uuid.UUID,
        *,
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        besides_member: uuid.UUID,
        branches: Collection[str] | None,
        facts: Mapping[str, str],
        ref: str,
    ) -> int:
        """One INSERT ... SELECT over the place's live sessions, never one statement per session; ``created_at`` is
        the database's time."""
        criteria = self._on_place(org_id, project_id, source_id, besides_member)
        if branches is not None:
            criteria.append(or_(SessionModel.branch.is_(None), SessionModel.branch.in_(sorted(branches))))
        payload = cast(literal({**facts, "ref": ref}, JSONB), JSONB)
        rows = select(SessionModel.org_id, _NOTICE_ID, SessionModel.id, literal("claim_overlap"), payload).where(
            *criteria
        )
        written = await self._require_session().execute(
            insert(SessionNoticeModel).from_select(["org_id", "id", "session_id", "kind", "payload"], rows)
        )
        return int(getattr(written, "rowcount", 0) or 0)

    async def pending(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int:
        """The session's undelivered notices, counted without taking them."""
        return int(
            await self._require_session().scalar(
                select(func.count()).where(
                    SessionNoticeModel.org_id == org_id,
                    SessionNoticeModel.session_id == session_id,
                    SessionNoticeModel.delivered_at.is_(None),
                )
            )
            or 0
        )

    async def take(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int) -> list[Notice]:
        """Mark the session's undelivered notices delivered and return them, oldest first; concurrent takers skip
        each other's rows, so each notice is delivered once."""
        session = self._require_session()
        pending = (
            select(SessionNoticeModel.id)
            .where(
                SessionNoticeModel.org_id == org_id,
                SessionNoticeModel.session_id == session_id,
                SessionNoticeModel.delivered_at.is_(None),
            )
            .order_by(SessionNoticeModel.created_at, SessionNoticeModel.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        taken = list(
            await session.scalars(
                update(SessionNoticeModel)
                .where(SessionNoticeModel.org_id == org_id, SessionNoticeModel.id.in_(pending))
                .values(delivered_at=func.now())
                .returning(SessionNoticeModel)
                .execution_options(synchronize_session=False)
            )
        )
        taken.sort(key=lambda row: (row.created_at, row.id))
        return [
            Notice(
                org_id=row.org_id,
                id=row.id,
                session_id=row.session_id,
                kind=row.kind,
                summary=row.payload.get("summary", ""),
                created_at=row.created_at,
                ref=row.payload.get("ref"),
                facts=_facts(row.payload),
            )
            for row in taken
        ]


@repository
class SqlClientEvents(Repository[ClientEventModel, tuple[uuid.UUID, uuid.UUID, int]], ClientEventLog):
    async def seen(
        self, org_id: uuid.UUID, session_id: uuid.UUID, client_seq: int, kind: str, *, replayed: bool = False
    ) -> bool:
        """Record a client sequence, marked when an outage replay brought it (``client_events.replayed``); False when
        it was recorded before (replays are idempotent)."""
        wrote = await insert_if_absent(
            self._require_session(),
            cast_table(ClientEventModel),
            {"org_id": org_id, "session_id": session_id, "client_seq": client_seq, "kind": kind, "replayed": replayed},
            key=("org_id", "session_id", "client_seq"),
        )
        return wrote

    async def received_before(self, org_id: uuid.UUID, session_id: uuid.UUID, client_seq: int) -> dt.datetime | None:
        """When the session's latest live event with a lower client sequence reached baton, or None (one backward
        read of the primary key, past the events a replay brought)."""
        return await self._require_session().scalar(
            select(ClientEventModel.received_at)
            .where(
                ClientEventModel.org_id == org_id,
                ClientEventModel.session_id == session_id,
                ClientEventModel.client_seq < client_seq,
                ClientEventModel.replayed.is_(False),
            )
            .order_by(ClientEventModel.client_seq.desc())
            .limit(1)
        )


def cast_table(model: type[Any]) -> Table:
    table_ = model.__table__
    if not isinstance(table_, Table):
        raise TypeError(f"{model.__name__} is not mapped to a table")
    return table_
