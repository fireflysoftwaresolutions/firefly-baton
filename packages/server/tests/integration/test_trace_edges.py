"""The trace edges of sessions, activities, handoffs and decisions on PostgreSQL 17, through the running server
(ADR 0012): the ledger writes them from the entries those facts journal, so a walk from a work item, from the
person, from her laptop or from the result reaches the work that came through an activity, over REST and over the
MCP trace tool alike.

The work is a market study: Ana's research agent starts a session on her laptop, works on the installer survey
item in an activity, records the survey's dataset through it, hands the survey folder and the item to Ben, who
accepts in his own session, and opens a decision on the project, which auto mode takes at once.
"""

from __future__ import annotations

import datetime as dt
import secrets
import time
import uuid
from collections.abc import Callable, Sequence
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.handoffs.application.services import HandoffService
from baton_server.identity.application.authentication import Authenticator
from baton_server.journal.application.api import Journal
from baton_server.ledger.adapters.persistence.ledger import SqlTraceGraph
from baton_server.ledger.application.bindings import CarriedWorkProjects
from baton_server.ledger.application.edges import FactEdges
from baton_server.ledger.application.ports import WalkQuery
from baton_server.ledger.domain.refs import Direction, NodeRef
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import PageRequest
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
    start_session,
)
from packages.server.tests.mcp.support import connected, http, path_claim, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

Link = tuple[str, str, str]


def links(trace: dict[str, Any]) -> set[Link]:
    return {(edge["from"], edge["relation"], edge["to"]) for edge in trace["edges"]}


async def structured(client: Any, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    called = await client.call_tool(tool, arguments)
    assert not called.is_error, f"{tool}: {text_of(called)}"
    return called.structured_content or {}


async def project_session(running: Running, token: str, org: Organization, project: uuid.UUID | None = None) -> str:
    """A session the server's session service starts for the token's caller in ``project`` (the organization's by
    default), so a handoff's claims there can move to it."""
    principal = await running.bean(Authenticator).authenticate_bearer(token, "req-trace-edges")
    request = SessionStartRequest(
        host_kind="claude-code", host_session_id=uuid.uuid4().hex, project_id=project or org.project_id
    )
    sessions = running.bean(SessionService)
    begun = await running.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
    return encode("ses", begun.session.id)


async def rest_trace(url: str, token: str, node: str, direction: str, hops: int) -> dict[str, Any]:
    async with http(token) as rest:
        answer = await rest.get(f"{url}/v1/trace", params={"node": node, "direction": direction, "hops": hops})
    assert answer.status_code == 200, f"{node}: {answer.text}"
    return answer.json()


async def test_a_walk_from_the_item_the_person_the_device_and_the_result_reaches_every_fact_over_rest_and_mcp(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    ana = await issue(organization)
    session = encode("ses", await start_session(ana, organization))
    ben_member = await add_member(baton, organization, "Ben")
    ben = await issue(organization, member=ben_member)
    bens_session = await project_session(application, ben, organization)
    project = encode("prj", organization.project_id)
    async with connected(application.url, ana, "2026-07-28") as client:
        item = (
            await structured(
                client,
                "baton_task_add",
                {"type": "task", "title": "Survey the heat pump installers", "project": project},
            )
        )["id"]
        activity = (
            await structured(
                client, "baton_activity_start", {"session": session, "item": item, "title": "Field the survey"}
            )
        )["id"]
        details = {"repository": encode("src", organization.source_id), "sha": "5" * 40, "branch": "main"}
        result = await structured(
            client,
            "baton_activity_record",
            {"session": session, "activity": activity, "kind": "commit", "details": details},
        )
        claim = (
            await structured(client, "baton_claim", {**path_claim(organization, "study/survey/**"), "session": session})
        )["claim"]
        handoff = (
            await structured(
                client,
                "baton_handoff",
                {
                    "session": session,
                    "receiver": {"kind": "member", "member": encode("mbr", ben_member.member_id)},
                    "claims": [{"claim": claim["id"], "fencing_token": claim["fencing_token"]}],
                    "items": [item],
                    "context": {"current_state": "Fielded in DE and FR.", "next_steps": "Clean the FR answers."},
                },
            )
        )["id"]
    async with connected(application.url, ben, "2026-07-28") as client:
        await structured(
            client,
            "baton_handoff_respond",
            {"session": bens_session, "handoff": handoff, "action": "accept", "claims_session": bens_session},
        )
    async with http(ana) as rest:
        opened = await rest.post(
            f"{application.url}/v1/decisions",
            json={
                "project": project,
                "question": "Which installer panel do we survey next?",
                "options": [{"letter": "A", "text": "The DE panel"}, {"letter": "B", "text": "The FR panel"}],
                "recommended": "A",
                "mode": "auto",
            },
        )
    assert opened.status_code == 201, opened.text
    decision = opened.json()["id"]

    commit = f"commit:{'5' * 40}"
    member, device = (
        f"member:{encode('mbr', organization.member_id)}",
        f"device:{encode('dev', organization.device_id)}",
    )
    item_node, activity_node = f"item:{item}", f"activity:{activity}"
    handoff_node, session_node = f"handoff:{handoff}", f"session:{session}"
    walks = {
        "item": (item_node, "both", 2),
        "person": (member, "down", 3),
        "device": (device, "both", 2),
        "result": (f"result:{result['id']}", "up", 2),
        # A walk starts at a node the reader may see described; handoffs are not described yet, so Ben's session.
        "handoff": (f"session:{bens_session}", "up", 2),
        "project": (f"project:{project}", "down", 1),
    }
    started = time.perf_counter()
    found = {name: await rest_trace(application.url, ana, *walk) for name, walk in walks.items()}
    rest_seconds = time.perf_counter() - started
    async with connected(application.url, ana, "2026-07-28") as client:
        traced = {
            name: await structured(client, "baton_trace", {"node": node, "direction": direction, "hops": hops})
            for name, (node, direction, hops) in walks.items()
        }

    agent = next(
        frm for frm, relation, _ in links(found["person"]) if relation == "actedOnBehalfOf" and frm.startswith("agent:")
    )
    assert {
        (activity_node, "used", item_node),
        (activity_node, "wasAssociatedWith", agent),
        (handoff_node, "baton:carries", item_node),
        (commit, "wasGeneratedBy", activity_node),
    } <= links(found["item"])
    assert {
        (agent, "actedOnBehalfOf", member),
        (session_node, "wasAssociatedWith", agent),
        (activity_node, "wasAssociatedWith", agent),
        (commit, "wasAttributedTo", member),
    } <= links(found["person"])
    assert {(session_node, "baton:ranOn", device), (session_node, "wasAssociatedWith", agent)} <= links(found["device"])
    assert {(commit, "wasGeneratedBy", activity_node), (activity_node, "used", item_node)} <= links(found["result"])
    assert {
        (handoff_node, "baton:carries", f"claim:{claim['id']}"),
        (handoff_node, "baton:carries", item_node),
        (f"session:{bens_session}", "wasInformedBy", handoff_node),
    } <= links(found["handoff"])
    assert (f"decision:{decision}", "baton:decides", f"project:{project}") in links(found["project"])
    for name in walks:
        assert links(traced[name]) == links(found[name]), name
    assert rest_seconds < 2 * len(walks)  # NFR-1: a first page under 2 s each


async def test_an_activitys_edges_are_written_once_when_it_ends_after_it_started(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    ana = await issue(organization)
    session = encode("ses", await start_session(ana, organization))
    async with connected(application.url, ana, "2026-07-28") as client:
        item = (
            await structured(
                client,
                "baton_task_add",
                {"type": "task", "title": "Code the open answers", "project": encode("prj", organization.project_id)},
            )
        )["id"]
        activity = (
            await structured(client, "baton_activity_start", {"session": session, "item": item, "title": "Code them"})
        )["id"]
        await structured(client, "baton_activity_end", {"session": session, "activity": activity, "event": "succeed"})
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT relation, to_type FROM trace_edges WHERE org_id = $1 AND from_type = 'activity' AND from_id = $2",
            organization.id,
            activity,
        )
    assert sorted((row["relation"], row["to_type"]) for row in rows) == [
        ("used", "item"),
        ("wasAssociatedWith", "agent"),
    ]


type EdgeRow = tuple[str, str, str, str, str, uuid.UUID | None]
"""From type, from id, relation, to type, to id and project of a seeded edge."""


async def insert_edges(baton: Any, org: Organization, edges: Sequence[EdgeRow]) -> None:
    """Edges as the ledger stores them, a minute apart in the order given, in one statement."""
    start = dt.datetime(2026, 1, 5, 9, 0, tzinfo=dt.UTC)
    rows = [(org.id, uuid7(), *edge, uuid7(), start + dt.timedelta(minutes=n)) for n, edge in enumerate(edges)]
    columns = [list(column) for column in zip(*rows, strict=True)]
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.trace_edges (org_id, id, from_type, from_id, relation, to_type, to_id, project_id,"
            " entry_id, created_at) SELECT * FROM unnest($1::uuid[], $2::uuid[], $3::text[], $4::text[], $5::text[],"
            " $6::text[], $7::text[], $8::uuid[], $9::uuid[], $10::timestamptz[])",
            *columns,
        )


class Counted:
    """The repository's session, counting the rows each statement answers."""

    def __init__(self, session: Any, counts: list[int]) -> None:
        self._session = session
        self._counts = counts

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> list[Any]:
        rows = list(await self._session.execute(statement, *args, **kwargs))
        self._counts.append(len(rows))
        return rows


async def test_a_page_of_a_walk_from_a_person_with_ten_thousand_results_reads_a_bounded_number_of_rows(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person = ("member", encode("mbr", organization.member_id))
    agent = ("agent", encode("agt", organization.agent_id))
    hub = [(*agent, "actedOnBehalfOf", *person, None)]
    hub += [
        ("result", encode("res", uuid7()), "wasAttributedTo", *person, organization.project_id) for _ in range(10_000)
    ]
    await insert_edges(baton, organization, hub)
    graph = application.bean(SqlTraceGraph)
    counts: list[int] = []
    session = graph._require_session  # the statements' rows are counted
    monkeypatch.setattr(graph, "_require_session", lambda: Counted(session(), counts))
    query = WalkQuery(
        (NodeRef.parse(f"{person[0]}:{person[1]}"),),
        Direction.BOTH,
        5,
        visible_projects=frozenset({organization.project_id}),
    )

    async def page(cursor: str | None) -> Any:
        return await application.in_unit(
            organization.id,
            organization.member_id,
            lambda: graph.walk(organization.id, query, PageRequest.of(50, cursor)),
        )

    first = await page(None)
    second = await page(first.next_cursor)
    assert (len(first.items), len(second.items)) == (50, 50)
    assert {step.depth for step in [*first.items, *second.items]} == {1}
    assert not {step.edge.id for step in first.items} & {step.edge.id for step in second.items}
    assert max(counts) <= 2 * 51 + 1, counts  # never the person's 10,001 edges
    # Paged to the end, every edge of the person comes once and none is lost to a cursor.
    walked = [*first.items, *second.items]
    cursor = second.next_cursor
    while cursor is not None:
        more = await page(cursor)
        walked.extend(more.items)
        cursor = more.next_cursor
    assert len(walked) == len({step.edge.id for step in walked}) == 10_001


async def test_a_node_the_reader_sees_never_leads_to_the_edges_of_a_project_they_cannot_see(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    hidden = uuid.uuid4()
    person = ("member", encode("mbr", organization.member_id))
    agent = ("agent", encode("agt", uuid7()))
    seen_activity, hidden_session = ("activity", encode("act", uuid7())), ("session", encode("ses", uuid7()))
    await insert_edges(
        baton,
        organization,
        [
            (*agent, "actedOnBehalfOf", *person, None),
            (*seen_activity, "wasAssociatedWith", *agent, organization.project_id),
            (*hidden_session, "wasAssociatedWith", *agent, hidden),
            (*hidden_session, "baton:ranOn", "device", encode("dev", uuid7()), hidden),
        ],
    )
    graph = application.bean(SqlTraceGraph)
    query = WalkQuery(
        (NodeRef.parse(f"{person[0]}:{person[1]}"),),
        Direction.BOTH,
        5,
        visible_projects=frozenset({organization.project_id}),
    )
    walked = await application.in_unit(
        organization.id, organization.member_id, lambda: graph.walk(organization.id, query, PageRequest.of(50, None))
    )
    reached = {(str(step.edge.from_ref), step.edge.relation.value, str(step.edge.to_ref)) for step in walked.items}
    assert reached == {
        (f"{agent[0]}:{agent[1]}", "actedOnBehalfOf", f"{person[0]}:{person[1]}"),
        (f"{seen_activity[0]}:{seen_activity[1]}", "wasAssociatedWith", f"{agent[0]}:{agent[1]}"),
    }


async def test_the_repository_walk_goes_no_further_than_a_node_it_is_told_to_stop_at(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """``WalkQuery.stop`` on PostgreSQL: the walk reads the edge that reaches a stopped node but none beyond it, so
    a node reached only through that one is never read."""
    commit, plan, beyond = ("commit", "1" * 40), ("plan", "P-iihidden0plan"), ("commit", "2" * 40)
    await insert_edges(
        baton,
        organization,
        [(*commit, "baton:partOf", *plan, None), (*plan, "baton:partOf", *beyond, None)],
    )
    graph = application.bean(SqlTraceGraph)
    stopped = NodeRef.parse(f"{plan[0]}:{plan[1]}")

    async def stop(reached: frozenset[NodeRef]) -> frozenset[NodeRef]:
        return reached & {stopped}

    query = WalkQuery((NodeRef.parse(f"{commit[0]}:{commit[1]}"),), Direction.UP, 3, stop=stop)
    walked = await application.in_unit(
        organization.id, organization.member_id, lambda: graph.walk(organization.id, query, PageRequest.of(50, None))
    )
    assert [(str(step.edge.from_ref), str(step.edge.to_ref)) for step in walked.items] == [
        (f"{commit[0]}:{commit[1]}", f"{plan[0]}:{plan[1]}")
    ]


def node() -> tuple[str, str]:
    return ("activity", encode("act", uuid7()))


async def test_a_both_way_walk_pages_each_edge_once_at_its_smallest_depth_even_between_two_frontier_nodes(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S reaches A and B at depth 1; A and B link each other both ways (each such edge meets the frontier on both
    sides) and reach C and D; C and D link each other and C reaches E. Pages of two, in (depth, time, id) order."""
    s, a, b, c, d, e = (node() for _ in range(6))
    edges = [(s, a), (b, s), (a, b), (b, a), (a, c), (d, b), (c, d), (c, e)]
    await insert_edges(baton, organization, [(*frm, "wasInformedBy", *to, None) for frm, to in edges])
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT id FROM trace_edges WHERE org_id = $1 ORDER BY created_at", organization.id
        )
    expected = [row["id"] for row in rows]
    graph = application.bean(SqlTraceGraph)
    frontiers: list[set[tuple[str, str]]] = []
    step = SqlTraceGraph._walk_step

    def recorded(
        self: SqlTraceGraph,
        org_id: uuid.UUID,
        query: WalkQuery,
        frontier: Sequence[tuple[str, str]],
        *more: Any,
        **keywords: Any,
    ) -> Any:
        frontiers.append(set(frontier))
        return step(self, org_id, query, frontier, *more, **keywords)

    monkeypatch.setattr(SqlTraceGraph, "_walk_step", recorded)
    query = WalkQuery((NodeRef.parse(f"{s[0]}:{s[1]}"),), Direction.BOTH, 3)

    async def page(cursor: str | None) -> Any:
        return await application.in_unit(
            organization.id,
            organization.member_id,
            lambda: graph.walk(organization.id, query, PageRequest.of(2, cursor)),
        )

    pages = [await page(None)]
    while pages[-1].next_cursor is not None:
        frontiers.clear()
        pages.append(await page(pages[-1].next_cursor))
        if len(pages) == 2:
            # The second page fills at depth 2: the walk never reads the depth beyond it (C and D's edges).
            assert {c, d} not in frontiers, frontiers
    walked = [(step.edge.id, step.depth) for found in pages for step in found.items]
    assert [edge_id for edge_id, _ in walked] == expected
    assert [depth for _, depth in walked] == [1, 1, 2, 2, 2, 2, 3, 3]


# -- a reader of one project never reaches the work of another (D463) ---------------------------------------------


async def field_project(baton: Any, org: Organization, *members: Member) -> uuid.UUID:
    """A second project, the field study's, seen only by the team of its own whose members are ``members``."""
    team, project = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute("INSERT INTO teams (org_id, id, name) VALUES ($1, $2, 'Field')", org.id, team)
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id, visibility) "
            "VALUES ($1, $2, $3, 'Field study', $4, 'team')",
            org.id,
            project,
            f"{org.slug}/field",
            team,
        )
        for member in members:
            await connection.execute(
                "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
                org.id,
                team,
                member.member_id,
            )
    return project


async def locked_item(baton: Any, org: Organization, project: uuid.UUID, member: Member) -> tuple[uuid.UUID, str]:
    """An open item of ``project`` that ``member`` is responsible for, with their lock on it."""
    item, human_id = uuid.uuid4(), f"T-{secrets.token_hex(6)}"
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.work_items (org_id, id, human_id, project_id, type, title, state, assignee_member_id) "
            "VALUES ($1, $2, $3, $4, 'task', 'Field the survey', 'in_progress', $5)",
            org.id,
            item,
            human_id,
            project,
            member.member_id,
        )
        await connection.execute(
            "INSERT INTO claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_member_id, mode, "
            "state, item_id, created_via, fencing_token, granted_at, lease_end) VALUES ($1, $2, 'item', $3, "
            "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $3, 0), $4, 'member', $5, 'exclusive', "
            "'granted', $6, 'api', nextval('baton.fencing_token_seq'), now(), now() + interval '1 hour')",
            org.id,
            uuid.uuid4(),
            f"item:{item}",
            project,
            member.member_id,
            item,
        )
    return item, human_id


def touched(trace: dict[str, Any]) -> set[str]:
    """Every node an answer names: the ends of its edges and its nodes."""
    ends = {end for edge in trace["edges"] for end in (edge["from"], edge["to"])}
    return ends | {found["ref"] for found in trace.get("nodes", []) if isinstance(found, dict) and "ref" in found}


async def test_a_member_handoff_across_two_projects_shows_a_reader_of_one_only_the_work_of_that_project(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    dana, ben, carol = [await add_member(baton, organization, name) for name in ("Dana", "Ben", "Carol")]
    field = await field_project(baton, organization, dana, ben)  # Carol works in the first project only
    study_item, study_id = await locked_item(baton, organization, organization.project_id, dana)
    field_item, field_id = await locked_item(baton, organization, field, dana)
    handoff = uuid7()
    handoffs = application.bean(HandoffService)
    # Dana is deactivated: her open work in both projects is one handoff to Ben, journaled with no project.
    await application.in_unit(
        organization.id,
        None,
        lambda: handoffs.hand_over_removed(
            organization.id,
            member_id=dana.member_id,
            receiver_id=ben.member_id,
            handoff_id=handoff,
            project_ids=None,
            end_sessions=False,
        ),
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT to_type, to_id, project_id FROM trace_edges WHERE org_id = $1 AND relation = 'baton:carries'",
            organization.id,
        )
    filed = {(row["to_type"], row["to_id"]): row["project_id"] for row in rows}
    assert filed[("item", study_id)] == organization.project_id
    assert filed[("item", field_id)] == field
    assert sorted(project for (to_type, _), project in filed.items() if to_type == "claim") == sorted(
        [organization.project_id, field], key=str
    )
    hidden = {f"item:{field_id}"} | {
        f"claim:{to_id}" for (to_type, to_id), p in filed.items() if to_type == "claim" and p == field
    }

    carols = await issue(organization, member=carol)
    for hops in (2, 3):
        trace = await rest_trace(application.url, carols, f"item:{study_id}", "both", hops)
        assert (f"handoff:{encode('hof', handoff)}", "baton:carries", f"item:{study_id}") in links(trace)
        assert not touched(trace) & hidden, hops
    anas = await rest_trace(application.url, await issue(organization), f"item:{study_id}", "both", 2)
    assert hidden <= touched(anas)  # Ana, an admin, sees both projects: the edges are there
    assert isinstance(application.bean(FactEdges)._carried, CarriedWorkProjects)  # the app binds the port
    assert field_item != study_item


async def test_an_activity_on_another_projects_item_stays_out_of_the_walk_of_a_reader_of_the_sessions_project(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    carol = await add_member(baton, organization, "Carol")
    field = await field_project(baton, organization)
    ana = await issue(organization)
    session = encode("ses", await start_session(ana, organization))  # in the first project, where Carol works
    async with baton.transaction("baton_app", organization.id) as connection:
        field_id = f"T-{secrets.token_hex(6)}"
        await connection.execute(
            "INSERT INTO baton.work_items (org_id, id, human_id, project_id, type, title, state) "
            "VALUES ($1, $2, $3, $4, 'task', 'Field the survey in France', 'ready')",
            organization.id,
            uuid.uuid4(),
            field_id,
            field,
        )
    async with connected(application.url, ana, "2026-07-28") as client:
        activity = (
            await structured(
                client, "baton_activity_start", {"session": session, "item": field_id, "title": "Field it"}
            )
        )["id"]
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT relation, project_id FROM trace_edges WHERE org_id = $1 AND from_type = 'activity' "
            "AND from_id = $2",
            organization.id,
            activity,
        )
    assert {row["relation"]: row["project_id"] for row in rows} == {"used": field, "wasAssociatedWith": field}
    carols = await issue(organization, member=carol)
    anas_node = f"member:{encode('mbr', organization.member_id)}"
    trace = await rest_trace(application.url, carols, anas_node, "both", 3)
    assert (f"session:{session}", "wasAssociatedWith") in {(frm, relation) for frm, relation, _ in links(trace)}
    assert not touched(trace) & {f"activity:{activity}", f"item:{field_id}"}


async def test_a_member_handoff_across_two_projects_files_the_receiving_session_under_its_own_project(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    dana, ben, carol = [await add_member(baton, organization, name) for name in ("Dana", "Ben", "Carol")]
    field = await field_project(baton, organization, dana, ben)  # Carol works in the first project only
    _, study_id = await locked_item(baton, organization, organization.project_id, dana)
    await locked_item(baton, organization, field, dana)
    bens_session = await project_session(application, await issue(organization, member=ben), organization, field)
    handoff = uuid7()
    handoffs = application.bean(HandoffService)
    # Dana's open work in both projects goes to Ben in one handoff, journaled with no project and accepted at once
    # for him: his live session in the field study is the one it informed.
    await application.in_unit(
        organization.id,
        None,
        lambda: handoffs.hand_over_removed(
            organization.id,
            member_id=dana.member_id,
            receiver_id=ben.member_id,
            handoff_id=handoff,
            project_ids=None,
            end_sessions=False,
        ),
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        informed = await connection.fetch(
            "SELECT from_id, project_id FROM trace_edges WHERE org_id = $1 AND relation = 'wasInformedBy' "
            "AND to_id = $2",
            organization.id,
            encode("hof", handoff),
        )
    assert [(row["from_id"], row["project_id"]) for row in informed] == [(bens_session, field)]

    carols = await issue(organization, member=carol)
    handoff_node, session_node = f"handoff:{encode('hof', handoff)}", f"session:{bens_session}"
    trace = await rest_trace(application.url, carols, f"item:{study_id}", "both", 3)
    assert (handoff_node, "baton:carries", f"item:{study_id}") in links(trace)
    assert session_node not in touched(trace)
    anas = await rest_trace(application.url, await issue(organization), f"item:{study_id}", "both", 3)
    assert (session_node, "wasInformedBy", handoff_node) in links(anas)  # Ana, an admin, sees both projects


async def test_a_decision_on_a_run_of_another_project_is_filed_under_the_runs_project_not_the_askers(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    field = await field_project(baton, organization)  # only admins, Ana among them, see the field study
    ana = await issue(organization)
    in_field = await project_session(application, ana, organization, field)
    async with http(ana) as rest:
        started = await rest.post(
            f"{application.url}/v1/runs",
            json={"goal": "Field the survey in France", "project": encode("prj", field), "session": in_field},
        )
    assert started.status_code == 201, started.text
    run = started.json()["id"]
    session = await start_session(ana, organization)  # Ana's session, in the first project
    decision = uuid7()
    opened = EntryDraft(
        "decision.opened",
        "decision",
        decision,
        {"run": decode(run, "run"), "options": 2, "recommended": "A", "mode": "auto", "addressee": None},
    )
    asker = Attribution(
        organization.id,
        TrustLevel.DEVICE_HOOK,
        member_id=organization.member_id,
        agent_id=organization.agent_id,
        device_id=organization.device_id,
        session_id=session,
    )
    journal = application.bean(Journal)
    # The decision is journaled under the project of the session that asked it, not under its run's.
    await application.in_unit(
        organization.id,
        organization.member_id,
        lambda: journal.record(
            organization.id,
            ChainRef.project(organization.project_id),
            [opened],
            asker,
            project_id=organization.project_id,
        ),
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        filed = await connection.fetch(
            "SELECT to_type, to_id, project_id FROM trace_edges WHERE org_id = $1 AND relation = 'baton:decides' "
            "AND from_id = $2",
            organization.id,
            encode("dec", decision),
        )
    assert [(row["to_type"], row["to_id"], row["project_id"]) for row in filed] == [("run", run, field)]

    graph = application.bean(SqlTraceGraph)

    async def walked(visible: frozenset[uuid.UUID]) -> set[tuple[str, str, str]]:
        query = WalkQuery((NodeRef.parse(f"run:{run}"),), Direction.BOTH, 2, visible_projects=visible)
        found = await application.in_unit(
            organization.id,
            organization.member_id,
            lambda: graph.walk(organization.id, query, PageRequest.of(50, None)),
        )
        return {(str(step.edge.from_ref), step.edge.relation.value, str(step.edge.to_ref)) for step in found.items}

    decides = (f"decision:{encode('dec', decision)}", "baton:decides", f"run:{run}")
    assert decides not in await walked(frozenset({organization.project_id}))  # a reader of the first project only
    assert decides in await walked(frozenset({field}))
