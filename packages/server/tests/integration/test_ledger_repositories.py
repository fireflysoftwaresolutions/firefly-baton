"""The ledger context's repositories against its ports, in units of a started pyfly context, on the real schema:
results with their whole producer, one live result per natural key, listed and found by commit, file and session;
checks and approvals; the trace graph's walk; and the active intervals time is measured from.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext
from sqlalchemy import text

from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.ledger.adapters.persistence.ledger import (
    SqlApprovals,
    SqlChecks,
    SqlFindings,
    SqlIntervals,
    SqlResults,
    SqlTraceGraph,
)
from baton_server.ledger.application.ports import (
    ApprovalRepository,
    CheckRepository,
    FindingMark,
    FindingQuery,
    FindingRepository,
    IntervalQuery,
    IntervalStore,
    ResultQuery,
    ResultRepository,
    TraceEdge,
    TraceGraph,
    WalkQuery,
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
    quote_sha256,
)
from baton_server.ledger.domain.refs import Direction, NodeRef, NodeType, Relation
from baton_server.ledger.domain.results import (
    CheckOutcome,
    DatasetRef,
    KindDefinition,
    Result,
    ResultDetails,
    ResultKind,
    ResultSource,
    ResultState,
)
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.units import in_unit, slice_of

REPOSITORIES = (SqlResults, SqlChecks, SqlApprovals, SqlTraceGraph, SqlIntervals, SqlFindings)
T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
# What the built-in kinds' registry documents decide (contracts/schemas/result-kinds/).
COMMIT = KindDefinition("baton:result-kind/commit@1", "commit:{repository}:{sha}")
FILE = KindDefinition("baton:result-kind/file@1", "file:{repository}:{path}:{content_hash}")
DATASET = KindDefinition(
    "baton:result-kind/dataset_version@1", "dsv:{dataset.namespace}/{dataset.name}@{tool}:{tool_ref}"
)

results = SqlResults()
findings = SqlFindings()
checks = SqlChecks()
approvals = SqlApprovals()
graph = SqlTraceGraph()
intervals = SqlIntervals()
texts = TextRepository()


@pytest.fixture
async def ledger(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, TextRepository, pool_size=4) as context:
        yield context


KINDS = (
    ("result-kind", "commit"),
    ("result-kind", "file"),
    ("result-kind", "dataset_version"),
    ("result-kind", "finding"),
    ("check-kind", "fact_check"),
)


@pytest.fixture(autouse=True)
async def registered_kinds(baton: Any, organization: Any) -> None:
    """The registry versions the results and checks below follow, as the registry stores them for an organization."""
    async with baton.transaction("baton_app", organization.id) as connection:
        for kind, name in KINDS:
            await connection.execute(
                "INSERT INTO baton.schema_documents (org_id, ref, namespace, kind, name, version, title, document, "
                "digest) VALUES ($1, $2, 'baton', $3, $4, 1, $4, '{}', sha256('{}'::bytea))",
                organization.id,
                f"baton:{kind}/{name}@1",
                kind,
                name,
            )


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "ledger")


async def run(org: Any, work: Any) -> Any:
    return await in_unit(settings(org), work)


async def stored(org: Any, field: str, body: str) -> TextField:
    text = StoredText.commit(uuid.uuid4(), TextField(field, body, org.member_id))
    await texts.add(org.id, text)
    return TextField(field, body, org.member_id, text_id=text.id, commitment=text.commitment)


async def session_in(baton: Any, org: Any) -> uuid.UUID:
    session_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id, device_id) "
            "VALUES ($1, $2, $3, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', $4, $5)",
            org.id,
            session_id,
            org.agent_id,
            org.member_id,
            org.device_id,
        )
    return session_id


async def step_in(baton: Any, org: Any, session_id: uuid.UUID) -> uuid.UUID:
    run_id, step_id, goal = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'goal', $3, 'a goal', $4, $5)",
            org.id,
            goal,
            org.member_id,
            b"s" * 16,
            b"c" * 32,
        )
        await connection.execute(
            "INSERT INTO progress_runs (org_id, id, session_id, owner_member_id, goal_text_id, mode) "
            "VALUES ($1, $2, $3, $4, $5, 'auto')",
            org.id,
            run_id,
            session_id,
            org.member_id,
            goal,
        )
        await connection.execute(
            "INSERT INTO run_steps (org_id, id, run_id, number, name) VALUES ($1, $2, $3, 1, 'collect')",
            org.id,
            step_id,
            run_id,
        )
    return step_id


def producer_of(org: Any, session_id: uuid.UUID | None = None, **changes: Any) -> Attribution:
    values: dict[str, Any] = {
        "org_id": org.id,
        "trust": TrustLevel.GIT_HOOK,
        "member_id": org.member_id,
        "agent_id": org.agent_id,
        "device_id": org.device_id,
        "device_label": None,
        "session_id": session_id,
    }
    values.update(changes)
    return Attribution(**values)


def sha_of(number: int) -> str:
    return f"{number:040x}"


def commit(org: Any, number: int, *, repository: uuid.UUID | None = None, at: int = 0, **changes: Any) -> Result:
    details = ResultDetails(repository=repository or org.source_id, sha=changes.pop("sha", sha_of(number)))
    result_id = uuid.UUID(int=number, version=4)
    values: dict[str, Any] = {
        "id": result_id,
        "org_id": org.id,
        "kind": ResultKind.COMMIT,
        "kind_ref": COMMIT.ref,
        "natural_key": details.natural_key(ResultKind.COMMIT, COMMIT, result_id),
        "source": ResultSource.OBSERVED,
        "details": details,
        "recorded_at": T0 + dt.timedelta(minutes=at or number),
        "project_id": org.project_id,
        "producer": producer_of(org),
    }
    values.update(changes)
    return Result(**values)


def a_file(org: Any, number: int, path: str, content_hash: str) -> Result:
    details = ResultDetails(repository=org.source_id, path=path, content_hash=content_hash)
    result_id = uuid.UUID(int=number, version=4)
    return Result(
        id=result_id,
        org_id=org.id,
        kind=ResultKind.FILE,
        kind_ref=FILE.ref,
        natural_key=details.natural_key(ResultKind.FILE, FILE, result_id),
        source=ResultSource.OBSERVED,
        details=details,
        recorded_at=T0 + dt.timedelta(minutes=number),
        project_id=org.project_id,
        producer=producer_of(org),
    )


def dataset_version(org: Any, number: int, dataset: DatasetRef, *, at: int, **changes: Any) -> Result:
    details = ResultDetails(dataset=dataset, tool="lakefs", tool_ref=f"commit-{number}")
    result_id = uuid.UUID(int=number, version=4)
    values: dict[str, Any] = {
        "id": result_id,
        "org_id": org.id,
        "kind": ResultKind.DATASET_VERSION,
        "kind_ref": DATASET.ref,
        "natural_key": details.natural_key(ResultKind.DATASET_VERSION, DATASET, result_id),
        "source": ResultSource.REPORTED,
        "details": details,
        "recorded_at": T0 + dt.timedelta(minutes=at),
        "project_id": org.project_id,
        "producer": producer_of(org),
    }
    values.update(changes)
    return Result(**values)


async def add_all(org: Any, *made: Result) -> list[bool]:
    async def add() -> list[bool]:
        return [await results.add_unless_live(result) for result in made]

    return await run(org, add)


def test_the_context_binds_every_ledger_port_to_its_repository(ledger: ApplicationContext) -> None:
    ports = {
        ResultRepository: SqlResults,
        CheckRepository: SqlChecks,
        ApprovalRepository: SqlApprovals,
        TraceGraph: SqlTraceGraph,
        IntervalStore: SqlIntervals,
        FindingRepository: SqlFindings,
    }
    assert {port: type(ledger.get_bean(port)) for port in ports} == ports


async def test_a_natural_key_has_one_live_result_and_a_superseded_one_makes_room(
    baton: Any, ledger: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    producer = producer_of(organization, session_id, device_label=DeviceLabel.CONNECTOR, trust=TrustLevel.MCP_CONNECTOR)
    first = commit(organization, 1, producer=producer, claim_id=uuid.uuid4(), fencing_token=7)
    again = dataclasses.replace(first, id=uuid.uuid4())
    assert await add_all(organization, first, again) == [True, False]
    found = await run(organization, lambda: results.get(organization.id, first.id))
    assert (found.producer, found.details, found.fencing_token, found.kind_ref) == (
        producer,
        first.details,
        7,
        COMMIT.ref,
    )
    found.state, found.superseded_by_result_id, found.version = ResultState.SUPERSEDED, again.id, 2

    async def supersede() -> bool:  # as the service does: the old row names its successor before it is inserted
        await results.save(found, based_on=1)
        return await results.add_unless_live(again)

    assert await run(organization, supersede) is True
    with pytest.raises(StaleVersion):
        await run(organization, lambda: results.save(found, based_on=1))
    live = await run(organization, lambda: results.get_live(organization.id, first.natural_key))
    assert live.id == again.id


async def test_results_are_listed_newest_first_within_what_the_reader_may_see_and_filtered(
    baton: Any, ledger: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    helper = uuid.uuid4()
    step_id = await step_in(baton, organization, session_id)
    made = [
        commit(organization, 1, producer=producer_of(organization, session_id, on_behalf_of=helper)),
        commit(organization, 2, project_id=None, step_id=step_id),
        commit(organization, 3, producer=producer_of(organization, member_id=None, on_behalf_of=helper)),
        dataclasses.replace(
            a_file(organization, 4, "src/app.py", sha_of(40)), recorded_at=T0 + dt.timedelta(minutes=3)
        ),
    ]
    await add_all(organization, *made)
    visible = ResultQuery(visible_projects=frozenset({organization.project_id}))

    async def listed(**filters: Any) -> list[list[int]]:
        query = dataclasses.replace(visible, **filters)
        pages, cursor = [], None
        while True:
            page = await run(
                organization, lambda cursor=cursor: results.list(organization.id, query, PageRequest.of(2, cursor))
            )
            pages.append([result.id.int & 0xFF for result in page.items])
            if page.next_cursor is None:
                return pages
            cursor = page.next_cursor

    assert await listed() == [[3, 4], [2, 1]]  # 3 and 4 share their time: the id breaks the tie
    assert await listed(projectless=False) == [[3, 4], [1]]
    assert await listed(kind=ResultKind.FILE) == [[4]]
    assert await listed(unattributed=True) == [[3, 4], [2]]
    assert await listed(unattributed=False) == [[1]]
    assert await listed(sha=sha_of(2)) == [[2]]
    assert await listed(member_id=helper) == [[3]]  # whom it acted for only when no member made it (1 is Ana's)
    assert await listed(since=T0 + dt.timedelta(minutes=3)) == [[3, 4]]
    assert await listed(step_id=step_id) == [[2]]
    nothing = ResultQuery(visible_projects=frozenset(), projectless=False)
    assert (await run(organization, lambda: results.list(organization.id, nothing, PageRequest()))).items == []


async def test_the_commits_a_push_brought_are_listed_or_left_out_by_their_marker_and_by_the_first_versions_shape(
    baton: Any, ledger: Any, organization: Any
) -> None:
    """A commit a push brought says ``pushed``; one of the commit kind's first version, recorded before that marker,
    has the shape a push gave it then. The query finds exactly the commits ``Result.brought_by_push`` names, and
    leaves out only those: not an empty first commit a hook recorded outside any session, not a hooked commit of the
    first version, not a commit an agent recorded with no resolution, not a file."""
    second = "baton:result-kind/commit@2"
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.schema_documents (org_id, ref, namespace, kind, name, version, title, document, "
            "digest) VALUES ($1, $2, 'baton', 'result-kind', 'commit', 2, 'commit', '{}', sha256('{}'::bytea))",
            organization.id,
            second,
        )

    def details(number: int, **fields: Any) -> ResultDetails:
        return ResultDetails(repository=organization.source_id, sha=sha_of(number), **fields)

    made = [
        commit(organization, 21, kind_ref=second, details=details(21, session_resolution="pushed", paths_changed=0)),
        commit(organization, 22, details=details(22, session_resolution="none", paths_changed=0)),
        commit(organization, 23, kind_ref=second, details=details(23, session_resolution="none", paths_changed=0)),
        commit(organization, 24, details=details(24, session_resolution="none", parents=(sha_of(22),))),
        commit(organization, 25, kind_ref=second),
        dataclasses.replace(a_file(organization, 26, "notes/pricing.md", sha_of(46)), recorded_at=T0),
    ]
    await add_all(organization, *made)
    visible = ResultQuery(visible_projects=frozenset({organization.project_id}))

    async def listed(pushed: bool) -> list[int]:
        query = dataclasses.replace(visible, brought_by_push=pushed)
        page = await run(organization, lambda: results.list(organization.id, query, PageRequest.of(50, None)))
        return [result.id.int & 0xFF for result in page.items]

    assert [result.id.int & 0xFF for result in made if result.brought_by_push] == [21, 22]
    assert (await listed(True), await listed(False)) == ([22, 21], [25, 24, 23, 26])


async def test_results_of_several_items_are_listed_in_one_read(baton: Any, ledger: Any, organization: Any) -> None:
    items = [uuid.uuid4() for _ in range(3)]
    async with baton.transaction("baton_app", organization.id) as connection:
        for number, item in enumerate(items, start=1):
            await connection.execute(
                "INSERT INTO work_items (org_id, id, human_id, project_id, type, title, state) "
                "VALUES ($1, $2, $3, $4, 'task', 'Interview notes', 'in_progress')",
                organization.id,
                item,
                f"T-{number:012d}",
                organization.project_id,
            )
    made = [
        commit(organization, 11, item_id=items[0]),
        commit(organization, 12, item_id=items[1]),
        commit(organization, 13),
    ]
    await add_all(organization, *made)
    visible = ResultQuery(visible_projects=frozenset({organization.project_id}))

    async def listed(item_ids: frozenset[uuid.UUID]) -> list[int]:
        query = dataclasses.replace(visible, item_ids=item_ids)
        page = await run(organization, lambda: results.list(organization.id, query, PageRequest(limit=50)))
        return sorted(result.id.int & 0xFF for result in page.items)

    assert await listed(frozenset(items)) == [11, 12]  # the third item has none; the result without an item is out
    assert await listed(frozenset({items[1]})) == [12]
    assert await listed(frozenset()) == []  # none named, none answered


async def test_results_are_found_by_node_commit_prefix_file_and_session(
    baton: Any, ledger: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    fork = uuid.uuid4()  # another repository holding the same commit
    shared = "ab" + "c" * 38
    original = commit(organization, 1, sha=shared, producer=producer_of(organization, session_id))
    copy = commit(organization, 2, sha=shared, repository=fork)  # the same commit pushed to a fork, later
    other = commit(organization, 3, sha="ab" + "d" * 38, producer=producer_of(organization, session_id))
    unrelated = commit(organization, 4, sha="f" * 40)
    file = a_file(organization, 5, "src/app.py", "e" * 40)
    rewritten = commit(  # the session's commit a rewrite replaced: never listed among its live commits
        organization, 6, sha="1" * 40, state=ResultState.SUPERSEDED, producer=producer_of(organization, session_id)
    )
    await add_all(organization, original, copy, other, unrelated, file, rewritten)

    async def reads() -> tuple[Any, ...]:
        refs = [
            NodeRef(NodeType.COMMIT, shared),
            NodeRef(NodeType.FILE, "e" * 40),
            NodeRef.of(NodeType.RESULT, other.id),
        ]
        return (
            {str(ref): result.id for ref, result in (await results.by_nodes(organization.id, refs)).items()},
            [r.id for r in await results.by_commit(organization.id, "abc", 10)],
            [r.id for r in await results.by_commit(organization.id, "ab", 10)],
            [r.id for r in await results.by_commit(organization.id, "ab", 1)],
            [r.id for r in await results.by_file(organization.id, path="src/app.py", content_hash=None, limit=5)],
            [r.id for r in await results.by_file(organization.id, path=None, content_hash="0" * 40, limit=5)],
            await results.commit_shas_of_session(organization.id, session_id, 10),
        )

    nodes, abc, ab, ab_one, by_path, by_hash, shas = await run(organization, reads)
    assert nodes == {
        f"commit:{shared}": copy.id,
        f"file:{'e' * 40}": file.id,
        str(NodeRef.of(NodeType.RESULT, other.id)): other.id,
    }
    assert (abc, ab, ab_one) == ([copy.id, original.id], [other.id, copy.id, original.id], [other.id])
    assert (by_path, by_hash, shas) == ([file.id], [], [shared, "ab" + "d" * 38])


async def test_checks_and_approvals_keep_who_ran_and_approved_them_and_list_newest_first(
    baton: Any, ledger: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    result = commit(organization, 1)
    await add_all(organization, result)
    ran_by = producer_of(organization, session_id, trust=TrustLevel.DEVICE_CLI, lane_id=uuid.uuid4())

    async def write() -> tuple[list[Check], list[Approval]]:
        made_checks = [
            Check(
                uuid.uuid4(),
                organization.id,
                result.id,
                "pytest",
                outcome,
                T0 + dt.timedelta(minutes=n),
                output_sha256="ab" * 32 if n else None,
                summary=await stored(organization, "summary", f"run {n}") if n else None,
                ran_by=ran_by if n else None,
            )
            for n, outcome in enumerate((CheckOutcome.FAILED, CheckOutcome.PASSED))
        ]
        # a check of a registry kind: its kind key where the command goes, its evidence, and independent
        made_checks.append(
            Check(
                uuid.uuid4(),
                organization.id,
                result.id,
                "fact_check",
                CheckOutcome.PARTIAL,
                T0 + dt.timedelta(minutes=2),
                ran_by=ran_by,
                kind="fact_check",
                kind_ref="baton:check-kind/fact_check@1",
                evidence={"citations_checked": 1, "citations_total": 2},
                independent=True,
            )
        )
        for check in made_checks:
            await checks.add(check)
        made_approvals = [
            Approval(
                uuid.uuid4(),
                organization.id,
                TargetKind.RESULT,
                result.id,
                verdict,
                producer_of(organization, session_id, trust=TrustLevel.CONSOLE),
                T0 + dt.timedelta(minutes=n),
                evidence_check_ids=(made_checks[1].id,),
                reason=await stored(organization, "reason", "not yet") if verdict is Verdict.REJECTED else None,
            )
            for n, verdict in enumerate((Verdict.REJECTED, Verdict.APPROVED))
        ]
        made_approvals.append(  # a step that requires no check is approved against the results it produced (D124)
            Approval(
                uuid.uuid4(),
                organization.id,
                TargetKind.STEP,
                result.id,
                Verdict.APPROVED,
                producer_of(organization, session_id, trust=TrustLevel.CONSOLE),
                T0 + dt.timedelta(minutes=3),
                evidence_result_ids=(result.id,),
            )
        )
        for approval in made_approvals:
            await approvals.add(approval)
        return made_checks, made_approvals

    made_checks, made_approvals = await run(organization, write)

    async def reads() -> tuple[Any, ...]:
        return (
            await checks.for_results(organization.id, [result.id, uuid.uuid4()]),
            await checks.many(organization.id, [made_checks[1].id]),
            await approvals.for_targets(organization.id, TargetKind.RESULT, [result.id]),
            await approvals.for_targets(organization.id, TargetKind.ITEM, [result.id]),
            await approvals.for_targets(organization.id, TargetKind.STEP, [result.id]),
        )

    by_result, many, by_target, other_kind, by_step = await run(organization, reads)
    fact, newest = by_result[result.id][0], by_result[result.id][1]
    assert [c.id for c in by_result[result.id]] == [made_checks[2].id, made_checks[1].id, made_checks[0].id]
    assert (fact.kind, fact.kind_ref, fact.evidence, fact.independent, fact.command) == (
        "fact_check",
        "baton:check-kind/fact_check@1",
        {"citations_checked": 1, "citations_total": 2},
        True,
        "fact_check",
    )
    assert (newest.kind, newest.independent, newest.evidence) == ("tests", False, {})
    assert (newest.ran_by, newest.summary.text, newest.output_sha256) == (ran_by, "run 1", "ab" * 32)
    assert (by_result[result.id][2].ran_by, many[made_checks[1].id].outcome) == (None, CheckOutcome.PASSED)
    assert [a.verdict for a in by_target[result.id]] == [Verdict.APPROVED, Verdict.REJECTED]
    rejected = by_target[result.id][1]
    assert (rejected.reason.text, rejected.evidence_check_ids, rejected.approver) == (
        "not yet",
        (made_checks[1].id,),
        made_approvals[0].approver,
    )
    assert other_kind == {}
    assert [(a.evidence_result_ids, a.evidence_check_ids) for a in by_step[result.id]] == [((result.id,), ())]


async def test_the_newest_live_version_of_each_dataset_is_found_by_the_dataset_alone(
    ledger: Any, organization: Any
) -> None:
    orders = DatasetRef("s3://lake", "sales.orders")
    december = DatasetRef("s3://lake", "sales.orders", (("day", "2026-12-20"),))  # a partition is another dataset
    customers = DatasetRef("s3://lake", "crm.customers")  # never versioned
    replaced = dataset_version(organization, 4, orders, at=5)
    await add_all(
        organization,
        dataset_version(organization, 1, orders, at=1),
        dataset_version(organization, 2, orders, at=3),
        dataset_version(organization, 3, december, at=2),
        replaced,
    )
    replaced.state, replaced.version = ResultState.SUPERSEDED, 2  # the newest one was superseded: no longer live
    await run(organization, lambda: results.save(replaced, based_on=1))

    found = await run(
        organization, lambda: results.newest_dataset_versions(organization.id, [orders, december, customers])
    )
    assert {dataset: result.id.int & 0xFF for dataset, result in found.items()} == {orders: 2, december: 3}
    assert found[december].details.dataset == december
    assert await run(organization, lambda: results.newest_dataset_versions(organization.id, [])) == {}


FINDING = KindDefinition("baton:result-kind/finding@1")


async def finding_in(
    org: Any,
    number: int,
    *,
    at: int,
    targets: list[CitationTarget],
    project_id: uuid.UUID | bool | None = True,
    topic: str | None = None,
    step_id: uuid.UUID | None = None,
    quotes: bool = True,
) -> Finding:
    """A finding's result row and its finding, as the ledger records them in one unit."""
    result_id = uuid.UUID(int=number, version=4)
    project = org.project_id if project_id is True else project_id or None
    details = ResultDetails()
    result = Result(
        id=result_id,
        org_id=org.id,
        kind=ResultKind.FINDING,
        kind_ref=FINDING.ref,
        natural_key=details.natural_key(ResultKind.FINDING, FINDING, result_id),
        source=ResultSource.REPORTED,
        details=details,
        recorded_at=T0 + dt.timedelta(minutes=at),
        project_id=project,
        step_id=step_id,
        producer=producer_of(org),
    )

    async def record() -> Finding:
        await results.add_unless_live(result)
        made = Finding(
            id=result_id,
            org_id=org.id,
            statement=await stored(org, "statement", f"finding {number}"),
            project_id=project,
            confidence=Confidence.MEDIUM,
            topic=topic,
        )
        for ordinal, target in enumerate(targets, start=1):
            passage = f"passage {number}.{ordinal}"
            made.citations.append(
                Citation(
                    id=uuid.UUID(int=number * 100 + ordinal, version=4),
                    finding_result_id=result_id,
                    ordinal=ordinal,
                    target=target,
                    retrieved_at=T0 - dt.timedelta(days=ordinal),
                    quote_sha256=quote_sha256(passage),
                    exact=await stored(org, "quote", passage) if quotes else None,
                    prefix=await stored(org, "quote", "before") if quotes else None,
                    suffix=None,
                    etag='"v1"' if ordinal == 1 else None,
                    part={"kind": "section", "label": "Results"} if ordinal == 1 else None,
                    archive_url="https://web.archive.org/web/2026/x" if ordinal == 1 else None,
                    archive_at=T0 if ordinal == 1 else None,
                )
            )
        await findings.add(made)
        return made

    return await run(org, record)


REPORT = CitationTarget.of(uri="https://example.org/energy/report-2026.pdf")
PAPER = CitationTarget.of(doi="10.1016/j.energy.2025.01.002")


async def test_a_finding_keeps_its_citations_in_order_and_an_erased_quote_reads_as_none(
    baton: Any, ledger: Any, organization: Any
) -> None:
    dataset = dataset_version(organization, 50, DatasetRef("s3://lake", "grid.load"), at=1)
    await add_all(organization, dataset)
    by_result = CitationTarget.of(result=dataset.id)
    made = await finding_in(organization, 1, at=2, targets=[REPORT, PAPER, by_result], topic="question:grid load")

    found = await run(organization, lambda: findings.get(organization.id, made.id))
    assert (found.statement.text, found.confidence, found.topic, found.project_id) == (
        "finding 1",
        Confidence.MEDIUM,
        "question:grid load",
        organization.project_id,
    )
    assert [(c.ordinal, c.target, c.target_key) for c in found.citations] == [
        (1, REPORT, "https://example.org/energy/report-2026.pdf"),
        (2, PAPER, "doi:10.1016/j.energy.2025.01.002"),
        (3, by_result, f"result:{dataset.id}"),
    ]
    first = found.citations[0]
    assert (first.exact.text, first.prefix.text, first.suffix, first.quote_sha256) == (
        "passage 1.1",
        "before",
        None,
        quote_sha256("passage 1.1"),
    )
    assert (first.etag, first.part, first.archive_url, first.archive_at, first.retrieved_at) == (
        '"v1"',
        {"kind": "section", "label": "Results"},
        "https://web.archive.org/web/2026/x",
        T0,
        T0 - dt.timedelta(days=1),
    )

    async with baton.transaction("baton_app", organization.id) as connection:  # the quote is erased (D89)
        await connection.execute(
            "UPDATE texts SET body = NULL, salt = NULL, erased_at = now() WHERE org_id = $1 AND id = $2",
            organization.id,
            stored_quote_id(made),
        )
    erased = await run(organization, lambda: findings.get(organization.id, made.id))
    assert (erased.citations[0].exact, erased.citations[0].prefix.text, erased.statement.text) == (
        None,
        "before",
        "finding 1",
    )
    citation_ids = [c.id for c in made.citations[1:]]
    by_id = await run(organization, lambda: findings.citations(organization.id, [*citation_ids, uuid.uuid4()]))
    assert {cid: (c.finding_result_id, c.ordinal) for cid, c in by_id.items()} == {
        citation_ids[0]: (made.id, 2),
        citation_ids[1]: (made.id, 3),
    }
    many = await run(organization, lambda: findings.many(organization.id, [made.id, uuid.uuid4()]))
    assert list(many) == [made.id]
    assert await run(organization, lambda: findings.get(organization.id, uuid.uuid4())) is None


def stored_quote_id(finding: Finding) -> uuid.UUID:
    exact = finding.citations[0].exact
    assert exact is not None, "the first citation keeps its quote"
    assert exact.text_id is not None, "the quote is a stored text"
    return exact.text_id


async def fact_check(org: Any, number: int, result_id: uuid.UUID, outcomes: list[CitationCheck]) -> uuid.UUID:
    check = Check(
        uuid.UUID(int=number, version=4),
        org.id,
        result_id,
        "fact_check",
        CheckOutcome.FAILED,
        T0 + dt.timedelta(hours=1, minutes=number),
        ran_by=producer_of(org, trust=TrustLevel.DEVICE_CLI),
        kind="fact_check",
        independent=True,
    )

    async def record() -> None:
        await checks.add(check)
        finding = await findings.get(org.id, result_id)
        assert finding is not None, "the finding was recorded"
        latest = []
        for observed in outcomes:
            citation = finding.citation(observed.citation_id)
            assert citation is not None, "the check covers the finding's citations"
            citation.checked(observed, check_id=check.id, at=check.ran_at)
            latest.append(citation)
        await findings.record_check(org.id, check.id, outcomes, latest)

    await run(org, record)
    return check.id


async def test_a_fact_check_keeps_each_outcome_and_moves_the_latest_of_the_citations_it_covered(
    baton: Any, ledger: Any, organization: Any
) -> None:
    made = await finding_in(organization, 1, at=1, targets=[REPORT, PAPER])
    first = made.citations[0]
    observed = quote_sha256("passage now")
    check_id = await fact_check(
        organization, 900, made.id, [CitationCheck(first.id, CitationOutcome.CHANGED, observed, 200)]
    )

    found = await run(organization, lambda: findings.get(organization.id, made.id))
    assert [(c.latest_outcome, c.latest_check_id) for c in found.citations] == [
        (CitationOutcome.CHANGED, check_id),
        (None, None),
    ]
    assert found.citations[0].latest_checked_at == T0 + dt.timedelta(hours=1, minutes=900)
    async with baton.connect() as connection:
        rows = await connection.fetch(
            "SELECT citation_id, outcome, observed_sha256, http_status FROM baton.check_citation_outcomes "
            "WHERE org_id = $1 AND check_id = $2",
            organization.id,
            check_id,
        )
    assert [tuple(row) for row in rows] == [(first.id, "changed", bytes.fromhex(observed), 200)]


async def test_findings_are_listed_newest_first_within_what_the_reader_may_see_and_filtered(
    baton: Any, ledger: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    step_id = await step_in(baton, organization, session_id)
    changed = await finding_in(organization, 1, at=1, targets=[REPORT, PAPER], topic="topic:load")
    missing = await finding_in(organization, 2, at=2, targets=[PAPER], step_id=step_id)
    await finding_in(organization, 3, at=3, targets=[REPORT], project_id=None, topic="topic:load")
    await finding_in(organization, 4, at=3, targets=[PAPER], quotes=False)
    await fact_check(organization, 901, changed.id, [CitationCheck(changed.citations[0].id, CitationOutcome.CHANGED)])
    await fact_check(
        organization, 902, missing.id, [CitationCheck(missing.citations[0].id, CitationOutcome.UNREACHABLE)]
    )
    visible = FindingQuery(visible_projects=frozenset({organization.project_id}))

    async def listed(**filters: Any) -> list[list[int]]:
        query = dataclasses.replace(visible, **filters)
        pages, cursor = [], None
        while True:
            page = await run(
                organization, lambda cursor=cursor: findings.list(organization.id, query, PageRequest.of(2, cursor))
            )
            pages.append([finding.id.int & 0xFF for finding in page.items])
            if page.next_cursor is None:
                return pages
            cursor = page.next_cursor

    assert await listed() == [[3, 4], [2, 1]]  # 3 and 4 share their time: the id breaks the tie
    assert await listed(projectless=False) == [[4, 2], [1]]
    assert await listed(project_id=organization.project_id) == [[4, 2], [1]]
    assert await listed(topic="topic:load") == [[3, 1]]
    assert await listed(step_id=step_id) == [[2]]
    assert await listed(cites=REPORT.key) == [[3, 1]]
    assert await listed(mark=FindingMark.SOURCE_CHANGED) == [[1]]
    assert await listed(mark=FindingMark.SOURCE_MISSING) == [[2]]
    assert await listed(mark=FindingMark.UNCHECKED) == [[3, 4]]
    nothing = FindingQuery(visible_projects=frozenset(), projectless=False)
    assert (await run(organization, lambda: findings.list(organization.id, nothing, PageRequest()))).items == []
    found = await run(organization, lambda: findings.list(organization.id, visible, PageRequest.of(1, None)))
    assert [c.ordinal for c in found.items[0].citations] == [1]  # listed findings come with their citations


def node(name: str) -> NodeRef:
    return NodeRef(NodeType.ITEM, f"T-{int(name, 36):012d}")


def edge_of(
    org: Any, number: int, start: str, relation: Relation, end: str, *, project: uuid.UUID | None = None
) -> TraceEdge:
    return TraceEdge(
        uuid.UUID(int=number, version=4),
        org.id,
        node(start),
        relation,
        node(end),
        uuid.uuid4(),
        T0 + dt.timedelta(minutes=number),
        project_id=project,
    )


async def test_the_walk_follows_each_edge_once_at_its_least_depth_within_hops_and_visible_projects(
    baton: Any, ledger: Any, organization: Any
) -> None:
    """AC-504 (in part: no 5-hop paging or surfaces): The trace is walked one hop or up to 5 hops, paged."""
    hidden = uuid.uuid4()
    made = [
        edge_of(organization, 1, "a", Relation.PART_OF, "b", project=organization.project_id),
        edge_of(organization, 2, "b", Relation.PART_OF, "c"),
        edge_of(organization, 3, "c", Relation.PART_OF, "d"),
        edge_of(organization, 4, "a", Relation.IMPLEMENTS, "c"),  # a shortcut: c's edge to d is then depth 2
        edge_of(organization, 5, "b", Relation.PART_OF, "e", project=hidden),
        edge_of(organization, 6, "x", Relation.USED, "a"),
        edge_of(organization, 7, "b", Relation.PART_OF, "f"),
        edge_of(organization, 8, "f", Relation.PART_OF, "g"),  # beyond the retracted edge: never reached
    ]
    await run(organization, lambda: graph.add(made))
    await run(organization, lambda: graph.add(made[:1]))  # an edge added again is kept as it is
    async with baton.transaction("baton_app", organization.id) as connection:  # f's edge corrected away
        await connection.execute(
            "INSERT INTO trace_edges (org_id, id, from_type, from_id, relation, to_type, to_id, entry_id) "
            "VALUES ($1, $2, 'member', 'mbr_x', 'baton:retracts', 'edge', $3, $4)",
            organization.id,
            uuid.uuid4(),
            str(made[6].id),
            uuid.uuid4(),
        )

    async def walk(direction: Direction, hops: int, **changes: Any) -> list[tuple[int, int]]:
        query = WalkQuery((node("a"),), direction, hops, visible_projects=frozenset({organization.project_id}))
        query = dataclasses.replace(query, **changes)
        steps, cursor = [], None
        while True:
            page = await run(
                organization, lambda cursor=cursor: graph.walk(organization.id, query, PageRequest.of(2, cursor))
            )
            steps += [(step.edge.id.int & 0xFF, step.depth) for step in page.items]
            if page.next_cursor is None:
                return steps
            cursor = page.next_cursor

    assert await walk(Direction.UP, 1) == [(1, 1), (4, 1)]
    assert await walk(Direction.UP, 3) == [(1, 1), (4, 1), (2, 2), (3, 2)]  # never 5 (hidden) nor 7 (retracted)
    assert await walk(Direction.DOWN, 3) == [(6, 1)]
    assert await walk(Direction.BOTH, 1) == [(1, 1), (4, 1), (6, 1)]
    assert await walk(Direction.UP, 3, relations=frozenset({Relation.PART_OF})) == [(1, 1), (2, 2), (3, 3)]
    assert await walk(Direction.UP, 3, visible_projects=frozenset()) == [(4, 1), (3, 2)]  # edges without a project
    query = WalkQuery((node("a"),), Direction.UP, 1, visible_projects=frozenset({organization.project_id}))
    page = await run(organization, lambda: graph.walk(organization.id, query, PageRequest()))
    kept = page.items[0].edge
    assert (kept.from_ref, kept.to_ref, kept.entry_id, kept.project_id) == (
        made[0].from_ref,
        made[0].to_ref,
        made[0].entry_id,
        organization.project_id,
    )


async def test_active_intervals_are_found_around_a_time_and_by_their_overlap(
    baton: Any, ledger: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    other_session = await session_in(baton, organization)
    item = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO work_items (org_id, id, human_id, project_id, type, title, state) "
            "VALUES ($1, $2, 'T-000000000001', $3, 'task', 'Item', 'in_progress')",
            organization.id,
            item,
            organization.project_id,
        )

    def interval(session: uuid.UUID, start: int, end: int, *, item_id: uuid.UUID | None = None) -> ActiveInterval:
        return ActiveInterval(
            uuid.uuid4(),
            organization.id,
            session,
            organization.agent_id,
            organization.member_id,
            WorkContext(project_id=organization.project_id, item_id=item_id),
            T0 + dt.timedelta(minutes=start),
            T0 + dt.timedelta(minutes=end),
            T0 + dt.timedelta(minutes=end - 5),
        )

    made = [interval(session_id, 0, 10), interval(session_id, 20, 30, item_id=item), interval(other_session, 5, 15)]

    async def add() -> None:
        for each in made:
            await intervals.add(each)

    await run(organization, add)
    current, following = await run(
        organization, lambda: intervals.around(organization.id, session_id, T0 + dt.timedelta(minutes=12))
    )
    assert (current.id, following.id) == (made[0].id, made[1].id)
    before, first = await run(
        organization, lambda: intervals.around(organization.id, session_id, T0 - dt.timedelta(minutes=1))
    )
    assert (before, first.id) == (None, made[0].id)
    extended = dataclasses.replace(
        current, end=T0 + dt.timedelta(minutes=18), last_event_at=T0 + dt.timedelta(minutes=13)
    )
    await run(organization, lambda: intervals.save(extended))

    async def overlapping(start: int, end: int, **filters: Any) -> list[uuid.UUID]:
        found = await run(
            organization,
            lambda: intervals.overlapping(
                organization.id,
                IntervalQuery(**filters),
                T0 + dt.timedelta(minutes=start),
                T0 + dt.timedelta(minutes=end),
            ),
        )
        return [each.id for each in found]

    assert await overlapping(16, 21) == [made[0].id, made[1].id]  # by start; the other session's ends at 15
    assert await overlapping(18, 20) == []  # [start, end) touches nothing at the edges
    assert await overlapping(0, 60, item_ids=frozenset({item})) == [made[1].id]
    assert await overlapping(0, 60, session_id=other_session) == [made[2].id]
    assert await overlapping(0, 60, member_ids=frozenset()) == []
    reread = await run(organization, lambda: intervals.around(organization.id, session_id, T0))
    assert (reread[0].end, reread[0].last_event_at) == (extended.end, extended.last_event_at)


async def test_the_retention_cutoff_counts_the_months_back_in_the_database_sessions_calendar(
    ledger: Any, organization: Any
) -> None:
    """The accounting reads refuse a month by the cutoff the retention of ended sessions computes, ``now()`` less the
    organization's months in the session's calendar: in Los Angeles, 05:00 on March 31, 2027 (12:00 UTC) less a month
    is 05:00 on February 28, the day clamped, which is 13:00 UTC once the offset changes, an hour after the same months
    counted in UTC; in UTC, 23:56 on December 31, 2027 less 13 months is 23:56 on November 30, 2026."""

    async def cutoff(zone: str, at: dt.datetime, months: int) -> dt.datetime | None:
        async def work() -> dt.datetime | None:
            async with unit_session() as session:
                await session.execute(text("SELECT set_config('TimeZone', :zone, true)"), {"zone": zone})
            return await intervals.retention_cutoff(organization.id, at, months)

        return await run(organization, work)

    los_angeles = await cutoff("America/Los_Angeles", dt.datetime(2027, 3, 31, 12, tzinfo=dt.UTC), 1)
    utc = await cutoff("UTC", dt.datetime(2027, 12, 31, 23, 56, tzinfo=dt.UTC), 13)

    assert los_angeles == dt.datetime(2027, 2, 28, 13, tzinfo=dt.UTC)
    assert utc == dt.datetime(2026, 11, 30, 23, 56, tzinfo=dt.UTC)
