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

from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.ledger.adapters.persistence.ledger import (
    SqlApprovals,
    SqlChecks,
    SqlIntervals,
    SqlResults,
    SqlTraceGraph,
)
from baton_server.ledger.application.ports import (
    ApprovalRepository,
    CheckRepository,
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
from baton_server.ledger.domain.refs import Direction, NodeRef, NodeType, Relation
from baton_server.ledger.domain.results import (
    CheckOutcome,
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
from packages.server.tests.integration.units import in_unit, slice_of

REPOSITORIES = (SqlResults, SqlChecks, SqlApprovals, SqlTraceGraph, SqlIntervals)
T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)

results = SqlResults()
checks = SqlChecks()
approvals = SqlApprovals()
graph = SqlTraceGraph()
intervals = SqlIntervals()
texts = TextRepository()


@pytest.fixture
async def ledger(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, TextRepository, pool_size=4) as context:
        yield context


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
    values: dict[str, Any] = {
        "id": uuid.UUID(int=number, version=4),
        "org_id": org.id,
        "kind": ResultKind.COMMIT,
        "natural_key": details.natural_key(ResultKind.COMMIT),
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
    return Result(
        id=uuid.UUID(int=number, version=4),
        org_id=org.id,
        kind=ResultKind.FILE,
        natural_key=details.natural_key(ResultKind.FILE),
        source=ResultSource.OBSERVED,
        details=details,
        recorded_at=T0 + dt.timedelta(minutes=number),
        project_id=org.project_id,
        producer=producer_of(org),
    )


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
    assert (found.producer, found.details, found.fencing_token) == (producer, first.details, 7)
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
    made = [
        commit(organization, 1, producer=producer_of(organization, session_id, on_behalf_of=helper)),
        commit(organization, 2, project_id=None),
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
    nothing = ResultQuery(visible_projects=frozenset(), projectless=False)
    assert (await run(organization, lambda: results.list(organization.id, nothing, PageRequest()))).items == []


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
        )

    by_result, many, by_target, other_kind = await run(organization, reads)
    newest = by_result[result.id][0]
    assert [c.id for c in by_result[result.id]] == [made_checks[1].id, made_checks[0].id]
    assert (newest.ran_by, newest.summary.text, newest.output_sha256) == (ran_by, "run 1", "ab" * 32)
    assert (by_result[result.id][1].ran_by, many[made_checks[1].id].outcome) == (None, CheckOutcome.PASSED)
    assert [a.verdict for a in by_target[result.id]] == [Verdict.APPROVED, Verdict.REJECTED]
    rejected = by_target[result.id][1]
    assert (rejected.reason.text, rejected.evidence_check_ids, rejected.approver) == (
        "not yet",
        (made_checks[1].id,),
        made_approvals[0].approver,
    )
    assert other_kind == {}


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
