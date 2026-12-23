"""Results, checks, approvals, the trace graph and active intervals on PostgreSQL (data-model.md, "Ledger"; ADR
0012), as pyfly ``@repository`` classes, one per port and each the one writer of its table.

Every record keeps its whole attribution in its own columns (``shared.persistence.attribution``). A result's
commit SHA, file path and blob hash are read from the stored generated columns of revision 0018, because ``->>``
is not leakproof and no index on a ``details`` expression can serve a query under the tenant policy; for the same
reason a dataset version stores its dataset's canonical text (``dataset_key``, revision 0033), written here with the
result. The walk is the data model's hot query form: a recursive CTE whose every step is a ``LATERAL`` union of the
edge's from side and its to side, so each side reads its own index. Findings keep their citations in their own
rows; their statement and quotes are texts, and an erased one reads as None.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository, Specification
from pyfly.data.relational.upsert import insert_if_absent
from sqlalchemy import (
    ColumnElement,
    Select,
    Table,
    Text,
    and_,
    bindparam,
    cast,
    column,
    func,
    insert,
    literal,
    literal_column,
    or_,
    select,
    text,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, Range, distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert

from baton_protocol.ids import decode
from baton_server.ledger.adapters.persistence.models import (
    ActiveIntervalModel,
    ApprovalModel,
    CheckCitationOutcomeModel,
    CheckModel,
    CitationModel,
    FindingModel,
    ResultModel,
    TraceEdgeModel,
)
from baton_server.ledger.application.ports import (
    ApprovalRepository,
    CheckRepository,
    FindingMark,
    FindingQuery,
    FindingRepository,
    ImportedChecks,
    IntervalQuery,
    IntervalStore,
    ResultQuery,
    ResultRepository,
    TraceEdge,
    TraceGraph,
    WalkQuery,
    WalkStep,
)
from baton_server.ledger.domain.accounting import ActiveInterval, WorkContext
from baton_server.ledger.domain.approvals import Approval, TargetKind, Verdict
from baton_server.ledger.domain.checks import Check
from baton_server.ledger.domain.findings import (
    Citation,
    CitationCheck,
    CitationOutcome,
    CitationTarget,
    Confidence,
    Finding,
)
from baton_server.ledger.domain.refs import Direction, NodeRef, NodeType, Relation
from baton_server.ledger.domain.results import (
    CheckOutcome,
    DatasetRef,
    Result,
    ResultDetails,
    ResultKind,
    ResultSource,
    ResultState,
)
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest
from baton_server.shared.persistence.attribution import attribution_columns, attribution_of
from baton_server.shared.persistence.pages import bound, page_of, position, sort
from baton_server.shared.persistence.records import (
    required_text_id,
    text_fields,
    text_id,
    unerased_text_fields,
    write_versioned,
)

SUPERSEDED = literal_column(f"'{ResultState.SUPERSEDED.value}'")
RETRACTS = literal_column(f"'{Relation.RETRACTS.value}'")
EDGE = "edge"
"""The ``to_type`` of a ``baton:retracts`` edge, whose ``to_id`` is the retracted edge's id."""
RESULT_TYPEID = "res"


def _table(model: type[Any]) -> Table:
    table = model.__table__
    if not isinstance(table, Table):
        raise TypeError(f"{model.__name__} is not mapped to a table")
    return table


def _invalid_cursor() -> ValidationFailed:
    return ValidationFailed("The cursor is not one this API returned.", errors=[("/cursor", "invalid cursor")])


# -- results ------------------------------------------------------------------------------------------------------
def _result(row: ResultModel) -> Result:
    return Result(
        id=row.id,
        org_id=row.org_id,
        kind=ResultKind(row.kind),
        natural_key=row.natural_key,
        source=ResultSource(row.source),
        details=ResultDetails.from_json(row.details),
        recorded_at=row.recorded_at,
        state=ResultState(row.state),
        project_id=row.project_id,
        activity_id=row.activity_id,
        step_id=row.step_id,
        item_id=row.item_id,
        producer=attribution_of(row.org_id, row),
        claim_id=row.claim_id,
        fencing_token=row.fencing_token,
        superseded_by_result_id=row.superseded_by_result_id,
        self_approved_single_member=row.self_approved_single_member,
        version=row.version,
        kind_ref=row.kind_ref,
    )


def _dataset_key(dataset: DatasetRef) -> ColumnElement[str]:
    """The dataset's canonical text as PostgreSQL writes ``jsonb`` (``dataset_key``): equal for equal datasets."""
    return cast(literal(dataset.to_json(), JSONB), Text)


def _result_values(result: Result) -> dict[str, Any]:
    dataset = result.details.dataset if result.kind is ResultKind.DATASET_VERSION else None
    return {
        **attribution_columns(result.producer),
        "org_id": result.org_id,
        "id": result.id,
        "kind": result.kind.value,
        "natural_key": result.natural_key,
        "source": result.source.value,
        "state": result.state.value,
        "project_id": result.project_id,
        "activity_id": result.activity_id,
        "step_id": result.step_id,
        "item_id": result.item_id,
        "claim_id": result.claim_id,
        "fencing_token": result.fencing_token,
        "details": result.details.to_json(),
        "superseded_by_result_id": result.superseded_by_result_id,
        "self_approved_single_member": result.self_approved_single_member,
        "recorded_at": result.recorded_at,
        "kind_ref": result.kind_ref,
        "dataset_key": _dataset_key(dataset) if dataset is not None else None,
    }


def _live() -> ColumnElement[bool]:
    return ResultModel.state != SUPERSEDED


def _prefix_range(prefix: str) -> tuple[str, str]:
    """``[prefix, next)``: every string that starts with ``prefix`` in byte order (the columns are ``COLLATE "C"``)."""
    return prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1)


@repository
class SqlResults(Repository[ResultModel, tuple[uuid.UUID, uuid.UUID]], ResultRepository):
    """Results; a live one is the one of its natural key that is not superseded (``results_natural_uq``)."""

    async def _where(self, *criteria: Any, order: Sequence[Any] = (), limit: int | None = None) -> list[Result]:
        statement = (
            select(ResultModel)
            .where(*criteria)
            .order_by(*order, ResultModel.id)
            .execution_options(populate_existing=True)
        )
        if limit is not None:
            statement = statement.limit(limit)
        return [_result(row) for row in await self._require_session().scalars(statement)]

    async def get(self, org_id: uuid.UUID, result_id: uuid.UUID) -> Result | None:
        found = await self._where(ResultModel.org_id == org_id, ResultModel.id == result_id)
        return found[0] if found else None

    async def get_live(self, org_id: uuid.UUID, natural_key: str) -> Result | None:
        found = await self._where(ResultModel.org_id == org_id, ResultModel.natural_key == natural_key, _live())
        return found[0] if found else None

    async def add_unless_live(self, result: Result) -> bool:
        """Insert unless a live result has the natural key (``ON CONFLICT`` on the partial unique index)."""
        statement = (
            pg_insert(ResultModel)
            .values(**_result_values(result), version=result.version)
            .on_conflict_do_nothing(index_elements=["org_id", "natural_key"], index_where=_live())
            .returning(ResultModel.id)
        )
        return (await self._require_session().execute(statement)).scalar_one_or_none() is not None

    async def save(self, result: Result, *, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        values_ = {name: value for name, value in _result_values(result).items() if name not in ("org_id", "id")}
        await write_versioned(
            self._require_session(),
            ResultModel,
            {"org_id": result.org_id, "id": result.id},
            {**values_, "version": result.version},
            based_on=based_on,
        )

    async def many(self, org_id: uuid.UUID, result_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Result]:
        if not result_ids:
            return {}
        return {r.id: r for r in await self._where(ResultModel.org_id == org_id, ResultModel.id.in_(list(result_ids)))}

    async def list(self, org_id: uuid.UUID, query: ResultQuery, page: PageRequest) -> Page[Result]:
        """``listResults``: ``recorded_at`` descending, then id; rows of the visible projects, and rows without a
        project when ``projectless`` (``results_project_ix``)."""
        projects = list(query.visible_projects)
        if not projects and not query.projectless:
            return Page([], None)
        order = sort("recorded_at")
        after = position(page, ResultModel, org_id=org_id, sort_property="recorded_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            visible: list[Any] = []
            if projects:
                visible.append(root.project_id.in_(projects))
            if query.projectless:
                visible.append(root.project_id.is_(None))
            criteria: list[Any] = [root.org_id == org_id, or_(*visible)]
            for name in ("project_id", "item_id", "activity_id", "step_id"):
                value = getattr(query, name)
                if value is not None:
                    criteria.append(getattr(root, name) == value)
            if query.item_ids is not None:  # a board page's cards at once; none named, none answered
                criteria.append(root.item_id.in_(sorted(query.item_ids)) if query.item_ids else literal_column("false"))
            if query.step_ids is not None:  # an inbox page's step approvals at once; none named, none answered
                criteria.append(root.step_id.in_(sorted(query.step_ids)) if query.step_ids else literal_column("false"))
            if query.kind is not None:
                criteria.append(root.kind == query.kind.value)
            if query.state is not None:
                criteria.append(root.state == query.state.value)
            if query.unattributed is not None:
                criteria.append(root.session_id.is_(None) if query.unattributed else root.session_id.is_not(None))
            if query.sha is not None:
                criteria.append(root.commit_sha == query.sha)
            if query.member_id is not None:  # Result.member_id: the producer's member, else whom it acted for
                criteria.append(
                    or_(
                        root.member_id == query.member_id,
                        and_(root.member_id.is_(None), root.on_behalf_member_id == query.member_id),
                    )
                )
            if query.since is not None:
                criteria.append(root.recorded_at >= query.since)
            return statement.where(*criteria)

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        return page_of(window, _result, sort_property="recorded_at")

    async def _newest_live(self, org_id: uuid.UUID, key: Any, values_: Collection[str]) -> dict[str, Result]:
        """The newest live result per value of ``key`` (several repositories may hold one git object)."""
        if not values_:
            return {}
        statement = (
            select(ResultModel)
            .where(ResultModel.org_id == org_id, key.in_(sorted(values_)), _live())
            .ext(distinct_on(key))
            .order_by(key, ResultModel.recorded_at.desc(), ResultModel.id)
            .execution_options(populate_existing=True)
        )
        rows = list(await self._require_session().scalars(statement))
        return {getattr(row, key.key): _result(row) for row in rows}

    async def by_nodes(self, org_id: uuid.UUID, refs: Collection[NodeRef]) -> Mapping[NodeRef, Result]:
        """The live result of each ``commit:`` and ``file:`` node by its git object id (the newest when several
        repositories hold one), and the result each other result node names by its id."""
        commits = {ref.id for ref in refs if ref.type is NodeType.COMMIT}
        files = {ref.id for ref in refs if ref.type is NodeType.FILE}
        by_id: dict[uuid.UUID, list[NodeRef]] = {}
        for ref in refs:
            if ref.is_result and ref.type not in (NodeType.COMMIT, NodeType.FILE):
                by_id.setdefault(decode(ref.id, RESULT_TYPEID), []).append(ref)  # result:res_x and finding:res_x
        found: dict[NodeRef, Result] = {}
        for sha, result in (await self._newest_live(org_id, ResultModel.commit_sha, commits)).items():
            found[NodeRef(NodeType.COMMIT, sha)] = result
        for content_hash, result in (await self._newest_live(org_id, ResultModel.file_hash, files)).items():
            found[NodeRef(NodeType.FILE, content_hash)] = result
        for result_id, result in (await self.many(org_id, list(by_id))).items():
            found.update(dict.fromkeys(by_id[result_id], result))
        return found

    async def by_commit(self, org_id: uuid.UUID, sha_prefix: str, limit: int) -> Sequence[Result]:
        """Commit results whose SHA starts with the prefix, newest first (``results_commit_ix``)."""
        if not sha_prefix:
            return []
        low, high = _prefix_range(sha_prefix.lower())
        return await self._where(
            ResultModel.org_id == org_id,
            ResultModel.commit_sha >= low,
            ResultModel.commit_sha < high,
            order=[ResultModel.recorded_at.desc()],
            limit=limit,
        )

    async def by_file(
        self, org_id: uuid.UUID, *, path: str | None, content_hash: str | None, limit: int
    ) -> Sequence[Result]:
        """File results of a repository-relative path, of a blob hash, or of both, newest first."""
        if path is None and content_hash is None:
            return []
        criteria: list[Any] = [ResultModel.org_id == org_id]
        if path is not None:
            criteria.append(ResultModel.file_path == path)
        if content_hash is not None:
            criteria.append(ResultModel.file_hash == content_hash)
        return await self._where(*criteria, order=[ResultModel.recorded_at.desc()], limit=limit)

    async def newest_dataset_versions(
        self, org_id: uuid.UUID, datasets: Collection[DatasetRef]
    ) -> Mapping[DatasetRef, Result]:
        """The newest live ``dataset_version`` of each dataset by ``(recorded_at, id)``: one probe of
        ``results_dataset_ix`` per dataset (R44.5); datasets without one are absent."""
        wanted = list(dict.fromkeys(datasets))
        if not wanted:
            return {}
        key = ResultModel.dataset_key
        statement = (
            select(ResultModel)
            .where(ResultModel.org_id == org_id, key.in_([_dataset_key(d) for d in wanted]), _live())
            .ext(distinct_on(key))
            .order_by(key, ResultModel.recorded_at.desc(), ResultModel.id)
            .execution_options(populate_existing=True)
        )
        found: dict[DatasetRef, Result] = {}
        for row in await self._require_session().scalars(statement):
            result = _result(row)
            if result.details.dataset is not None:
                found[result.details.dataset] = result
        return found

    async def commit_shas_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int) -> Sequence[str]:
        """The SHAs of the session's live commit results, oldest first (``results_session_ix``)."""
        rows = await self._require_session().scalars(
            select(ResultModel.commit_sha)
            .where(
                ResultModel.org_id == org_id,
                ResultModel.session_id == session_id,
                ResultModel.commit_sha.is_not(None),
                _live(),
            )
            .order_by(ResultModel.recorded_at, ResultModel.id)
            .limit(limit)
        )
        return [sha for sha in rows if sha is not None]


# -- checks and approvals -----------------------------------------------------------------------------------------
RAN_BY = "ran_by_"
APPROVER = "approver_"


@repository
class SqlChecks(Repository[CheckModel, tuple[uuid.UUID, uuid.UUID]], CheckRepository):
    async def _checks(self, org_id: uuid.UUID, rows: Sequence[CheckModel]) -> list[Check]:
        texts = await text_fields(self._require_session(), org_id, [row.summary_text_id for row in rows])
        return [
            Check(
                id=row.id,
                org_id=row.org_id,
                result_id=row.result_id,
                command=row.command_safe,
                outcome=CheckOutcome(row.outcome),
                ran_at=row.ran_at,
                output_sha256=bytes(row.output_sha256).hex() if row.output_sha256 is not None else None,
                summary=texts[row.summary_text_id] if row.summary_text_id is not None else None,
                ran_by=attribution_of(org_id, row, prefix=RAN_BY),
                kind=row.kind,
                kind_ref=row.kind_ref,
                evidence=dict(row.evidence or {}),
                independent=bool(row.independent),
            )
            for row in rows
        ]

    async def add(self, check: Check) -> None:
        await self._require_session().execute(
            insert(CheckModel).values(
                **attribution_columns(check.ran_by, prefix=RAN_BY),
                org_id=check.org_id,
                id=check.id,
                result_id=check.result_id,
                command_safe=check.command,
                outcome=check.outcome.value,
                output_sha256=bytes.fromhex(check.output_sha256) if check.output_sha256 is not None else None,
                summary_text_id=text_id(check.summary, "checks.summary_text_id"),
                ran_at=check.ran_at,
                kind=check.kind,
                kind_ref=check.kind_ref,
                evidence=dict(check.evidence),
                independent=check.independent,
            )
        )

    async def for_results(
        self, org_id: uuid.UUID, result_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, list[Check]]:
        """Each result's checks, newest first (``checks_result_ix``); results without one are left out."""
        if not result_ids:
            return {}
        rows = list(
            await self._require_session().scalars(
                select(CheckModel)
                .where(CheckModel.org_id == org_id, CheckModel.result_id.in_(list(result_ids)))
                .order_by(CheckModel.result_id, CheckModel.ran_at.desc(), CheckModel.id)
            )
        )
        found: dict[uuid.UUID, list[Check]] = {}
        for check in await self._checks(org_id, rows):
            found.setdefault(check.result_id, []).append(check)
        return found

    async def many(self, org_id: uuid.UUID, check_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Check]:
        if not check_ids:
            return {}
        rows = list(
            await self._require_session().scalars(
                select(CheckModel).where(CheckModel.org_id == org_id, CheckModel.id.in_(list(check_ids)))
            )
        )
        return {check.id: check for check in await self._checks(org_id, rows)}


def _approver(org_id: uuid.UUID, row: ApprovalModel) -> Attribution:
    approver = attribution_of(org_id, row, prefix=APPROVER)
    if approver is None:
        raise ValueError(f"approval {row.id} has no trust: every approval is written with its whole approver")
    return approver


@repository
class SqlApprovals(Repository[ApprovalModel, tuple[uuid.UUID, uuid.UUID]], ApprovalRepository):
    async def _approvals(self, org_id: uuid.UUID, rows: Sequence[ApprovalModel]) -> list[Approval]:
        texts = await text_fields(self._require_session(), org_id, [row.reason_text_id for row in rows])
        return [
            Approval(
                id=row.id,
                org_id=row.org_id,
                target_kind=TargetKind(row.target_kind),
                target_id=row.target_id,
                verdict=Verdict(row.verdict),
                approver=_approver(org_id, row),
                created_at=row.created_at,
                covers_version=row.covers_version,
                evidence_check_ids=tuple(row.evidence_check_ids or ()),
                evidence_result_ids=tuple(row.evidence_result_ids or ()),
                reason=texts[row.reason_text_id] if row.reason_text_id is not None else None,
                self_approved_single_member=row.self_approved_single_member,
            )
            for row in rows
        ]

    async def add(self, approval: Approval) -> None:
        await self._require_session().execute(
            insert(ApprovalModel).values(
                **attribution_columns(approval.approver, prefix=APPROVER),
                org_id=approval.org_id,
                id=approval.id,
                target_kind=approval.target_kind.value,
                target_id=approval.target_id,
                verdict=approval.verdict.value,
                covers_version=approval.covers_version,
                evidence_check_ids=list(approval.evidence_check_ids),
                evidence_result_ids=list(approval.evidence_result_ids),
                reason_text_id=text_id(approval.reason, "approvals.reason_text_id"),
                self_approved_single_member=approval.self_approved_single_member,
                created_at=approval.created_at,
            )
        )

    async def for_targets(
        self, org_id: uuid.UUID, target_kind: TargetKind, target_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, list[Approval]]:
        """Each target's approvals, newest first (``approvals_target_ix``); targets without one are left out."""
        if not target_ids:
            return {}
        rows = list(
            await self._require_session().scalars(
                select(ApprovalModel)
                .where(
                    ApprovalModel.org_id == org_id,
                    ApprovalModel.target_kind == target_kind.value,
                    ApprovalModel.target_id.in_(list(target_ids)),
                )
                .order_by(ApprovalModel.target_id, ApprovalModel.created_at.desc(), ApprovalModel.id)
            )
        )
        found: dict[uuid.UUID, list[Approval]] = {}
        for approval in await self._approvals(org_id, rows):
            found.setdefault(approval.target_id, []).append(approval)
        return found

    async def many(self, org_id: uuid.UUID, approval_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Approval]:
        if not approval_ids:
            return {}
        rows = list(
            await self._require_session().scalars(
                select(ApprovalModel).where(ApprovalModel.org_id == org_id, ApprovalModel.id.in_(list(approval_ids)))
            )
        )
        return {approval.id: approval for approval in await self._approvals(org_id, rows)}


# -- findings and citations --------------------------------------------------------------------------------------
_MISSING = (CitationOutcome.GONE.value, CitationOutcome.UNREACHABLE.value)


def _citation(row: CitationModel, texts: Mapping[uuid.UUID, Any]) -> Citation:
    def text(text_id_: uuid.UUID | None) -> Any:
        return texts.get(text_id_) if text_id_ is not None else None

    return Citation(
        id=row.id,
        finding_result_id=row.finding_result_id,
        ordinal=row.ordinal,
        target=CitationTarget(uri=row.target_uri, doi=row.doi, result_id=row.target_result_id),
        retrieved_at=row.client_retrieved_at,
        quote_sha256=bytes(row.quote_sha256).hex(),
        exact=text(row.exact_text_id),
        prefix=text(row.prefix_text_id),
        suffix=text(row.suffix_text_id),
        etag=row.etag,
        last_modified=row.last_modified,
        part=row.part,
        archive_url=row.archive_url,
        archive_at=row.client_archive_at,
        latest_outcome=CitationOutcome(row.latest_outcome) if row.latest_outcome is not None else None,
        latest_check_id=row.latest_check_id,
        latest_checked_at=row.latest_checked_at,
    )


def _citation_values(org_id: uuid.UUID, citation: Citation) -> dict[str, Any]:
    target = citation.target
    return {
        "org_id": org_id,
        "id": citation.id,
        "finding_result_id": citation.finding_result_id,
        "ordinal": citation.ordinal,
        "target_uri": target.uri,
        "doi": target.doi,
        "target_result_id": target.result_id,
        "target_key": citation.target_key,
        "part": dict(citation.part) if citation.part is not None else None,
        "client_retrieved_at": citation.retrieved_at,
        "etag": citation.etag,
        "last_modified": citation.last_modified,
        "exact_text_id": text_id(citation.exact, "citations.exact_text_id"),
        "prefix_text_id": text_id(citation.prefix, "citations.prefix_text_id"),
        "suffix_text_id": text_id(citation.suffix, "citations.suffix_text_id"),
        "quote_sha256": bytes.fromhex(citation.quote_sha256),
        "archive_url": citation.archive_url,
        "client_archive_at": citation.archive_at,
        "latest_outcome": citation.latest_outcome.value if citation.latest_outcome is not None else None,
        "latest_check_id": citation.latest_check_id,
        "latest_checked_at": citation.latest_checked_at,
    }


def _cited(where: ColumnElement[bool]) -> ColumnElement[bool]:
    """A citation of the finding row in the outer query that meets ``where``."""
    return (
        select(CitationModel.id)
        .where(
            CitationModel.org_id == FindingModel.org_id,
            CitationModel.finding_result_id == FindingModel.result_id,
            where,
        )
        .exists()
    )


@repository
class SqlFindings(Repository[FindingModel, tuple[uuid.UUID, uuid.UUID]], FindingRepository):
    """Findings and their citations (R44.1, ADR 0032); a finding's result row is ``SqlResults``', written first in
    the same unit. A fact check's outcomes are insert-only rows; the latest outcome of each citation an independent
    check covered is kept on the citation, which the marks read."""

    async def add(self, finding: Finding) -> None:
        session = self._require_session()
        await session.execute(
            insert(FindingModel).values(
                org_id=finding.org_id,
                result_id=finding.id,
                statement_text_id=required_text_id(finding.statement, "findings.statement_text_id"),
                confidence=finding.confidence.value if finding.confidence is not None else None,
                topic=finding.topic,
                project_id=finding.project_id,
            )
        )
        if finding.citations:
            await session.execute(
                insert(CitationModel).values([_citation_values(finding.org_id, c) for c in finding.citations])
            )

    async def _findings(self, org_id: uuid.UUID, rows: Sequence[FindingModel]) -> list[Finding]:
        if not rows:
            return []
        session = self._require_session()
        citation_rows = list(
            await session.scalars(
                select(CitationModel)
                .where(
                    CitationModel.org_id == org_id,
                    CitationModel.finding_result_id.in_([row.result_id for row in rows]),
                )
                .order_by(CitationModel.finding_result_id, CitationModel.ordinal)
            )
        )
        texts = await unerased_text_fields(
            session,
            org_id,
            [row.statement_text_id for row in rows]
            + [text_id_ for c in citation_rows for text_id_ in (c.exact_text_id, c.prefix_text_id, c.suffix_text_id)],
        )
        cited: dict[uuid.UUID, list[Citation]] = {}
        for c in citation_rows:
            cited.setdefault(c.finding_result_id, []).append(_citation(c, texts))
        return [
            Finding(
                id=row.result_id,
                org_id=row.org_id,
                statement=texts.get(row.statement_text_id),
                project_id=row.project_id,
                confidence=Confidence(row.confidence) if row.confidence is not None else None,
                topic=row.topic,
                citations=cited.get(row.result_id, []),
            )
            for row in rows
        ]

    async def get(self, org_id: uuid.UUID, result_id: uuid.UUID) -> Finding | None:
        found = await self.many(org_id, [result_id])
        return found.get(result_id)

    async def many(self, org_id: uuid.UUID, result_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Finding]:
        if not result_ids:
            return {}
        rows = list(
            await self._require_session().scalars(
                select(FindingModel).where(FindingModel.org_id == org_id, FindingModel.result_id.in_(list(result_ids)))
            )
        )
        return {finding.id: finding for finding in await self._findings(org_id, rows)}

    async def list(self, org_id: uuid.UUID, query: FindingQuery, page: PageRequest) -> Page[Finding]:
        """``listFindings``: the result's ``recorded_at`` descending, then id, in pages; findings of the visible
        projects, and those without a project when ``projectless``."""
        projects = list(query.visible_projects)
        if not projects and not query.projectless:
            return Page([], None)
        after = position(page, ResultModel, org_id=org_id, sort_property="recorded_at")
        visible: list[ColumnElement[bool]] = []
        if projects:
            visible.append(FindingModel.project_id.in_(projects))
        if query.projectless:
            visible.append(FindingModel.project_id.is_(None))
        criteria: list[ColumnElement[bool]] = [FindingModel.org_id == org_id, or_(*visible)]
        if query.project_id is not None:
            criteria.append(FindingModel.project_id == query.project_id)
        if query.topic is not None:
            criteria.append(FindingModel.topic == query.topic)
        if query.item_id is not None:
            criteria.append(ResultModel.item_id == query.item_id)
        if query.step_id is not None:
            criteria.append(ResultModel.step_id == query.step_id)
        if query.cites is not None:
            criteria.append(_cited(CitationModel.target_key == query.cites))
        if query.mark is FindingMark.SOURCE_CHANGED:
            criteria.append(_cited(CitationModel.latest_outcome == CitationOutcome.CHANGED.value))
        elif query.mark is FindingMark.SOURCE_MISSING:
            criteria.append(_cited(CitationModel.latest_outcome.in_(_MISSING)))
        elif query.mark is FindingMark.UNCHECKED:
            criteria.append(~_cited(CitationModel.latest_outcome.is_not(None)))
        if after is not None:
            last_at, last_id = after.keys["recorded_at"], after.keys["id"]
            criteria.append(ResultModel.recorded_at <= last_at)  # starts the index range at the cursor
            criteria.append(
                or_(
                    ResultModel.recorded_at < last_at,
                    and_(ResultModel.recorded_at == last_at, FindingModel.result_id > last_id),
                )
            )
        rows = list(
            (
                await self._require_session().execute(
                    select(FindingModel, ResultModel.recorded_at)
                    .join(
                        ResultModel,
                        and_(ResultModel.org_id == FindingModel.org_id, ResultModel.id == FindingModel.result_id),
                    )
                    .where(*criteria)
                    .order_by(ResultModel.recorded_at.desc(), FindingModel.result_id)
                    .limit(page.limit + 1)
                )
            ).all()
        )
        kept = rows[: page.limit]
        items = await self._findings(org_id, [row[0] for row in kept])
        if len(rows) <= page.limit:
            return Page(items, None)
        last_row, last_at = kept[-1]
        return Page(items, Cursor((last_at.isoformat(),), last_row.result_id).encode())

    async def citations(self, org_id: uuid.UUID, citation_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Citation]:
        if not citation_ids:
            return {}
        session = self._require_session()
        rows = list(
            await session.scalars(
                select(CitationModel).where(CitationModel.org_id == org_id, CitationModel.id.in_(list(citation_ids)))
            )
        )
        texts = await unerased_text_fields(
            session, org_id, [i for c in rows for i in (c.exact_text_id, c.prefix_text_id, c.suffix_text_id)]
        )
        return {row.id: _citation(row, texts) for row in rows}

    async def record_check(
        self, org_id: uuid.UUID, check_id: uuid.UUID, outcomes: Sequence[CitationCheck], latest: Sequence[Citation]
    ) -> None:
        session = self._require_session()
        if outcomes:
            await session.execute(
                insert(CheckCitationOutcomeModel).values(
                    [
                        {
                            "org_id": org_id,
                            "check_id": check_id,
                            "citation_id": outcome.citation_id,
                            "outcome": outcome.outcome.value,
                            "observed_sha256": bytes.fromhex(outcome.observed_sha256)
                            if outcome.observed_sha256 is not None
                            else None,
                            "http_status": outcome.http_status,
                        }
                        for outcome in outcomes
                    ]
                )
            )
        for citation in latest:
            await session.execute(
                update(CitationModel)
                .where(CitationModel.org_id == org_id, CitationModel.id == citation.id)
                .values(
                    latest_outcome=citation.latest_outcome.value if citation.latest_outcome is not None else None,
                    latest_check_id=citation.latest_check_id,
                    latest_checked_at=citation.latest_checked_at,
                )
                .execution_options(synchronize_session=False)
            )


# -- the trace graph ----------------------------------------------------------------------------------------------
def _edge(row: Any) -> TraceEdge:
    return TraceEdge(
        id=row.id,
        org_id=row.org_id,
        from_ref=NodeRef(NodeType(row.from_type), row.from_id),
        relation=Relation(row.relation),
        to_ref=NodeRef(NodeType(row.to_type), row.to_id),
        entry_id=row.entry_id,
        created_at=row.created_at,
        project_id=row.project_id,
        plan_ref=row.plan_ref,
    )


@repository
class SqlTraceGraph(Repository[TraceEdgeModel, tuple[uuid.UUID, uuid.UUID]], TraceGraph):
    """Typed edges in PROV terms (ADR 0012): written once, never changed; a correction is a ``baton:retracts`` edge
    to the edge it corrects (``to_type`` ``edge``, ``to_id`` its id)."""

    async def add(self, edges: Sequence[TraceEdge]) -> None:
        """Insert the edges; one already there (``trace_edges_uq``) is kept as it is."""
        session = self._require_session()
        for edge in edges:
            await insert_if_absent(
                session,
                _table(TraceEdgeModel),
                {
                    "org_id": edge.org_id,
                    "id": edge.id,
                    "from_type": edge.from_ref.type.value,
                    "from_id": edge.from_ref.id,
                    "relation": edge.relation.value,
                    "to_type": edge.to_ref.type.value,
                    "to_id": edge.to_ref.id,
                    "plan_ref": edge.plan_ref,
                    "project_id": edge.project_id,
                    "entry_id": edge.entry_id,
                    "created_at": edge.created_at,
                },
                key=("org_id", "from_type", "from_id", "relation", "to_type", "to_id"),
            )

    async def walk(self, org_id: uuid.UUID, query: WalkQuery, page: PageRequest) -> Page[WalkStep]:
        """ADR 0012's walk: up follows edges from a node, down edges to it, both either way; at most ``hops`` deep;
        each edge once, at its smallest depth; paged by ``(depth, created_at, id)``. Retractions, retracted edges
        and edges of projects the reader may not see are never followed.

        Breadth first, one statement per depth over the nodes first reached at the depth before, so each node is
        expanded once however many edges reach it: agents, people and devices meet thousands of edges, and a walk
        that expanded a node once per edge reaching it grew with the square of a hub's edges. Edges of a depth are
        read light (id, time, far node), and only as many as the page can still take: in ``(created_at, id)``
        order, at most twice the edges it still needs and those seen at the depths before (an edge comes once from
        each side it touches the frontier on), plus one. A depth that returns that many fills the page, and the
        walk stops there, as it does before a depth once the page already holds its edges; a depth the page does
        not reach yet (before the cursor's), or one the page goes past, is read whole for the nodes it reaches.
        Only the page's edges are read whole."""
        if not query.start or query.hops < 1:
            return Page([], None)
        after = self._walk_position(page)
        session = self._require_session()
        frontier = sorted({(ref.type.value, ref.id) for ref in query.start})
        reached = set(frontier)
        seen: set[uuid.UUID] = set()
        found: list[tuple[int, dt.datetime, uuid.UUID]] = []
        needed = page.limit + 1
        for depth in range(1, query.hops + 1):
            if not frontier:
                break
            want = needed - sum(1 for position in found if after is None or position > after)
            if want <= 0:
                break  # the page is full: every edge of a deeper depth comes after it
            fresh: set[uuid.UUID] = set()
            rows: list[Any] | None = None
            if after is None or depth >= after[0]:
                at_cursor = after[1:] if after is not None and depth == after[0] else None
                bound = 2 * (want + len(seen)) + 1
                limited = list(await session.execute(self._walk_step(org_id, query, frontier, at_cursor, bound)))
                filled = len(limited) >= bound
                if filled or depth == query.hops or at_cursor is not None:
                    past = self._new_edges(depth, limited, seen)
                    found.extend(past)
                    fresh.update(edge_id for _, _, edge_id in past)
                    if filled or depth == query.hops:
                        break
                else:
                    rows = limited  # fewer than the bound: every edge of the depth
            if rows is None:
                rows = list(await session.execute(self._walk_step(org_id, query, frontier)))
            new = self._new_edges(depth, rows, seen)
            if after is None or depth != after[0]:
                found.extend(new)  # at the cursor's depth, the edges read whole here lie at or before it
            fresh.update(edge_id for _, _, edge_id in new)
            following = {(row.node_type, row.node_id) for row in rows if row.id in fresh} - reached
            reached |= following
            frontier = sorted(following)
        ordered = sorted(position for position in found if after is None or position > after)[: page.limit + 1]
        if not ordered:
            return Page([], None)
        edges = _table(TraceEdgeModel)
        stored = {
            row.id: _edge(row)
            for row in await session.execute(
                select(edges).where(edges.c.org_id == org_id, edges.c.id.in_([edge_id for _, _, edge_id in ordered]))
            )
        }
        steps = [WalkStep(stored[edge_id], depth) for depth, _, edge_id in ordered[: page.limit]]
        if len(ordered) <= page.limit:
            return Page(steps, None)
        last = steps[-1]
        return Page(steps, Cursor((last.depth, last.edge.created_at.isoformat()), last.edge.id).encode())

    @staticmethod
    def _new_edges(depth: int, rows: Sequence[Any], seen: set[uuid.UUID]) -> list[tuple[int, dt.datetime, uuid.UUID]]:
        """The edges of a depth's rows not seen at a depth before, each once; marks them seen."""
        new: dict[uuid.UUID, dt.datetime] = {}
        for row in rows:
            if row.id not in seen:
                new.setdefault(row.id, row.created_at)
        seen.update(new)
        return [(depth, created_at, edge_id) for edge_id, created_at in new.items()]

    @staticmethod
    def _walk_step(
        org_id: uuid.UUID,
        query: WalkQuery,
        frontier: Sequence[tuple[str, str]],
        after: tuple[dt.datetime, uuid.UUID] | None = None,
        limit: int | None = None,
    ) -> Any:
        """The edges of one depth: those at the near side of a frontier node, with the node at their far side;
        with ``after``, only those past that ``(created_at, id)``, and with ``limit``, the first that many in that
        order. The frontier arrives as two arrays (a hub's thousands of nodes, never one parameter each)."""
        edges = _table(TraceEdgeModel)
        retracted = select(edges.c.to_id).where(
            edges.c.org_id == org_id, edges.c.relation == RETRACTS, edges.c.to_type == literal(EDGE)
        )
        nodes = (
            func.unnest(
                literal([node_type for node_type, _ in frontier], ARRAY(Text)),
                literal([node_id for _, node_id in frontier], ARRAY(Text)),
            )
            .table_valued(column("node_type", Text), column("node_id", Text))
            .render_derived(name="frontier")
        )
        visible: list[Any] = [edges.c.project_id.is_(None)]
        if query.visible_projects:
            visible.append(edges.c.project_id.in_(sorted(query.visible_projects)))

        def side(near: str, far: str) -> Any:
            criteria: list[Any] = [
                edges.c.org_id == org_id,
                edges.c.relation != RETRACTS,
                or_(*visible),
                cast(edges.c.id, Text).not_in(retracted),
            ]
            if query.relations:
                criteria.append(edges.c.relation.in_(sorted(relation.value for relation in query.relations)))
            if after is not None:
                created_at, edge_id = after
                criteria.append(
                    or_(
                        edges.c.created_at > created_at,
                        and_(edges.c.created_at == created_at, edges.c.id > edge_id),
                    )
                )
            return (
                select(
                    edges.c.id,
                    edges.c.created_at,
                    edges.c[f"{far}_type"].label("node_type"),
                    edges.c[f"{far}_id"].label("node_id"),
                )
                .select_from(
                    nodes.join(
                        edges,
                        and_(edges.c[f"{near}_type"] == nodes.c.node_type, edges.c[f"{near}_id"] == nodes.c.node_id),
                    )
                )
                .where(*criteria)
            )

        sides = {
            Direction.UP: [side("from", "to")],
            Direction.DOWN: [side("to", "from")],
            Direction.BOTH: [side("from", "to"), side("to", "from")],
        }[query.direction]
        step = (union_all(*sides) if len(sides) > 1 else sides[0]).subquery("step")
        ordered = select(step).order_by(step.c.created_at, step.c.id)
        return ordered.limit(limit) if limit is not None else ordered

    @staticmethod
    def _walk_position(page: PageRequest) -> tuple[int, dt.datetime, uuid.UUID] | None:
        if page.after is None:
            return None
        keys, edge_id = page.after.keys, page.after.id
        if edge_id is None or len(keys) != 2 or not isinstance(keys[0], int) or not isinstance(keys[1], str):
            raise _invalid_cursor()
        try:
            created_at = dt.datetime.fromisoformat(keys[1])
        except ValueError as error:
            raise _invalid_cursor() from error
        if created_at.tzinfo is None:
            raise _invalid_cursor()
        return keys[0], created_at, edge_id


# -- active intervals ---------------------------------------------------------------------------------------------
def _interval(row: ActiveIntervalModel) -> ActiveInterval:
    period = row.period
    if period.lower is None or period.upper is None:
        raise ValueError(f"active interval {row.id} has an unbounded period")
    return ActiveInterval(
        id=row.id,
        org_id=row.org_id,
        session_id=row.session_id,
        agent_id=row.agent_id,
        member_id=row.member_id,
        context=WorkContext(
            project_id=row.project_id, item_id=row.item_id, activity_id=row.activity_id, step_id=row.step_id
        ),
        start=period.lower,
        end=period.upper,
        last_event_at=row.last_event_at,
    )


def _interval_values(interval: ActiveInterval) -> dict[str, Any]:
    return {
        "session_id": interval.session_id,
        "member_id": interval.member_id,
        "agent_id": interval.agent_id,
        "project_id": interval.context.project_id,
        "item_id": interval.context.item_id,
        "activity_id": interval.context.activity_id,
        "step_id": interval.context.step_id,
        "period": Range(interval.start, interval.end, bounds="[)"),
        "last_event_at": interval.last_event_at,
    }


@repository
class SqlIntervals(Repository[ActiveIntervalModel, tuple[uuid.UUID, uuid.UUID]], IntervalStore):
    """Active stretches of sessions (R36.1); a session's never overlap (``active_intervals_no_overlap``)."""

    async def around(
        self, org_id: uuid.UUID, session_id: uuid.UUID, at: dt.datetime
    ) -> tuple[ActiveInterval | None, ActiveInterval | None]:
        """The session's interval starting at or before ``at`` and the next one after it, both ``FOR UPDATE``."""
        session = self._require_session()
        start = func.lower(ActiveIntervalModel.period)
        mine = [ActiveIntervalModel.org_id == org_id, ActiveIntervalModel.session_id == session_id]
        current = await session.scalar(
            select(ActiveIntervalModel)
            .where(*mine, start <= at)
            .order_by(start.desc())
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        following = await session.scalar(
            select(ActiveIntervalModel)
            .where(*mine, start > at)
            .order_by(start)
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (
            _interval(current) if current is not None else None,
            _interval(following) if following is not None else None,
        )

    async def add(self, interval: ActiveInterval) -> None:
        await self._require_session().execute(
            insert(ActiveIntervalModel).values(org_id=interval.org_id, id=interval.id, **_interval_values(interval))
        )

    async def save(self, interval: ActiveInterval) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        result = await self._require_session().execute(
            update(ActiveIntervalModel)
            .where(ActiveIntervalModel.org_id == interval.org_id, ActiveIntervalModel.id == interval.id)
            .values(**_interval_values(interval))
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise LookupError(f"active interval {interval.id} does not exist")

    async def overlapping(
        self, org_id: uuid.UUID, query: IntervalQuery, start: dt.datetime, end: dt.datetime
    ) -> Sequence[ActiveInterval]:
        """Intervals that overlap ``[start, end)`` and match the query, by start then id."""
        if start >= end:
            return []
        model = ActiveIntervalModel
        criteria: list[Any] = [model.org_id == org_id, model.period.overlaps(Range(start, end, bounds="[)"))]
        for name in ("session_id", "activity_id", "agent_id"):
            value = getattr(query, name)
            if value is not None:
                criteria.append(getattr(model, name) == value)
        for name, ids in (
            ("step_id", query.step_ids),
            ("item_id", query.item_ids),
            ("member_id", query.member_ids),
            ("project_id", query.project_ids),
        ):
            if ids is not None:
                if not ids:
                    return []
                criteria.append(getattr(model, name).in_(sorted(ids)))
        rows = await self._require_session().scalars(
            select(model).where(*criteria).order_by(func.lower(model.period), model.id)
        )
        return [_interval(row) for row in rows]


IMPORTED_TARGETS_MAX = 501
"""A ``walkTrace`` page: at most 500 nodes, and its start; ``baton_imported_checks`` reads nothing past it."""

_IMPORTED_CHECKS = text(
    "SELECT target, hash_checked, link_checked FROM baton.baton_imported_checks(:targets)"
).bindparams(bindparam("targets", type_=ARRAY(Text)))


@repository
class SqlImportedChecks(Repository[TraceEdgeModel, tuple[uuid.UUID, uuid.UUID]], ImportedChecks):
    """The checks of the imported devkit audit records by the item or plan they target (D364), through
    ``baton.baton_imported_checks`` (0054): it reads the journal's ``imported.audit_record`` entries as
    ``baton_search``, on their target index, inside the organization the unit set (``->>`` is not leakproof, so the
    tenant policy would read every one of the organization's records). It writes nothing."""

    async def imported_checks(self, org_id: uuid.UUID, targets: Collection[str]) -> Mapping[str, tuple[bool, bool]]:
        wanted = sorted(set(targets))
        if not wanted:
            return {}
        if len(wanted) > IMPORTED_TARGETS_MAX:
            raise ValueError(f"{len(wanted)} targets: a read of imported checks takes at most {IMPORTED_TARGETS_MAX}")
        rows = await self._require_session().execute(_IMPORTED_CHECKS, {"targets": wanted})
        return {row.target: (bool(row.hash_checked), bool(row.link_checked)) for row in rows}
