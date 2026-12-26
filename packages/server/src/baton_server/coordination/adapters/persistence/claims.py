"""Claims and their patterns on PostgreSQL (claims.md, data-model.md "Coordination"), as a pyfly ``@repository``.

:class:`ClaimRepository` implements ``ClaimScopes``, ``ClaimReader``, ``ClaimHistory``, ``ClaimCounts`` and
``MemberClaims``.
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
    MemberClaims,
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

# Read-only clauses for the tables a claim's liveness reads; execution and handoffs own and write them.
_sessions = table(
    "sessions",
    column("org_id"),
    column("id"),
    column("lease_end"),
    column("state"),
    column("device_id"),
    schema="baton",
)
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
        "doc_display_uri": claim.doc_display_uri,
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
        "last_renewed_at": claim.last_renewed_at,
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


def _effective_end() -> ColumnElement[Any]:
    """claims.md "Leases and effective expiry", in SQL (the claim joined to its session and carrying handoff), as
    ``Claim.effective_end`` decides it: a connector claim ends by its own lease, not its session's (ADR 0040);
    ``least`` skips a null, as the domain skips a missing end."""
    return case(
        (ClaimModel.carried_by_handoff_id.is_not(None), _handoffs.c.expires_at),
        (ClaimModel.lease_class.in_(("member", "parked")), ClaimModel.lease_end),
        (ClaimModel.lease_class == LeaseClass.CONNECTOR.value, func.least(ClaimModel.lease_end, ClaimModel.hold_until)),
        else_=func.least(_sessions.c.lease_end, ClaimModel.hold_until),
    )


def _connector_end() -> ColumnElement[Any]:
    """A connector claim's own end, its lease or its maximum hold, whichever comes first: the expression
    ``claims_connector_end_ix`` indexes, so the sweeper finds a claim past either."""
    return func.least(ClaimModel.lease_end, ClaimModel.hold_until)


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
    if claim_filter.visible_projects is not None:
        criteria.append(
            or_(columns.project_id.is_(None), columns.project_id.in_(sorted(claim_filter.visible_projects, key=str)))
        )
    return criteria


def _others(
    org_id: uuid.UUID,
    source_id: uuid.UUID,
    besides_session: uuid.UUID | None,
    project_id: uuid.UUID,
    branch_keys: Sequence[str] | None,
) -> list[ColumnElement[bool]]:
    """The others' live granted claims of a source in a project (``claims_source_live_ix``), on one of
    ``branch_keys`` when given; over :func:`_with_liveness`."""
    criteria: list[ColumnElement[bool]] = [
        ClaimModel.org_id == org_id,
        ClaimModel.source_id == source_id,
        ClaimModel.state == ClaimState.GRANTED.value,
        ClaimModel.holder_session_id.is_distinct_from(besides_session),
        ClaimModel.project_id == project_id,
        _effective_end() > func.now(),
    ]
    if branch_keys is not None:
        criteria.append(ClaimModel.branch_key.in_(sorted(set(branch_keys))))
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


_PROBED = literal_column("0")
"""``OFFSET 0`` in a ``LATERAL`` subquery: PostgreSQL does not pull a subquery with an offset up into its join."""


def _range_under(prefix: str) -> ColumnElement[bool]:
    """Pattern prefixes strictly below ``prefix`` (``'' `` covers every prefix)."""
    if prefix == "":
        return ClaimPatternModel.prefix_key > ""
    return and_(ClaimPatternModel.prefix_key >= prefix + "/", ClaimPatternModel.prefix_key < prefix + "0")


def _near(org_id: uuid.UUID, near: Mapping[uuid.UUID, Collection[str]]) -> ColumnElement[bool]:
    """The claims that can overlap a path claim of one of ``near``'s sources with one of its prefixes: two patterns
    overlap only when one literal prefix is the other or an ancestor of it, so a pattern on a prefix's line to the
    root or under the prefix; and every claim the prefixes cannot narrow (another kind, a synced folder's path claim
    compared in its library's key space).

    The prefixes travel as array parameters joined through ``unnest`` on ``claim_patterns_candidates_ix``, so the
    statement's text, and its planning, are the same for two prefixes or for thousands (one range condition per
    prefix planned for seconds behind thousands of claims). The patterns under a prefix are a ``LATERAL`` probe of
    that index per range, fenced with ``OFFSET 0`` (:data:`_PROBED`): a plain join, or a plain ``LATERAL`` the
    planner flattens back into one, gave the plan for the values asyncpg runs a statement's first five times a
    Merge Join on the source alone that filtered every pattern of the source against every range (89 million rows,
    4.7 s, for a 10,000-path check at NFR-6 scale against 17 ms probed). A source with the root's prefix (``''``)
    is near every pattern of it: the root's line holds ``''`` and every other prefix lies under it."""
    everywhere: list[uuid.UUID] = []
    line_sources: list[uuid.UUID] = []
    line_keys: list[str] = []
    under_sources: list[uuid.UUID] = []
    under_from: list[str] = []
    under_to: list[str] = []
    for source_id, prefixes in sorted(near.items(), key=lambda pair: str(pair[0])):
        wanted = sorted(set(prefixes))
        if "" in wanted:
            everywhere.append(source_id)
            continue
        for key in sorted({key for prefix in wanted for key in ancestor_keys(tuple(prefix.split("/")))}):
            line_sources.append(source_id)
            line_keys.append(key)
        for prefix in wanted:  # strictly under: from "prefix/" up to "prefix0", '0' following '/' in "C" order
            under_sources.append(source_id)
            under_from.append(prefix + "/")
            under_to.append(prefix + "0")
    patterns = ClaimPatternModel
    line = (
        func.unnest(literal(line_sources, ARRAY(Uuid)), literal(line_keys, ARRAY(Text)))
        .table_valued("source_id", "prefix_key")
        .render_derived(name="line")
    )
    under = (
        func.unnest(
            literal(under_sources, ARRAY(Uuid)), literal(under_from, ARRAY(Text)), literal(under_to, ARRAY(Text))
        )
        .table_valued("source_id", "low", "high")
        .render_derived(name="under")
    )
    mine = (patterns.org_id == org_id, patterns.live)
    hit = (
        select(patterns.claim_id)
        .where(
            *mine,
            patterns.source_id == under.c.source_id,
            patterns.prefix_key >= under.c.low,
            patterns.prefix_key < under.c.high,
        )
        .offset(_PROBED)
        .lateral("hit")
    )
    matching = union_all(
        select(patterns.claim_id).where(*mine, patterns.source_id == any_(literal(everywhere, ARRAY(Uuid)))),
        select(patterns.claim_id)
        .join(line, and_(patterns.source_id == line.c.source_id, patterns.prefix_key == line.c.prefix_key))
        .where(*mine),
        select(hit.c.claim_id).select_from(under).join(hit, true()),
    )
    return or_(ClaimModel.kind != ResourceKind.PATH.value, ClaimModel.doc_uri.is_not(None), ClaimModel.id.in_(matching))


def waiting_statement(
    org_id: uuid.UUID,
    keys: Sequence[int],
    scopes: Sequence[str],
    near: Mapping[uuid.UUID, Collection[str]] | None,
) -> Select[*tuple[Any, ...]]:
    """The waiting claims of ``scopes`` (whose scope keys are ``keys``) on ``claims_scope_live_ix``, in queue order
    (``queued_at``, then id), loaded as :func:`_loaded` loads them; with ``near``, only those :func:`_near` names."""
    statement = _loaded().where(
        ClaimModel.org_id == org_id,
        ClaimModel.scope_key.in_(keys),
        ClaimModel.scope.in_(scopes),
        ClaimModel.state == literal_column(f"'{ClaimState.WAITING.value}'"),
    )
    if near is not None:
        statement = statement.where(_near(org_id, near))
    return statement.order_by(ClaimModel.queued_at, ClaimModel.id)


@repository
class ClaimRepository(
    Repository[ClaimModel, tuple[uuid.UUID, uuid.UUID]],
    ClaimScopes,
    ClaimReader,
    ClaimHistory,
    ClaimCounts,
    MemberClaims,
):
    """``ClaimScopes``, ``ClaimReader``, ``ClaimHistory``, ``ClaimCounts`` and ``MemberClaims`` on ``claims`` and
    ``claim_patterns``.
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
        """P2's one query: live granted claims of the source whose pattern prefix key is one of ``prefix_keys``.

        A root-level pattern (prefix key ``''``) is a candidate of every path, so it is read only when it can cover
        one of them: when its first glob matches the first segment of a path (the one-segment keys among
        ``prefix_keys``), as a LIKE with ``%`` for each ``*`` (``**`` matches every segment) and the glob's own ``%``
        and ``_`` kept literal. A source's root-level claims share a few patterns, and most cover none of a check's
        paths."""
        if not prefix_keys:
            return []
        prefixes = sorted(set(prefix_keys))
        firsts = [key for key in prefixes if key and "/" not in key]
        first_glob = func.split_part(ClaimPatternModel.pattern_key, "/", 1)
        like = func.replace(func.replace(func.replace(first_glob, "%", r"\%"), "_", r"\_"), "*", "%")
        segment = (
            func.unnest(bindparam("firsts", firsts, type_=ARRAY(Text))).table_valued("segment").render_derived("first")
        )
        matching = select(ClaimPatternModel.claim_id).where(
            ClaimPatternModel.org_id == org_id,
            ClaimPatternModel.source_id == source_id,
            ClaimPatternModel.live,
            # one array bind for up to 10,000 ancestor keys (claim_patterns_candidates_ix)
            ClaimPatternModel.prefix_key == any_(bindparam("prefixes", prefixes, type_=ARRAY(Text))),
            or_(
                ClaimPatternModel.prefix_key != "",
                exists().select_from(segment).where(segment.c.segment.like(like, escape="\\")),
            ),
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

    async def others_in_source(
        self,
        org_id: uuid.UUID,
        source_id: uuid.UUID,
        *,
        besides_session: uuid.UUID | None,
        branch_keys: Sequence[str] | None,
        limit: int,
        project_id: uuid.UUID,
    ) -> list[Claim]:
        """The newest ``limit`` live granted claims of the source in ``project_id`` held by anyone but
        ``besides_session``, in ``list``'s order: one limited read on ``claims_source_live_ix`` (data-model.md
        "Briefing"). A source several projects share holds the others' claims too, which a reader may not see
        (D185)."""
        statement = (
            _loaded()
            .where(*_others(org_id, source_id, besides_session, project_id, branch_keys))
            .order_by(ClaimModel.requested_at.desc(), ClaimModel.id)
            .limit(max(limit, 0))
        )
        rows = (await self._require_session().execute(statement)).all()
        return await self._claims(rows)

    async def others_by_branch(
        self, org_id: uuid.UUID, source_id: uuid.UUID, *, besides_session: uuid.UUID | None, project_id: uuid.UUID
    ) -> dict[str, int]:
        """How many of the claims ``others_in_source`` reads there are on each stored branch key: one count over the
        claims and what their liveness reads, without loading a claim."""
        statement = _with_liveness(select(ClaimModel.branch_key, func.count()).select_from(ClaimModel)).where(
            *_others(org_id, source_id, besides_session, project_id, None)
        )
        rows = await self._require_session().execute(statement.group_by(ClaimModel.branch_key))
        return {str(key): int(count) for key, count in rows.all()}

    async def of_member_in_project(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        project_id: uuid.UUID,
        *,
        besides_session: uuid.UUID | None,
        limit: int,
    ) -> tuple[list[Claim], int]:
        """The newest ``limit`` live granted claims the member holds in the project, work item locks aside, not held
        by ``besides_session``, in ``list``'s order, and how many there are (``claims_member_live_ix``): one limited
        read, and, when it fills the limit, one count over the claims and what their liveness reads, without loading
        a claim (data-model.md "Briefing", as ``others_in_source`` and ``others_by_branch``)."""
        criteria = (
            ClaimModel.org_id == org_id,
            ClaimModel.holder_member_id == member_id,
            ClaimModel.project_id == project_id,
            ClaimModel.state == ClaimState.GRANTED.value,
            ClaimModel.kind != ResourceKind.ITEM.value,
            ClaimModel.holder_session_id.is_distinct_from(besides_session),
            _effective_end() > func.now(),
        )
        statement = (
            _loaded().where(*criteria).order_by(ClaimModel.requested_at.desc(), ClaimModel.id).limit(max(limit, 0))
        )
        shown = await self._claims((await self._require_session().execute(statement)).all())
        if len(shown) < limit:
            return shown, len(shown)
        counted = _with_liveness(select(func.count()).select_from(ClaimModel)).where(*criteria)
        return shown, int((await self._require_session().execute(counted)).scalar_one())

    async def live_count(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: Moment | None = None) -> int:
        """How many live granted claims the project holds, counted in SQL (``claims_project_live_ix``); as of
        ``moment``, the granted versions valid then that were live at its commit time."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                ClaimModel,
                moment,
                lambda t: and_(
                    t.c.org_id == org_id, t.c.project_id == project_id, t.c.state == ClaimState.GRANTED.value
                ),
            )
            claims = await self._claims_as_of(org_id, past, moment)
            return sum(1 for claim in claims if claim.live(moment.committed_at))
        statement = _with_liveness(
            select(func.count())
            .select_from(ClaimModel)
            .where(
                ClaimModel.org_id == org_id,
                ClaimModel.project_id == project_id,
                ClaimModel.state == ClaimState.GRANTED.value,
                _effective_end() > func.now(),
            )
        )
        return int((await self._require_session().execute(statement)).scalar_one())

    async def live_of_sessions(
        self,
        org_id: uuid.UUID,
        session_ids: Sequence[uuid.UUID],
        *,
        limit: int | None = None,
        moment: Moment | None = None,
    ) -> list[Claim]:
        """The live granted claims of every session in one read (``claims_session_live_ix``), by session, then in
        ``list``'s order; with ``limit``, each session's newest ``limit`` only (a window over its claims). As of
        ``moment``, the granted versions valid then that were live at its commit time."""
        if not session_ids:
            return []
        if moment is not None:
            return await self._live_of_sessions_as_of(org_id, session_ids, limit, moment)
        criteria: list[ColumnElement[bool]] = [
            ClaimModel.org_id == org_id,
            ClaimModel.holder_session_id.in_(sorted(set(session_ids))),
            ClaimModel.state == ClaimState.GRANTED.value,
            _effective_end() > func.now(),
        ]
        if limit is not None:
            newest = func.row_number().over(
                partition_by=ClaimModel.holder_session_id, order_by=(ClaimModel.requested_at.desc(), ClaimModel.id)
            )
            ranked = _with_liveness(select(ClaimModel.id, newest.label("rank")).select_from(ClaimModel))
            window = ranked.where(*criteria).subquery()
            criteria = [
                ClaimModel.org_id == org_id,
                ClaimModel.id.in_(select(window.c.id).where(window.c.rank <= limit)),
            ]
        statement = _loaded().where(*criteria)
        ordered = statement.order_by(ClaimModel.holder_session_id, ClaimModel.requested_at.desc(), ClaimModel.id)
        rows = (await self._require_session().execute(ordered)).all()
        return await self._claims(rows)

    async def _live_of_sessions_as_of(
        self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID], limit: int | None, moment: Moment
    ) -> list[Claim]:
        wanted = sorted(set(session_ids))
        past = await AsOfReader(self._require_session()).models(
            ClaimModel,
            moment,
            lambda t: and_(
                t.c.org_id == org_id, t.c.holder_session_id.in_(wanted), t.c.state == ClaimState.GRANTED.value
            ),
        )
        live = [claim for claim in await self._claims_as_of(org_id, past, moment) if claim.live(moment.committed_at)]
        live.sort(key=lambda claim: claim.id)  # each sort keeps the order of the keys after it
        live.sort(key=lambda claim: claim.requested_at, reverse=True)
        live.sort(key=lambda claim: str(claim.holder.session_id))
        if limit is None:
            return live
        kept: dict[uuid.UUID | None, int] = {}
        newest: list[Claim] = []
        for claim in live:
            count = kept.get(claim.holder.session_id, 0)
            if count < limit:
                kept[claim.holder.session_id] = count + 1
                newest.append(claim)
        return newest

    async def any_of_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        """Whether any claim row, in any state and any project, names the member as its holder: one ``EXISTS`` on
        ``claims_member_ix`` (org_id, holder_member_id), which stops at the first row."""
        statement = select(exists().where(ClaimModel.org_id == org_id, ClaimModel.holder_member_id == member_id))
        return bool((await self._require_session().execute(statement)).scalar_one())

    async def live_counts_of_sessions(
        self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, int]:
        """How many live granted claims each session holds, counted in SQL; a session holding none is absent."""
        if not session_ids:
            return {}
        statement = _with_liveness(
            select(ClaimModel.holder_session_id, func.count())
            .select_from(ClaimModel)
            .where(
                ClaimModel.org_id == org_id,
                ClaimModel.holder_session_id.in_(sorted(set(session_ids))),
                ClaimModel.state == ClaimState.GRANTED.value,
                _effective_end() > func.now(),
            )
        ).group_by(ClaimModel.holder_session_id)
        rows = await self._require_session().execute(statement)
        return {session: int(count) for session, count in rows if session is not None}

    async def _by_ids(self, org_id: uuid.UUID, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Claim]:
        if not ids:
            return {}
        rows = (
            await self._require_session().execute(_loaded().where(ClaimModel.org_id == org_id, ClaimModel.id.in_(ids)))
        ).all()
        return {claim.id: claim for claim in await self._claims(rows)}

    async def carried_of_device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> dict[uuid.UUID, str]:
        """The granted session-bound and connector claims a handoff carries whose holder session ran on the device
        and has ended (D323): the device's sessions by ``sessions_host_uq``, their claims by ``claims_carried_ix``. A
        live session's claims end in its own session end (P13); an item lock is the member's, whichever session
        started it (P12)."""
        rows = await self._require_session().execute(
            select(ClaimModel.id, ClaimModel.scope)
            .join(
                _sessions, and_(_sessions.c.org_id == ClaimModel.org_id, _sessions.c.id == ClaimModel.holder_session_id)
            )
            .where(
                ClaimModel.org_id == org_id,
                _sessions.c.device_id == device_id,
                _sessions.c.state == "ended",
                ClaimModel.state == ClaimState.GRANTED.value,
                ClaimModel.carried_by_handoff_id.is_not(None),
                ClaimModel.lease_class.in_((LeaseClass.SESSION.value, LeaseClass.CONNECTOR.value)),
            )
            .order_by(ClaimModel.scope, ClaimModel.id)
        )
        return {row.id: row.scope for row in rows}

    async def scopes_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, *, carried: bool = False) -> list[str]:
        """Scopes of the session's granted (not carried) and waiting claims (``claims_session_live_ix``); with
        ``carried``, of its carried granted claims too, which a revocation releases (P13)."""
        kept = (
            ()
            if carried
            else (or_(ClaimModel.state == ClaimState.WAITING.value, ClaimModel.carried_by_handoff_id.is_(None)),)
        )
        rows = await self._require_session().scalars(
            select(ClaimModel.scope)
            .where(
                ClaimModel.org_id == org_id,
                ClaimModel.holder_session_id == session_id,
                ClaimModel.state.in_(LIVE_STATES),
                *kept,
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
                ClaimModel.org_id == org_id,
                ClaimModel.state == ClaimState.GRANTED.value,
                ClaimModel.lease_class == "connector",
                _connector_end() <= now,
            )
            .order_by(_connector_end())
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

    async def oldest_due(self, org_id: uuid.UUID) -> float:
        """Seconds since the earliest end among the granted claims ``due_scopes`` finds due, by ``now()``; 0.0 when
        none is. One statement of indexed minimums, one per sweep query: the holder session's lease
        (``sessions_lease_due_ix``), the maximum hold, the lock and parked leases, a connector claim's own end, the
        carrying handoff's expiry."""
        now = func.now()
        granted = ClaimModel.state == ClaimState.GRANTED.value
        sessions = (
            select(func.min(_sessions.c.lease_end))
            .where(
                _sessions.c.org_id == org_id,
                _sessions.c.state != "ended",
                _sessions.c.lease_end <= now,
                select(ClaimModel.id)
                .where(
                    ClaimModel.org_id == _sessions.c.org_id,
                    ClaimModel.holder_session_id == _sessions.c.id,
                    granted,
                    ClaimModel.carried_by_handoff_id.is_(None),
                )
                .exists(),
            )
            .scalar_subquery()
        )

        def earliest(due: Any, *where: ColumnElement[bool]) -> Any:
            return select(func.min(due)).where(ClaimModel.org_id == org_id, granted, due <= now, *where)

        holds = earliest(ClaimModel.hold_until, ClaimModel.lease_class == LeaseClass.SESSION.value).scalar_subquery()
        locks = earliest(ClaimModel.lease_end, ClaimModel.lease_class == LeaseClass.MEMBER.value).scalar_subquery()
        parked = earliest(ClaimModel.lease_end, ClaimModel.lease_class == LeaseClass.PARKED.value).scalar_subquery()
        connector = earliest(_connector_end(), ClaimModel.lease_class == LeaseClass.CONNECTOR.value).scalar_subquery()
        carried = (
            select(func.min(_handoffs.c.expires_at))
            .select_from(ClaimModel)
            .join(
                _handoffs,
                and_(_handoffs.c.org_id == ClaimModel.org_id, _handoffs.c.id == ClaimModel.carried_by_handoff_id),
            )
            .where(ClaimModel.org_id == org_id, granted, _handoffs.c.expires_at <= now)
            .scalar_subquery()
        )
        oldest = func.least(sessions, holds, locks, parked, connector, carried)
        waited = func.coalesce(func.extract("epoch", now - oldest), 0)
        return float((await self._require_session().execute(select(func.greatest(waited, 0)))).scalar_one())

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

    async def member_locks(
        self, org_id: uuid.UUID, member_ids: Sequence[uuid.UUID], *, moment: Moment | None = None
    ) -> list[Claim]:
        """Granted member-bound work item locks of the members (``claims_member_live_ix``), by member, grant time
        and id; as of ``moment``, the granted versions valid then, each as it stood then."""
        if not member_ids:
            return []
        if moment is not None:
            wanted = list(dict.fromkeys(member_ids))
            past = await AsOfReader(self._require_session()).models(
                ClaimModel,
                moment,
                lambda t: and_(
                    t.c.org_id == org_id,
                    t.c.holder_member_id.in_(wanted),
                    t.c.state == ClaimState.GRANTED.value,
                    t.c.lease_class == LeaseClass.MEMBER.value,
                    t.c.kind == ResourceKind.ITEM.value,
                ),
                order_by=lambda c: [c.holder_member_id, c.granted_at, c.id],
            )
            return await self._claims_as_of(org_id, past, moment)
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

    async def item_locks(
        self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID], *, moment: Moment | None = None
    ) -> list[Claim]:
        """Granted and waiting claims of work items (``claims_item_ix``); as of ``moment``, the versions valid then,
        each as it stood then, found by each item's ``item:`` scope (``claims_history_scope_ix``, as state
        verification reads them): the history keeps no index on ``item_id``."""
        if not item_ids:
            return []
        if moment is not None:
            wanted = list(dict.fromkeys(item_ids))
            keys = [_scope_key(org_id, f"item:{item_id}") for item_id in wanted]
            past = await AsOfReader(self._require_session()).models(
                ClaimModel,
                moment,
                lambda t: and_(
                    t.c.org_id == org_id,
                    t.c.scope_key.in_(keys),
                    t.c.kind == ResourceKind.ITEM.value,
                    t.c.state.in_(LIVE_STATES),
                    t.c.item_id.in_(wanted),
                ),
                order_by=lambda c: [c.item_id, c.id],
            )
            return await self._claims_as_of(org_id, past, moment)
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
        self,
        org_id: uuid.UUID,
        scopes: Sequence[str],
        *,
        moment: Moment | None = None,
        near: Mapping[uuid.UUID, Collection[str]] | None = None,
    ) -> list[Claim]:
        """Waiting claims of every scope in ``scopes``, in queue order (``queued_at``, then id): the scope keys computed
        by PostgreSQL, then one read on ``claims_scope_live_ix`` (as of ``moment``, and ``claims_history_scope_ix``).
        With ``near`` (each source's pattern prefixes), only the waiting claims that can overlap a path claim with
        those prefixes, as ``find_scope_candidates`` reads them (through ``claim_patterns_candidates_ix``), and every
        waiter that is not a plain path claim; as of ``moment``, every waiter."""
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
        rows = (await self._require_session().execute(waiting_statement(org_id, keys, wanted, near))).all()
        return await self._claims(rows)

    async def granted_in_scope(
        self, org_id: uuid.UUID, scope: str, *, limit: int, after: tuple[dt.datetime, uuid.UUID] | None = None
    ) -> list[Claim]:
        """The granted claims of ``scope`` on ``claims_scope_live_ix``, oldest grant first (then id), after the claim
        ``after`` names, at most ``limit``: the scope key computed by PostgreSQL first, so the read is an index scan
        of that scope."""
        key = (await self._require_session().execute(select(_scope_key(org_id, scope)))).scalar_one()
        criteria: list[ColumnElement[bool]] = [
            ClaimModel.org_id == org_id,
            ClaimModel.scope_key == key,
            ClaimModel.scope == scope,
            ClaimModel.state == literal_column(f"'{ClaimState.GRANTED.value}'"),
        ]
        if after is not None:
            granted_at, claim_id = after
            criteria.append(
                or_(
                    ClaimModel.granted_at > granted_at,
                    and_(ClaimModel.granted_at == granted_at, ClaimModel.id > claim_id),
                )
            )
        statement = _loaded().where(*criteria).order_by(ClaimModel.granted_at, ClaimModel.id).limit(limit)
        return await self._claims((await self._require_session().execute(statement)).all())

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
        their maximum hold (``claims_hold_due_org_ix``), the connector ones by their own lease
        (``claims_connector_due_ix``, R38.24) and the parked ones by theirs, the maximum hold set at the acceptance
        (``claims_parked_due_ix``, R35.15): the claims to warn 10 minutes ahead (R4.6)."""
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
        parked = select(ClaimModel.id).where(
            ClaimModel.org_id == org_id,
            granted,
            ClaimModel.lease_class == literal_column(f"'{LeaseClass.PARKED.value}'"),
            ClaimModel.lease_end >= start,
            ClaimModel.lease_end < end,
        )
        ending = case(
            (ClaimModel.lease_class.in_((LeaseClass.CONNECTOR.value, LeaseClass.PARKED.value)), ClaimModel.lease_end),
            else_=ClaimModel.hold_until,
        )
        statement = _loaded().where(ClaimModel.org_id == org_id, ClaimModel.id.in_(union_all(holds, leases, parked)))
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
