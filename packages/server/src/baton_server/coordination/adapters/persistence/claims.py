"""Claims and their patterns on PostgreSQL (claims.md, data-model.md "Coordination"), as a pyfly ``@repository``.

:class:`ClaimRepository` implements ``ClaimScopes``, ``ClaimReader``, ``ClaimHistory`` and ``ClaimCounts``.
``open`` takes every scope lock of the command in one statement, in ascending key order, and reads the decision time
right after (shared.persistence.locks); each :class:`LockedClaimScope` it returns reads the scope's candidates and
writes its claims through the repository's methods, so every statement runs in the command's unit, after its scope
locks. A claim row changes only through :meth:`ClaimRepository.write_claim`, conditional on the version it was read
with: the one write path of ``claims`` (patterns are added, never rewritten, and the ``live`` flag follows the state
by trigger).

Rows map to the domain with pyfly's ``Mapper``. A claim is loaded with what its liveness needs: the holder session's
lease end and state, and a carrying handoff's expiry, read from tables other contexts write (through Core table
clauses, never their models).

As of a past moment (ADR 0036) a claim is read through ``AsOfReader`` from ``claims`` and ``claim_patterns`` and their
history, with its liveness inputs as they stood then: the holder session's state and the carrying handoff's expiry
from ``sessions`` and ``handoffs`` and their history. A session's ``lease_end`` changes no version (data-model.md, the
excluded columns), so the lease end read is the one the session's version valid at the moment ended with; the
session's state, which decides whether a session-bound claim is live, is exact.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data import Mapper
from pyfly.data.relational.sqlalchemy import Repository, Specification
from pyfly.kernel import ConcurrencyException
from sqlalchemy import (
    ARRAY,
    DateTime,
    Select,
    Text,
    Uuid,
    and_,
    any_,
    bindparam,
    case,
    column,
    func,
    insert,
    literal,
    literal_column,
    or_,
    select,
    table,
    text,
    update,
)
from sqlalchemy.sql.elements import ColumnElement

from baton_protocol.paths import Pattern, ancestor_keys
from baton_server.coordination.adapters.persistence.models import ClaimModel, ClaimPatternModel
from baton_server.coordination.application.ports import (
    ClaimCounts,
    ClaimFilter,
    ClaimHistory,
    ClaimReader,
    ClaimScope,
    ClaimScopes,
)
from baton_server.coordination.domain.claims import (
    Claim,
    ClaimEnforcement,
    ClaimPattern,
    ClaimState,
    Holder,
    LeaseClass,
    Mode,
    ResourceKind,
)
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.persistence.locks import lock_park, lock_scopes
from baton_server.shared.persistence.pages import bound, page_of, position, sort
from baton_server.shared.persistence.positions import AsOfReader, Moment, page_as_of
from baton_server.shared.persistence.records import text_id

LIVE_STATES = (ClaimState.GRANTED.value, ClaimState.WAITING.value)
_DELETE_ENDED = text(
    "DELETE FROM baton.claims WHERE org_id = :org_id AND id = ANY (ARRAY("
    "SELECT c.id FROM baton.claims c WHERE c.org_id = :org_id AND c.state NOT IN ('granted', 'waiting') "
    "AND c.ended_at < :cutoff ORDER BY c.ended_at, c.id LIMIT :limit FOR UPDATE SKIP LOCKED))"
)
"""One batch of the 30-day cleanup of ended claims (see ``ClaimRepository.delete_ended``)."""
STALE_SESSION_STATES = ("stale", "ended")
SWEEP_LIMIT = 500

# Read-only clauses for the tables a claim's liveness reads; execution and handoffs own and write them.
_sessions = table("sessions", column("org_id"), column("id"), column("lease_end"), column("state"), schema="baton")
_handoffs = table("handoffs", column("org_id"), column("id"), column("expires_at"), schema="baton")
_SESSION_COLUMNS = (("org_id", Uuid()), ("id", Uuid()), ("lease_end", DateTime(timezone=True)), ("state", Text()))
_HANDOFF_COLUMNS = (("org_id", Uuid()), ("id", Uuid()), ("expires_at", DateTime(timezone=True)))
"""The columns of ``sessions`` and ``handoffs`` a claim's liveness reads as of a moment."""
_texts = table(
    "texts",
    column("org_id"),
    column("id"),
    column("body"),
    column("author_member_id"),
    column("commitment"),
    schema="baton",
)


def _pattern(row: ClaimPatternModel) -> ClaimPattern:
    return ClaimPattern(
        Pattern(pattern=row.pattern, key=tuple(row.pattern_key.split("/")), is_literal=row.is_literal),
        exempt_exact=row.exempt_exact,
    )


def _branch(row: ClaimModel) -> Pattern | None:
    if row.branch_key == "**":
        return None
    return Pattern(pattern=row.branch_scope, key=tuple(row.branch_key.split("/")), is_literal="*" not in row.branch_key)


_mapper = Mapper()
_mapper.register_projection(
    ClaimModel,
    Claim,
    transforms={
        "kind": lambda row: ResourceKind(row.kind),
        "lease_class": lambda row: LeaseClass(row.lease_class),
        "holder": lambda row: Holder(
            session_id=row.holder_session_id,
            member_id=row.holder_member_id,
            service_account_id=row.holder_service_account_id,
            lane_id=row.holder_lane_id,
        ),
        "mode": lambda row: Mode(row.mode),
        "state": lambda row: ClaimState(row.state),
        "enforcement": lambda row: ClaimEnforcement(row.enforcement),
        "partition": lambda row: tuple((str(key), str(value)) for key, value in row.partition or ()),
        "branch_scope": _branch,
        "patterns": lambda row: (),
        "reason": lambda row: None,
        "fencing_token": lambda row: int(row.fencing_token) if row.fencing_token is not None else None,
        "session_lease_end": lambda row: None,
        "session_live": lambda row: True,
        "carried_until": lambda row: None,
        "changed": lambda row: False,
    },
)


def _row_values(claim: Claim) -> dict[str, Any]:
    """The stored columns of ``claim`` (scope_key, patterns and the version are written by the caller)."""
    return {
        "org_id": claim.org_id,
        "id": claim.id,
        "kind": claim.kind.value,
        "scope": claim.scope,
        "project_id": claim.project_id,
        "lease_class": claim.lease_class.value,
        "holder_session_id": claim.holder.session_id,
        "holder_member_id": claim.holder.member_id,
        "holder_service_account_id": claim.holder.service_account_id,
        "holder_lane_id": claim.holder.lane_id,
        "mode": claim.mode.value,
        "state": claim.state.value,
        "source_id": claim.source_id,
        "branch_scope": claim.branch_scope.pattern if claim.branch_scope is not None else "**",
        "branch_key": claim.branch_scope.pattern_key if claim.branch_scope is not None else "**",
        "doc_uri": claim.doc_uri,
        "part_scheme": claim.part_scheme,
        "part_value": claim.part_value,
        "part_label": claim.part_label,
        "dataset_namespace": claim.dataset_namespace,
        "dataset_name": claim.dataset_name,
        "partition": [list(pair) for pair in claim.partition] if claim.partition else None,
        "enforcement": claim.enforcement.value,
        "named_key": claim.named_key,
        "item_id": claim.item_id,
        "activity_id": claim.activity_id,
        "auto": claim.auto,
        "created_via": claim.created_via,
        "fencing_token": claim.fencing_token,
        "requested_at": claim.requested_at,
        "queued_at": claim.queued_at,
        "wait_until": claim.wait_until,
        "granted_at": claim.granted_at,
        "hold_until": claim.hold_until,
        "lease_end": claim.lease_end,
        "linked_branch": claim.linked_branch,
        "carried_by_handoff_id": claim.carried_by_handoff_id,
        "ended_at": claim.ended_at,
        "ended_reason": claim.ended_reason,
        "predecessor_claim_id": claim.predecessor_claim_id,
        "successor_claim_id": claim.successor_claim_id,
        "reason_text_id": text_id(claim.reason, "claims.reason_text_id"),
        "parked_from_handoff_id": claim.parked_from_handoff_id,
    }


def _pattern_rows(claim: Claim, start: int) -> list[dict[str, Any]]:
    return [
        {
            "org_id": claim.org_id,
            "claim_id": claim.id,
            "ord": ord_,
            "source_id": claim.source_id,
            "pattern": pattern.text,
            "pattern_key": pattern.pattern.pattern_key,
            "prefix_key": pattern.pattern.prefix_key,
            "is_literal": pattern.pattern.is_literal,
            "exempt_exact": pattern.exempt_exact,
        }
        for ord_, pattern in enumerate(claim.patterns)
        if ord_ >= start
    ]


def _effective_end(decided: ColumnElement[Any] | None = None) -> ColumnElement[Any]:
    """claims.md "Leases and effective expiry", in SQL (the claim joined to its session and carrying handoff)."""
    return case(
        (ClaimModel.carried_by_handoff_id.is_not(None), _handoffs.c.expires_at),
        (ClaimModel.lease_class.in_(("member", "parked")), ClaimModel.lease_end),
        else_=func.least(_sessions.c.lease_end, ClaimModel.hold_until),
    )


def _with_liveness(statement: Select[*tuple[Any, ...]]) -> Select[*tuple[Any, ...]]:
    return statement.outerjoin(
        _sessions, and_(_sessions.c.org_id == ClaimModel.org_id, _sessions.c.id == ClaimModel.holder_session_id)
    ).outerjoin(
        _handoffs, and_(_handoffs.c.org_id == ClaimModel.org_id, _handoffs.c.id == ClaimModel.carried_by_handoff_id)
    )


def _loaded() -> Select[*tuple[Any, ...]]:
    """A claim with its liveness inputs and its reason (the stored text; empty once erased)."""
    return _with_liveness(
        select(
            ClaimModel,
            _sessions.c.lease_end.label("session_lease_end"),
            _sessions.c.state.label("session_state"),
            _handoffs.c.expires_at.label("carried_until"),
            _texts.c.body.label("reason_body"),
            _texts.c.author_member_id.label("reason_author"),
            _texts.c.commitment.label("reason_commitment"),
        )
    ).outerjoin(_texts, and_(_texts.c.org_id == ClaimModel.org_id, _texts.c.id == ClaimModel.reason_text_id))


def _listed(columns: Any, org_id: uuid.UUID, claim_filter: ClaimFilter) -> list[ColumnElement[bool]]:
    """``ClaimReader.list``'s filters over ``columns``: the model's attributes for the present, a table's columns
    (``t.c``) for the past."""
    criteria: list[ColumnElement[bool]] = [columns.org_id == org_id]
    if claim_filter.states:
        criteria.append(columns.state.in_([state.value for state in claim_filter.states]))
    for name, value in (
        ("project_id", claim_filter.project_id),
        ("holder_session_id", claim_filter.session_id),
        ("holder_member_id", claim_filter.member_id),
        ("source_id", claim_filter.source_id),
    ):
        if value is not None:
            criteria.append(getattr(columns, name) == value)
    if claim_filter.kind is not None:
        criteria.append(columns.kind == claim_filter.kind.value)
    if claim_filter.item_ids:
        criteria.append(columns.item_id.in_(list(claim_filter.item_ids)))
    return criteria


def held_statement(org_id: uuid.UUID, member_ids: Sequence[uuid.UUID]) -> Select[uuid.UUID | None, int]:
    """Granted claims per holder member, every lease class (``claims_member_live_ix``: the member is set on every
    claim but a service account's): their sessions' and connector claims, their item locks, their parked claims."""
    return (
        select(ClaimModel.holder_member_id, func.count())
        .where(
            ClaimModel.org_id == org_id,
            ClaimModel.holder_member_id.in_(list(member_ids)),
            ClaimModel.state == literal_column(f"'{ClaimState.GRANTED.value}'"),
        )
        .group_by(ClaimModel.holder_member_id)
    )


def _range_under(prefix: str) -> ColumnElement[bool]:
    """Pattern prefixes strictly below ``prefix`` (``'' `` covers every prefix)."""
    if prefix == "":
        return ClaimPatternModel.prefix_key > ""
    return and_(ClaimPatternModel.prefix_key >= prefix + "/", ClaimPatternModel.prefix_key < prefix + "0")


@repository
class ClaimRepository(
    Repository[ClaimModel, tuple[uuid.UUID, uuid.UUID]], ClaimScopes, ClaimReader, ClaimHistory, ClaimCounts
):
    """``ClaimScopes``, ``ClaimReader``, ``ClaimHistory`` and ``ClaimCounts`` on ``claims`` and ``claim_patterns``.
    The reads ``ClaimHistory`` shares with ``ClaimReader`` take ``moment``: None reads the present."""

    # -- mapping ---------------------------------------------------------------------------------------------------
    async def _claims(self, rows: Sequence[Any]) -> list[Claim]:
        """Claims of ``rows`` (from :func:`_loaded`), each with its patterns and liveness inputs."""
        if not rows:
            return []
        models = [row[0] for row in rows]
        patterns: dict[uuid.UUID, list[ClaimPattern]] = {model.id: [] for model in models}
        path_ids = [model.id for model in models if model.kind == ResourceKind.PATH.value]
        if path_ids:
            found = await self._require_session().scalars(
                select(ClaimPatternModel)
                .where(ClaimPatternModel.org_id == models[0].org_id, ClaimPatternModel.claim_id.in_(path_ids))
                .order_by(ClaimPatternModel.claim_id, ClaimPatternModel.ord)
            )
            for pattern in found:
                patterns[pattern.claim_id].append(_pattern(pattern))
        claims = []
        for row in rows:
            claim = _mapper.project(row[0], Claim)
            claim.patterns = tuple(patterns[claim.id])
            claim.session_lease_end = row.session_lease_end
            claim.session_live = row.session_state is None or row.session_state not in STALE_SESSION_STATES
            claim.session_state = row.session_state
            claim.carried_until = row.carried_until
            if row[0].reason_text_id is not None:
                claim.reason = TextField(
                    "reason",
                    row.reason_body or "",
                    row.reason_author,
                    text_id=row[0].reason_text_id,
                    commitment=bytes(row.reason_commitment) if row.reason_commitment is not None else None,
                )
            claims.append(claim)
        return claims

    async def _claims_as_of(self, org_id: uuid.UUID, models: Sequence[ClaimModel], moment: Moment) -> list[Claim]:
        """Claims of past rows (``AsOfReader``), each with its patterns, its holder session's state and lease end and
        its carrying handoff's expiry as of ``moment``, and its reason (texts keep no versions)."""
        if not models:
            return []
        reader = AsOfReader(self._require_session())
        patterns: dict[uuid.UUID, list[ClaimPattern]] = {model.id: [] for model in models}
        path_ids = [model.id for model in models if model.kind == ResourceKind.PATH.value]
        if path_ids:
            for row in await reader.models(
                ClaimPatternModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.claim_id.in_(path_ids)),
                order_by=lambda c: [c.claim_id, c.ord],
            ):
                patterns[row.claim_id].append(_pattern(row))
        session_ids = sorted({model.holder_session_id for model in models if model.holder_session_id is not None})
        handoff_ids = sorted({m.carried_by_handoff_id for m in models if m.carried_by_handoff_id is not None})
        sessions = await self._rows_as_of("sessions", _SESSION_COLUMNS, org_id, session_ids, moment)
        handoffs = await self._rows_as_of("handoffs", _HANDOFF_COLUMNS, org_id, handoff_ids, moment)
        reasons = {model.reason_text_id for model in models if model.reason_text_id is not None}
        texts: dict[uuid.UUID, Any] = {}
        if reasons:
            for row in await self._require_session().execute(
                select(_texts).where(_texts.c.org_id == org_id, _texts.c.id.in_(sorted(reasons)))
            ):
                texts[row.id] = row
        claims = []
        for model in models:
            claim = _mapper.project(model, Claim)
            claim.patterns = tuple(patterns[claim.id])
            session = sessions.get(model.holder_session_id) if model.holder_session_id is not None else None
            claim.session_lease_end = session.lease_end if session is not None else None
            claim.session_state = session.state if session is not None else None
            claim.session_live = session is None or session.state not in STALE_SESSION_STATES
            handoff = handoffs.get(model.carried_by_handoff_id) if model.carried_by_handoff_id is not None else None
            claim.carried_until = handoff.expires_at if handoff is not None else None
            if model.reason_text_id is not None:
                stored = texts.get(model.reason_text_id)
                claim.reason = TextField(
                    "reason",
                    (stored.body if stored is not None else None) or "",
                    stored.author_member_id if stored is not None else None,
                    text_id=model.reason_text_id,
                    commitment=bytes(stored.commitment) if stored is not None and stored.commitment else None,
                )
            claims.append(claim)
        return claims

    async def _rows_as_of(
        self,
        name: str,
        columns: tuple[tuple[str, Any], ...],
        org_id: uuid.UUID,
        ids: Sequence[uuid.UUID],
        moment: Moment,
    ) -> dict[uuid.UUID, Any]:
        """Rows of another context's tracked table as of ``moment``, by id (its history's point index)."""
        if not ids:
            return {}
        past = AsOfReader(self._require_session()).union_of(
            name, columns, moment, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(list(ids)))
        )
        return {row.id: row for row in await self._require_session().execute(past)}

    # -- ClaimScopes -----------------------------------------------------------------------------------------------
    async def open(self, org_id: uuid.UUID, scopes: Sequence[str]) -> Mapping[str, ClaimScope]:
        locked = await lock_scopes(self._require_session(), org_id, scopes)
        return {
            scope: LockedClaimScope(self, org_id, scope, key, locked.decided_at) for scope, key in locked.keys.items()
        }

    async def delete_ended(self, org_id: uuid.UUID, *, cutoff: dt.datetime, limit: int) -> int:
        """One batch of at most ``limit`` terminal claims ended before ``cutoff``, oldest first (``claims_ended_ix``),
        their patterns going with them by cascade; rows another cleanup holds are skipped. The deletes are tracked
        changes: the caller's unit journals ``retention.state_removed`` and ends with its position.

        The batch is taken once, as an array: as an ``IN`` subquery the planner may rescan it for each claim it
        deletes, and each rescan skips the rows the statement already deleted and reaches further, past ``limit``."""
        if limit < 1:
            return 0
        result = await self._require_session().execute(
            _DELETE_ENDED, {"org_id": org_id, "cutoff": cutoff, "limit": limit}
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def lock_park(self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID) -> None:
        """The park key of (member, project), before any scope lock (claims.md P10 and P16 step 1)."""
        await lock_park(self._require_session(), org_id, member_id, project_id)

    async def find_scope_candidates(self, org_id: uuid.UUID, scope_key: int, request: Claim | None) -> list[Claim]:
        """Granted and waiting claims of the scope that could matter to ``request`` (``claims_scope_live_ix``; for a
        path request, through ``claim_patterns_candidates_ix``: every ancestor prefix of its patterns and the range
        under each), or every one of the scope when ``request`` is None."""
        statement = _loaded().where(
            ClaimModel.org_id == org_id, ClaimModel.scope_key == scope_key, ClaimModel.state.in_(LIVE_STATES)
        )
        if request is not None and request.kind is ResourceKind.PATH and request.patterns:
            prefixes = {pattern.pattern.prefix_key for pattern in request.patterns}
            ancestors = sorted(
                {key for prefix in prefixes for key in ancestor_keys(tuple(prefix.split("/")) if prefix else ())}
            )
            matching = (
                select(ClaimPatternModel.claim_id)
                .where(
                    ClaimPatternModel.org_id == org_id,
                    ClaimPatternModel.source_id == request.source_id,
                    ClaimPatternModel.live,
                    or_(
                        ClaimPatternModel.prefix_key.in_(ancestors),
                        *(_range_under(prefix) for prefix in sorted(prefixes)),
                    ),
                )
                .distinct()
            )
            statement = statement.where(ClaimModel.id.in_(matching))
        rows = (await self._require_session().execute(statement.order_by(ClaimModel.queued_at, ClaimModel.id))).all()
        return await self._claims(rows)

    async def insert_claim(self, scope_key: int, claim: Claim) -> None:
        """Insert ``claim`` and its patterns (the patterns' ``live`` flag is set from the claim's state by trigger)."""
        session = self._require_session()
        await session.execute(
            insert(ClaimModel).values(**_row_values(claim), scope_key=scope_key, version=claim.version)
        )
        if claim.patterns:
            await session.execute(insert(ClaimPatternModel), _pattern_rows(claim, 0))

    async def write_claim(self, claim: Claim, stored_patterns: int) -> None:
        """Write ``claim`` over the row read at ``claim.version``; add the patterns past ``stored_patterns``."""
        session = self._require_session()
        values = _row_values(claim)
        for key in ("org_id", "id", "kind", "scope"):
            values.pop(key)
        result = await session.execute(
            update(ClaimModel)
            .where(ClaimModel.org_id == claim.org_id, ClaimModel.id == claim.id, ClaimModel.version == claim.version)
            .values(**values, version=ClaimModel.version + 1)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise ConcurrencyException(
                "The claim changed since it was read", code="conflict", context={"claim": str(claim.id)}
            )
        claim.version += 1
        if len(claim.patterns) > stored_patterns:
            await session.execute(insert(ClaimPatternModel), _pattern_rows(claim, stored_patterns))

    async def draw_fencing_token(self) -> int:
        """``nextval('fencing_token_seq')``: one global, strictly growing sequence."""
        return int(
            (await self._require_session().execute(select(func.nextval("baton.fencing_token_seq")))).scalar_one()
        )

    # -- ClaimReader -----------------------------------------------------------------------------------------------
    async def get(self, org_id: uuid.UUID, claim_id: uuid.UUID, *, moment: Moment | None = None) -> Claim | None:
        """The claim; as of ``moment``, the version valid then (None when it did not exist then)."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                ClaimModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == claim_id)
            )
            found = await self._claims_as_of(org_id, [past] if past is not None else [], moment)
            return found[0] if found else None
        rows = (
            await self._require_session().execute(
                _loaded().where(ClaimModel.org_id == org_id, ClaimModel.id == claim_id)
            )
        ).all()
        claims = await self._claims(rows)
        return claims[0] if claims else None

    async def many(
        self, org_id: uuid.UUID, claim_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, Claim]:
        """Claims by id in any state, in one read with what ``get`` loads with them; unknown ids are absent. As of
        ``moment``, the versions valid then, with what ``get`` loads as of it; claims that did not exist are absent."""
        wanted = list(dict.fromkeys(claim_ids))
        if moment is None:
            return await self._by_ids(org_id, wanted)
        if not wanted:
            return {}
        past = await AsOfReader(self._require_session()).models(
            ClaimModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(wanted))
        )
        return {claim.id: claim for claim in await self._claims_as_of(org_id, past, moment)}

    async def check_candidates(
        self, org_id: uuid.UUID, source_id: uuid.UUID, prefix_keys: Sequence[str]
    ) -> list[Claim]:
        """P2's one query: live granted claims of the source whose pattern prefix key is one of ``prefix_keys``."""
        if not prefix_keys:
            return []
        matching = select(ClaimPatternModel.claim_id).where(
            ClaimPatternModel.org_id == org_id,
            ClaimPatternModel.source_id == source_id,
            ClaimPatternModel.live,
            # one array bind for up to 10,000 ancestor keys (claim_patterns_candidates_ix)
            ClaimPatternModel.prefix_key == any_(bindparam("prefixes", sorted(set(prefix_keys)), type_=ARRAY(Text))),
        )
        statement = _loaded().where(
            ClaimModel.org_id == org_id,
            ClaimModel.state == ClaimState.GRANTED.value,
            ClaimModel.id.in_(matching),
            _effective_end() > func.now(),
        )
        rows = (await self._require_session().execute(statement)).all()
        return await self._claims(rows)

    async def list(
        self, org_id: uuid.UUID, claim_filter: ClaimFilter, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[Claim]:
        """Newest first by ``(requested_at, id)``; as of ``moment``, the versions valid then, in the same order and
        with cursors of the same form (the history's project index when the filter names the project)."""
        if moment is not None:
            past = await page_as_of(
                self._require_session(),
                ClaimModel,
                moment,
                lambda t: and_(*_listed(t.c, org_id, claim_filter)),
                page,
                org_id=org_id,
                sort_property="requested_at",
                item=lambda row: row,
                descending=True,
            )
            return Page(await self._claims_as_of(org_id, list(past.items), moment), past.next_cursor)
        order = sort("requested_at")
        after = position(page, ClaimModel, org_id=org_id, sort_property="requested_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(*_listed(root, org_id, claim_filter))

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        loaded = await self._by_ids(org_id, [model.id for model in window.items])
        return page_of(window, lambda model: loaded[model.id], sort_property="requested_at")

    async def _by_ids(self, org_id: uuid.UUID, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Claim]:
        if not ids:
            return {}
        rows = (
            await self._require_session().execute(_loaded().where(ClaimModel.org_id == org_id, ClaimModel.id.in_(ids)))
        ).all()
        return {claim.id: claim for claim in await self._claims(rows)}

    async def scopes_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[str]:
        """Scopes of the session's granted (not carried) and waiting claims (``claims_session_live_ix``)."""
        rows = await self._require_session().scalars(
            select(ClaimModel.scope)
            .where(
                ClaimModel.org_id == org_id,
                ClaimModel.holder_session_id == session_id,
                ClaimModel.state.in_(LIVE_STATES),
                or_(ClaimModel.state == ClaimState.WAITING.value, ClaimModel.carried_by_handoff_id.is_(None)),
            )
            .distinct()
            .order_by(ClaimModel.scope)
        )
        return list(rows)

    async def queue(self, org_id: uuid.UUID, claim: Claim, *, moment: Moment | None = None) -> list[Claim]:
        """Waiting claims of the claim's scope, in queue order (``claims_scope_live_ix``; as of ``moment``, also
        ``claims_history_scope_ix``)."""
        if moment is not None:
            key = _scope_key(org_id, claim.scope)
            return await self._waiting_as_of(org_id, moment, lambda t: t.c.scope_key == key)
        statement = _loaded().where(
            ClaimModel.org_id == org_id,
            ClaimModel.scope_key == _scope_key(org_id, claim.scope),
            ClaimModel.state == ClaimState.WAITING.value,
        )
        rows = (await self._require_session().execute(statement.order_by(ClaimModel.queued_at, ClaimModel.id))).all()
        return await self._claims(rows)

    async def due_scopes(self, org_id: uuid.UUID, limit: int) -> list[str]:
        """The sweeper's queries of P7, each through the partial index of its due column, ``FOR UPDATE SKIP
        LOCKED`` so replicas sweep different rows; the scopes of the due rows, in order."""
        session = self._require_session()
        now = func.now()
        sweeps: list[Select[Any]] = [
            select(ClaimModel.scope)
            .join(
                _sessions, and_(_sessions.c.org_id == ClaimModel.org_id, _sessions.c.id == ClaimModel.holder_session_id)
            )
            .where(
                _sessions.c.org_id == org_id,
                _sessions.c.state != "ended",
                _sessions.c.lease_end <= now,
                ClaimModel.state == ClaimState.GRANTED.value,
                ClaimModel.carried_by_handoff_id.is_(None),
            )
            .with_for_update(of=ClaimModel, skip_locked=True)
            .limit(limit),
            select(ClaimModel.scope)
            .where(
                ClaimModel.org_id == org_id,
                ClaimModel.state == ClaimState.GRANTED.value,
                ClaimModel.lease_class == "session",
                ClaimModel.hold_until <= now,
            )
            .order_by(ClaimModel.hold_until)
            .with_for_update(skip_locked=True)
            .limit(limit),
            select(ClaimModel.scope)
            .where(
                ClaimModel.org_id == org_id,
                ClaimModel.state == ClaimState.GRANTED.value,
                ClaimModel.lease_class == "member",
                ClaimModel.lease_end <= now,
            )
            .order_by(ClaimModel.lease_end)
            .with_for_update(skip_locked=True)
            .limit(limit),
            select(ClaimModel.scope)
            .where(
                ClaimModel.org_id == org_id,
                ClaimModel.state == ClaimState.GRANTED.value,
                ClaimModel.lease_class == "parked",
                ClaimModel.lease_end <= now,
            )
            .order_by(ClaimModel.lease_end)
            .with_for_update(skip_locked=True)
            .limit(limit),
            select(ClaimModel.scope)
            .where(
                ClaimModel.org_id == org_id, ClaimModel.state == ClaimState.WAITING.value, ClaimModel.wait_until <= now
            )
            .order_by(ClaimModel.wait_until)
            .with_for_update(skip_locked=True)
            .limit(limit),
            select(ClaimModel.scope)
            .join(
                _handoffs,
                and_(_handoffs.c.org_id == ClaimModel.org_id, _handoffs.c.id == ClaimModel.carried_by_handoff_id),
            )
            .where(
                ClaimModel.org_id == org_id,
                ClaimModel.carried_by_handoff_id.is_not(None),
                ClaimModel.state == ClaimState.GRANTED.value,
                _handoffs.c.expires_at <= now,
            )
            .with_for_update(of=ClaimModel, skip_locked=True)
            .limit(limit),
        ]
        scopes: list[str] = []
        for sweep in sweeps:
            for scope in await session.scalars(sweep):
                if scope not in scopes:
                    scopes.append(scope)
        return scopes[:limit]

    async def parked_of(self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID) -> list[Claim]:
        """Granted parked claims of the member in the project, no row lock (P16 step 2,
        ``claims_parked_member_ix``)."""
        statement = _loaded().where(
            ClaimModel.org_id == org_id,
            ClaimModel.holder_member_id == member_id,
            ClaimModel.project_id == project_id,
            ClaimModel.state == ClaimState.GRANTED.value,
            ClaimModel.lease_class == "parked",
        )
        rows = (await self._require_session().execute(statement.order_by(ClaimModel.scope, ClaimModel.id))).all()
        return await self._claims(rows)

    async def member_locks(self, org_id: uuid.UUID, member_ids: Sequence[uuid.UUID]) -> list[Claim]:
        """Granted member-bound work item locks of the members (``claims_member_live_ix``), by member, grant time
        and id."""
        if not member_ids:
            return []
        statement = _loaded().where(
            ClaimModel.org_id == org_id,
            ClaimModel.holder_member_id.in_(list(dict.fromkeys(member_ids))),
            ClaimModel.state == ClaimState.GRANTED.value,
            ClaimModel.lease_class == LeaseClass.MEMBER.value,
            ClaimModel.kind == ResourceKind.ITEM.value,
        )
        rows = (
            await self._require_session().execute(
                statement.order_by(ClaimModel.holder_member_id, ClaimModel.granted_at, ClaimModel.id)
            )
        ).all()
        return await self._claims(rows)

    async def item_locks(self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID]) -> list[Claim]:
        """Granted and waiting claims of work items (``claims_item_ix``)."""
        if not item_ids:
            return []
        statement = _loaded().where(
            ClaimModel.org_id == org_id,
            ClaimModel.kind == ResourceKind.ITEM.value,
            ClaimModel.state.in_(LIVE_STATES),
            ClaimModel.item_id.in_(list(dict.fromkeys(item_ids))),
        )
        rows = (await self._require_session().execute(statement.order_by(ClaimModel.item_id, ClaimModel.id))).all()
        return await self._claims(rows)

    async def scope_claims(self, org_id: uuid.UUID, scope: str, request: Claim | None = None) -> list[Claim]:
        """What ``ClaimScope.candidates`` reads for ``scope``, without taking its lock (a read-only check)."""
        key = (await self._require_session().execute(select(_scope_key(org_id, scope)))).scalar_one()
        return await self.find_scope_candidates(org_id, int(key), request)

    async def waiting_in_scopes(
        self, org_id: uuid.UUID, scopes: Sequence[str], *, moment: Moment | None = None
    ) -> list[Claim]:
        """Waiting claims of every scope in ``scopes``, in queue order (``queued_at``, then id): the scope keys computed
        by PostgreSQL, then one read on ``claims_scope_live_ix`` (as of ``moment``, and ``claims_history_scope_ix``)."""
        wanted = sorted(set(scopes))
        if not wanted:
            return []
        named = func.unnest(literal(wanted, ARRAY(Text))).table_valued("scope").render_derived(name="named")
        keys = list(
            await self._require_session().scalars(
                select(func.hashtextextended(literal(f"baton:claim-scope:{org_id}:") + named.c.scope, 0))
            )
        )  # the keys first, as values, so the read below is an index scan of each scope's waiters
        if moment is not None:
            return await self._waiting_as_of(
                org_id, moment, lambda t: and_(t.c.scope_key.in_(keys), t.c.scope.in_(wanted))
            )
        statement = _loaded().where(
            ClaimModel.org_id == org_id,
            ClaimModel.scope_key.in_(keys),
            ClaimModel.scope.in_(wanted),
            ClaimModel.state == literal_column(f"'{ClaimState.WAITING.value}'"),
        )
        rows = (await self._require_session().execute(statement.order_by(ClaimModel.queued_at, ClaimModel.id))).all()
        return await self._claims(rows)

    async def _waiting_as_of(self, org_id: uuid.UUID, moment: Moment, scoped: Any) -> list[Claim]:
        """The claims waiting as of ``moment`` in the scopes ``scoped(t)`` names, in queue order."""
        past = await AsOfReader(self._require_session()).models(
            ClaimModel,
            moment,
            lambda t: and_(
                t.c.org_id == org_id, scoped(t), t.c.state == literal_column(f"'{ClaimState.WAITING.value}'")
            ),
            order_by=lambda c: [c.queued_at, c.id],
        )
        return await self._claims_as_of(org_id, past, moment)

    # -- ClaimCounts -----------------------------------------------------------------------------------------------
    async def held_by_members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        """Granted claims per member in one read (:func:`held_statement`); members holding none are absent."""
        if not member_ids:
            return {}
        rows = await self._require_session().execute(held_statement(org_id, sorted(set(member_ids))))
        return {member_id: int(count) for member_id, count in rows if member_id is not None}

    async def due_organizations(self) -> list[uuid.UUID]:
        """Organizations with something due for the sweeper (``baton_due_organizations()``, a definer function read
        before any organization is bound)."""
        rows = await self._require_session().scalars(
            text("SELECT id FROM baton.baton_due_organizations() AS due (id) ORDER BY id")
        )
        return list(rows)

    async def organizations(self) -> list[uuid.UUID]:
        """Every organization of the deployment (``baton_organizations()``, read before any is bound): the warnings
        job visits each, and finds nothing to warn in one without a live claim."""
        rows = await self._require_session().scalars(
            text("SELECT id FROM baton.baton_organizations() AS o (id) ORDER BY id")
        )
        return list(rows)

    async def ending_between(self, org_id: uuid.UUID, start: dt.datetime, end: dt.datetime) -> list[Claim]:
        """Granted claims whose end falls in ``[start, end)``, earliest end first, then id: the session-bound ones by
        their maximum hold (``claims_hold_due_ix``) and the connector ones by their own lease
        (``claims_connector_due_ix``, R38.24), the claims to warn 10 minutes ahead (R4.6)."""
        granted = ClaimModel.state == literal_column(f"'{ClaimState.GRANTED.value}'")
        holds = select(ClaimModel.id).where(
            ClaimModel.org_id == org_id,
            granted,
            ClaimModel.lease_class == literal_column(f"'{LeaseClass.SESSION.value}'"),
            ClaimModel.hold_until >= start,
            ClaimModel.hold_until < end,
        )
        leases = select(ClaimModel.id).where(
            ClaimModel.org_id == org_id,
            granted,
            ClaimModel.lease_class == literal_column(f"'{LeaseClass.CONNECTOR.value}'"),
            ClaimModel.lease_end >= start,
            ClaimModel.lease_end < end,
        )
        ending = case(
            (ClaimModel.lease_class == LeaseClass.CONNECTOR.value, ClaimModel.lease_end), else_=ClaimModel.hold_until
        )
        statement = _loaded().where(ClaimModel.org_id == org_id, ClaimModel.id.in_(holds.union_all(leases)))
        rows = (await self._require_session().execute(statement.order_by(ending, ClaimModel.id))).all()
        return await self._claims(rows)

    async def locks_ending_between(self, org_id: uuid.UUID, start: dt.datetime, end: dt.datetime) -> list[Claim]:
        """Granted member-bound work item locks whose lease ends in ``[start, end)``, by lease end then id
        (``claims_lock_due_ix``): the holders hear an hour ahead (claims.md P4)."""
        statement = _loaded().where(
            ClaimModel.org_id == org_id,
            ClaimModel.state == literal_column(f"'{ClaimState.GRANTED.value}'"),
            ClaimModel.lease_class == literal_column(f"'{LeaseClass.MEMBER.value}'"),
            ClaimModel.kind == ResourceKind.ITEM.value,
            ClaimModel.lease_end >= start,
            ClaimModel.lease_end < end,
        )
        rows = (await self._require_session().execute(statement.order_by(ClaimModel.lease_end, ClaimModel.id))).all()
        return await self._claims(rows)

    async def locks_on_branch(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID, branch: str, renew_before: dt.datetime
    ) -> list[Claim]:
        """Member-bound locks of the member linked to ``branch`` whose lease ends before ``renew_before`` (P4;
        ``claims_member_live_ix``)."""
        statement = _loaded().where(
            ClaimModel.org_id == org_id,
            ClaimModel.holder_member_id == member_id,
            ClaimModel.state == ClaimState.GRANTED.value,
            ClaimModel.lease_class == LeaseClass.MEMBER.value,
            ClaimModel.project_id == project_id,
            ClaimModel.linked_branch == branch,
            ClaimModel.lease_end < renew_before,
        )
        rows = (await self._require_session().execute(statement.order_by(ClaimModel.id))).all()
        return await self._claims(rows)


def _scope_key(org_id: uuid.UUID, scope: str) -> ColumnElement[Any]:
    return func.hashtextextended(literal("baton:claim-scope:") + str(org_id) + ":" + scope, 0)


class LockedClaimScope(ClaimScope):
    """One scope whose advisory lock the unit holds; its reads and writes run through the repository."""

    def __init__(
        self, claims: ClaimRepository, org_id: uuid.UUID, scope: str, key: int, decided_at: dt.datetime
    ) -> None:
        self._claims = claims
        self._org_id = org_id
        self._scope = scope
        self._key = key
        self._decided_at = decided_at
        self._stored_patterns: dict[uuid.UUID, int] = {}

    @property
    def scope(self) -> str:
        return self._scope

    @property
    def decided_at(self) -> dt.datetime:
        return self._decided_at

    def _remember(self, claims: Iterable[Claim]) -> None:
        for claim in claims:
            self._stored_patterns[claim.id] = len(claim.patterns)

    async def candidates(self, request: Claim | None = None) -> list[Claim]:
        found = await self._claims.find_scope_candidates(self._org_id, self._key, request)
        self._remember(found)
        return found

    async def insert(self, claim: Claim) -> None:
        if claim.org_id != self._org_id or claim.scope != self._scope:
            raise ValueError("a claim is inserted only into the scope it belongs to")
        await self._claims.insert_claim(self._key, claim)
        self._remember([claim])
        claim.changed = False

    async def update(self, claim: Claim) -> None:
        if claim.scope != self._scope:
            raise ValueError("a claim is written only inside its own scope lock")
        stored = self._stored_patterns.get(claim.id)
        if stored is None:
            raise LookupError("a claim is written only after this scope read or inserted it")
        await self._claims.write_claim(claim, stored)
        self._remember([claim])
        claim.changed = False

    async def next_fencing_token(self) -> int:
        return await self._claims.draw_fencing_token()
