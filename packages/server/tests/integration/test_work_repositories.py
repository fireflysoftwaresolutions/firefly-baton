"""The work context's repositories against its ports, in units of a started pyfly context, on the real schema: items
with their texts and labels, listed in the contract's orders and filters, walked as a hierarchy; the dependency
graph; plans with their revisions and anchors; labels, comments with their mentions, watchers, and the search index
read through its definer function.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.work.adapters.persistence.work import (
    SqlComments,
    SqlDependencies,
    SqlLabels,
    SqlPlans,
    SqlSearchIndex,
    SqlWatchers,
    SqlWorkItems,
)
from baton_server.work.application.ports import (
    CommentRepository,
    DependencyGraph,
    DuplicateRecord,
    ItemCounts,
    ItemQuery,
    ItemSort,
    LabelRepository,
    PlanQuery,
    PlanRepository,
    SearchIndex,
    WatchRepository,
    WorkItemRepository,
)
from baton_server.work.domain.comments import Comment
from baton_server.work.domain.items import (
    Bucket,
    Criterion,
    ItemLink,
    ItemState,
    ItemType,
    LinkKind,
    Priority,
    WorkItem,
)
from baton_server.work.domain.labels import Label, label_key
from baton_server.work.domain.plans import Anchor, Plan, PlanKind, PlanState, Revision
from baton_server.work.domain.search import DocumentKind, SearchDocument
from packages.server.tests.integration.units import in_unit, slice_of

REPOSITORIES = (SqlWorkItems, SqlDependencies, SqlPlans, SqlLabels, SqlComments, SqlWatchers, SqlSearchIndex)
T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)

items = SqlWorkItems()
graph = SqlDependencies()
plans = SqlPlans()
labels = SqlLabels()
comments = SqlComments()
watchers = SqlWatchers()
search = SqlSearchIndex()
texts = TextRepository()


@pytest.fixture
async def work(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, TextRepository, pool_size=4) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "work")


async def run(org: Any, work: Any) -> Any:
    return await in_unit(settings(org), work)


async def stored(org: Any, field: str, body: str) -> TextField:
    text = StoredText.commit(uuid.uuid4(), TextField(field, body, org.member_id))
    await texts.add(org.id, text)
    return TextField(field, body, org.member_id, text_id=text.id, commitment=text.commitment)


def item_of(org: Any, number: int, **changes: Any) -> WorkItem:
    at = changes.pop("at", T0 + dt.timedelta(minutes=number))
    values: dict[str, Any] = {
        "id": uuid.UUID(int=number, version=4),
        "org_id": org.id,
        "human_id": f"T-{number:012d}",
        "type": ItemType.TASK,
        "project_id": org.project_id,
        "initiative_id": None,
        "title": f"Item {number}",
        "state": ItemState.READY,
        "created_at": at,
        "updated_at": at,
    }
    values.update(changes)
    return WorkItem(**values)


async def add_items(org: Any, *made: WorkItem) -> None:
    async def add() -> None:
        for item in made:
            await items.add(item)

    await run(org, add)


async def every_page(load: Any, limit: int) -> list[list[Any]]:
    pages, cursor = [], None
    while True:
        page = await load(PageRequest.of(limit, cursor))
        pages.append(list(page.items))
        if page.next_cursor is None:
            return pages
        cursor = page.next_cursor


def test_the_context_binds_every_work_port_to_its_repository(work: ApplicationContext) -> None:
    ports = {
        WorkItemRepository: SqlWorkItems,
        DependencyGraph: SqlDependencies,
        PlanRepository: SqlPlans,
        LabelRepository: SqlLabels,
        CommentRepository: SqlComments,
        WatchRepository: SqlWatchers,
        SearchIndex: SqlSearchIndex,
    }
    assert {port: type(work.get_bean(port)) for port in ports} == ports


async def test_an_item_keeps_its_texts_links_and_labels_and_a_save_replaces_its_labels_once(
    work: Any, organization: Any
) -> None:
    red, blue = (Label(uuid.uuid4(), organization.id, name, None, T0) for name in ("red", "blue"))

    async def make() -> WorkItem:
        await labels.add(red)
        await labels.add(blue)
        return item_of(
            organization,
            1,
            description={"context": await stored(organization, "context", "Why it matters")},
            criteria=[Criterion(await stored(organization, "criterion", "Export works"), checked=True)],
            links=[ItemLink(LinkKind.URL, "https://x.test/1")],
            external_refs=["JIRA-1"],
            labels=frozenset({red.id}),
            due_date=dt.date(2027, 1, 15),
        )

    made = await run(organization, make)
    await add_items(organization, made)
    found = await run(organization, lambda: items.get(organization.id, made.id))
    assert found.description["context"].text == "Why it matters"
    assert [(c.text.text, c.checked) for c in found.criteria] == [("Export works", True)]
    assert (found.links, found.external_refs, found.labels, found.due_date) == (
        made.links,
        ["JIRA-1"],
        frozenset({red.id}),
        dt.date(2027, 1, 15),
    )
    found.labels = frozenset({blue.id})
    found.title, found.version = "Renamed", 2
    await run(organization, lambda: items.save(found, based_on=1))
    again = await run(organization, lambda: items.get_by_human_id(organization.id, made.human_id))
    assert (again.title, again.labels, again.version) == ("Renamed", frozenset({blue.id}), 2)
    with pytest.raises(StaleVersion):
        await run(organization, lambda: items.save(found, based_on=1))
    by_human = await run(organization, lambda: items.many_by_human_id(organization.id, [made.human_id, "T-0"]))
    assert list(by_human) == [made.human_id]


async def test_items_are_listed_in_each_contract_order_across_pages_without_gaps_or_repeats(
    work: Any, organization: Any
) -> None:
    made = [
        item_of(organization, 1, priority=Priority.LOW, due_date=dt.date(2027, 1, 1)),
        item_of(organization, 2, priority=Priority.HIGH),
        item_of(organization, 3, priority=Priority.NORMAL, due_date=dt.date(2027, 3, 1)),
        item_of(organization, 4, priority=Priority.HIGH, due_date=dt.date(2027, 1, 1)),
        item_of(organization, 5, priority=Priority.NORMAL, at=T0 + dt.timedelta(minutes=3)),  # ties item 3
    ]
    await add_items(organization, *made)
    visible = ItemQuery(visible_projects=frozenset({organization.project_id}))

    async def listed(sort: ItemSort) -> list[list[str]]:
        query = dataclasses.replace(visible, sort=sort)
        pages = await every_page(lambda page: run(organization, lambda: items.list(organization.id, query, page)), 2)
        return [[item.title for item in page] for page in pages]

    # Items 3 and 5 share their time, and 1 and 4 their due date: the id (item 3's and 1's are lower) breaks ties.
    assert await listed(ItemSort.PRIORITY) == [["Item 4", "Item 2"], ["Item 3", "Item 5"], ["Item 1"]]
    assert await listed(ItemSort.DUE) == [["Item 1", "Item 4"], ["Item 3", "Item 2"], ["Item 5"]]  # no date last
    assert await listed(ItemSort.CREATED) == [["Item 4", "Item 3"], ["Item 5", "Item 2"], ["Item 1"]]


async def test_the_item_list_keeps_to_visible_records_and_applies_its_filters(
    baton: Any, work: Any, organization: Any
) -> None:
    hidden_project, initiative = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, 'org/hidden', 'Hidden', $3)",
            organization.id,
            hidden_project,
            organization.team_id,
        )
        await connection.execute(
            "INSERT INTO initiatives (org_id, id, slug, name) VALUES ($1, $2, 'launch', 'Launch')",
            organization.id,
            initiative,
        )
    blocker = item_of(organization, 1, title="Blocker 100% done")
    made = [
        blocker,
        item_of(organization, 2, title="Blocked one"),
        item_of(organization, 3, project_id=hidden_project, initiative_id=initiative),  # hidden by its project
        item_of(organization, 4, project_id=None, initiative_id=initiative, title="Initiative work"),
        item_of(organization, 5, state=ItemState.DONE, closed_at=T0, closed_by_member_id=organization.member_id),
    ]
    await add_items(organization, *made)
    await run(organization, lambda: graph.add(organization.id, blocker.id, made[1].id, None))
    visible = ItemQuery(
        visible_projects=frozenset({organization.project_id}), visible_initiatives=frozenset({initiative})
    )

    async def titles(**filters: Any) -> list[str]:
        query = dataclasses.replace(visible, sort=ItemSort.CREATED, **filters)
        page = await run(organization, lambda: items.list(organization.id, query, PageRequest(limit=50)))
        return [item.title for item in page.items]

    assert await titles() == ["Item 5", "Initiative work", "Blocked one", "Blocker 100% done"]
    assert await titles(blocked=True) == ["Blocked one"]
    assert await titles(blocked=False) == ["Item 5", "Initiative work", "Blocker 100% done"]
    assert await titles(open=False) == ["Item 5"]
    assert await titles(text="100%") == ["Blocker 100% done"]  # % is a character, not a pattern
    assert await titles(text="t-000000000002") == ["Blocked one"]
    nothing = ItemQuery(visible_projects=frozenset())
    assert (await run(organization, lambda: items.list(organization.id, nothing, PageRequest()))).items == []
    blocker.state, blocker.closed_at, blocker.version = ItemState.DONE, T0, 2
    blocker.closed_by_member_id = organization.member_id
    await run(organization, lambda: items.save(blocker, based_on=1))
    assert await titles(blocked=True) == []  # a closed blocker blocks nothing


async def test_the_hierarchy_is_walked_and_shifted_below_an_item_only(work: Any, organization: Any) -> None:
    root = item_of(organization, 1)
    child = item_of(organization, 2, parent_id=root.id, depth=1)
    grandchild = item_of(organization, 3, parent_id=child.id, depth=2)
    closed = item_of(
        organization,
        4,
        parent_id=root.id,
        depth=1,
        state=ItemState.CANCELED,
        closed_at=T0,
        closed_by_member_id=organization.member_id,
    )
    await add_items(organization, root, child, grandchild, closed)

    async def walk() -> tuple[Any, ...]:
        return (
            await items.subtree_height(organization.id, root.id),
            await items.subtree_height(organization.id, grandchild.id),
            await items.is_ancestor(organization.id, root.id, grandchild.id),
            await items.is_ancestor(organization.id, grandchild.id, root.id),
            await items.is_ancestor(organization.id, root.id, root.id),
            await items.open_children(organization.id, root.id),
            await items.child_counts(organization.id, [root.id, child.id, grandchild.id]),
        )

    assert await run(organization, walk) == (2, 0, True, False, False, [child.human_id], {root.id: 1, child.id: 1})
    await run(organization, lambda: items.shift_depths(organization.id, child.id, 1))
    depths = await run(organization, lambda: items.many(organization.id, [root.id, child.id, grandchild.id]))
    assert [depths[i.id].depth for i in (root, child, grandchild)] == [0, 1, 3]
    pages = await every_page(lambda page: run(organization, lambda: items.children(organization.id, root.id, page)), 1)
    assert [[item.id for item in page] for page in pages] == [[child.id], [closed.id]]


async def test_project_reads_count_and_pick_open_items_branches_and_the_members_now_items(
    baton: Any, work: Any, organization: Any
) -> None:
    initiative = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO initiatives (org_id, id, slug, name) VALUES ($1, $2, 'launch', 'Launch')",
            organization.id,
            initiative,
        )
    me = organization.member_id
    made = [
        item_of(
            organization, 1, bucket=Bucket.NOW, assignee_member_id=me, linked_branch="feat/a", initiative_id=initiative
        ),
        item_of(
            organization,
            2,
            bucket=Bucket.NOW,
            assignee_member_id=me,
            priority=Priority.HIGH,
            state=ItemState.IN_PROGRESS,
        ),
        item_of(organization, 3, bucket=Bucket.NOW, assignee_member_id=me, linked_branch="feat/a"),
        item_of(organization, 4, linked_branch="feat/b", state=ItemState.DONE, closed_at=T0, closed_by_member_id=me),
        item_of(organization, 5, bucket=Bucket.NOW, state=ItemState.DONE, closed_at=T0, closed_by_member_id=me),
    ]
    await add_items(organization, *made)

    async def reads() -> tuple[Any, ...]:
        project = organization.project_id
        return (
            await items.counts(organization.id, project),
            await items.initiative_counts(organization.id, initiative),
            await items.open_branches(organization.id, project),
            [i.human_id for i in await items.open_on_branch(organization.id, project, "feat/a")],
            [i.human_id for i in await items.in_progress(organization.id, project)],
            [row.human_id for row in await items.open_titles(organization.id, project)],
        )

    counts, initiative_counts, branches, on_branch, in_progress, titles = await run(organization, reads)
    assert (counts, initiative_counts) == (ItemCounts(open=3, now=3, done=2), ItemCounts(open=1, now=1, done=0))
    assert (branches, on_branch, in_progress) == (["feat/a"], [made[0].human_id, made[2].human_id], [made[1].human_id])
    assert titles == [made[0].human_id, made[1].human_id, made[2].human_id]
    first = await run(organization, lambda: items.now_items(organization.id, me, [organization.project_id], 2))
    assert [i.human_id for i in first.items] == [made[1].human_id, made[2].human_id]
    assert first.next_cursor is not None
    nowhere = await run(organization, lambda: items.now_items(organization.id, me, [], 2))
    assert (nowhere.items, nowhere.next_cursor) == ([], None)


async def test_the_dependency_graph_adds_edges_once_and_walks_them_through_cycles(work: Any, organization: Any) -> None:
    a, b, c = (item_of(organization, n) for n in (1, 2, 3))
    done = item_of(organization, 4, state=ItemState.DONE, closed_at=T0, closed_by_member_id=organization.member_id)
    await add_items(organization, a, b, c, done)

    async def build() -> tuple[bool, bool]:
        await graph.lock(organization.id)
        first = await graph.add(organization.id, a.id, b.id, organization.member_id)
        again = await graph.add(organization.id, a.id, b.id, organization.member_id)
        await graph.add(organization.id, b.id, c.id, None)
        await graph.add(organization.id, done.id, c.id, None)
        await graph.add(organization.id, c.id, a.id, None)  # a cycle, which the walk must survive
        return first, again

    assert await run(organization, build) == (True, False)

    async def reads() -> tuple[Any, ...]:
        return (
            await graph.reaches(organization.id, a.id, c.id),
            await graph.reaches(organization.id, c.id, done.id),
            [(r.blocker_human_id, r.blocker_state) for r in await graph.blockers(organization.id, c.id)],
            [r.blocked_human_id for r in await graph.blocking(organization.id, a.id)],
            await graph.open_blockers(organization.id, [c.id, done.id]),
        )

    reached, back, blockers, blocking, open_blockers = await run(organization, reads)
    assert (reached, back) == (True, False)
    assert blockers == [(b.human_id, ItemState.READY), (done.human_id, ItemState.DONE)]
    assert (blocking, open_blockers) == ([b.human_id], {c.id: [b.human_id]})
    assert await run(organization, lambda: graph.remove(organization.id, a.id, b.id)) is True
    assert await run(organization, lambda: graph.remove(organization.id, a.id, b.id)) is False


def sha(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()


async def test_a_plan_keeps_its_current_body_anchors_and_revisions_and_a_stale_save_writes_nothing(
    work: Any, organization: Any
) -> None:
    author = Attribution(organization.id, TrustLevel.DEVICE_CLI, member_id=organization.member_id)

    async def make() -> tuple[Plan, Revision]:
        body = await stored(organization, "body", "# Plan\nR1 export")
        reason = await stored(organization, "reason", "first draft")
        plan = Plan(
            uuid.uuid4(),
            organization.id,
            "P-000000000001",
            PlanKind.SPEC,
            organization.project_id,
            None,
            "Export",
            body,
            sha(body.text),
            T0,
            T0,
            anchors={"R1": Anchor("R1", "Export", 1)},
        )
        revision = Revision(
            plan.id, 1, body, sha(body.text), True, reason, T0, organization.member_id, attribution=author
        )
        await plans.add(plan, revision)
        return plan, revision

    plan, first = await run(organization, make)

    async def revise() -> Revision:
        body = await stored(organization, "body", "# Plan\nR1 export\nR2 import")
        reason = await stored(organization, "reason", "adds import")
        revision = Revision(plan.id, 2, body, sha(body.text), True, reason, T0 + dt.timedelta(hours=1), None)
        plan.body, plan.sha256, plan.version = body, revision.sha256, 2
        plan.updated_at = revision.created_at
        plan.anchors["R2"] = Anchor("R2", "Import", 2)
        await plans.save(plan, based_on=1, revision=revision)
        return revision

    second = await run(organization, revise)
    with pytest.raises(StaleVersion):  # a concurrent writer that also read version 1 and wrote its version 2
        await run(organization, lambda: plans.save(plan, based_on=1, revision=second))
    found = await run(organization, lambda: plans.get_by_human_id(organization.id, plan.human_id))
    assert (found.body.text, found.version, sorted(found.anchors)) == ("# Plan\nR1 export\nR2 import", 2, ["R1", "R2"])
    assert found.last_revised_by_member_id is None  # the member of the last changed body, here none
    pages = await every_page(lambda page: run(organization, lambda: plans.revisions(organization.id, plan.id, page)), 1)
    assert [[r.version for r in page] for page in pages] == [[2], [1]]
    oldest = await run(organization, lambda: plans.revision(organization.id, plan.id, 1))
    assert (oldest.reason.text, oldest.attribution, oldest.body.text) == ("first draft", author, first.body.text)
    query = PlanQuery(visible_projects=frozenset({organization.project_id}), state=PlanState.DRAFT)
    listed = await run(organization, lambda: plans.list(organization.id, query, PageRequest()))
    assert [p.human_id for p in listed.items] == [plan.human_id]


async def test_label_names_are_unique_ignoring_case_and_listed_and_found_by_their_key(
    work: Any, organization: Any
) -> None:
    made = [Label(uuid.uuid4(), organization.id, name, "#aa0000", T0) for name in ("beta", "Alpha", "gamma")]

    async def add() -> None:
        for label in made:
            await labels.add(label)

    await run(organization, add)
    with pytest.raises(DuplicateRecord):
        await run(organization, lambda: labels.add(Label(uuid.uuid4(), organization.id, "ALPHA", None, T0)))
    pages = await every_page(lambda page: run(organization, lambda: labels.list(organization.id, page)), 2)
    assert [[label.name for label in page] for page in pages] == [["Alpha", "beta"], ["gamma"]]
    keys = [label_key(" Alpha"), label_key("GAMMA"), label_key("delta")]
    found = await run(organization, lambda: labels.by_keys(organization.id, keys))
    assert {key: label.name for key, label in found.items()} == {"alpha": "Alpha", "gamma": "gamma"}


async def test_comments_read_their_mentions_hide_deleted_text_and_list_oldest_first(
    baton: Any, work: Any, organization: Any
) -> None:
    item = item_of(organization, 1)
    await add_items(organization, item)
    author = Attribution(
        organization.id,
        TrustLevel.DEVICE_HOOK,
        member_id=organization.member_id,
        agent_id=organization.agent_id,
        device_id=organization.device_id,
    )

    async def write() -> list[Comment]:
        made = []
        for n in range(3):
            text = await stored(organization, "comment", f"Comment {n}")
            comment = Comment(uuid.uuid4(), organization.id, item.id, author, text, T0 + dt.timedelta(minutes=n))
            await comments.add(comment)
            made.append(comment)
        return made

    made = await run(organization, write)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO mentions (org_id, id, source_type, source_id, team_id) VALUES ($1, $2, 'comment', $3, $4)",
            organization.id,
            uuid.uuid4(),
            made[0].id,
            organization.team_id,
        )
    made[1].deleted_at, made[1].version = T0 + dt.timedelta(hours=1), 2
    await run(organization, lambda: comments.save(made[1], based_on=1))
    with pytest.raises(StaleVersion):
        await run(organization, lambda: comments.save(made[1], based_on=1))
    pages = await every_page(
        lambda page: run(organization, lambda: comments.for_item(organization.id, item.id, page)), 2
    )
    listed = [comment for page in pages for comment in page]
    assert [c.text.text for c in listed] == ["Comment 0", "", "Comment 2"]
    assert [len(page) for page in pages] == [2, 1]
    assert listed[0].mentions == (organization.team_id,)
    assert {c.attribution for c in listed} == {author}
    assert (await run(organization, lambda: comments.get(organization.id, made[1].id))).deleted_at is not None


async def test_comments_name_their_items_in_one_read(work: Any, organization: Any) -> None:
    """A page of search hits names each comment's item (AC-149): one read for every comment, none for an unknown id."""
    first, second = item_of(organization, 1), item_of(organization, 2)
    await add_items(organization, first, second)
    author = Attribution(organization.id, TrustLevel.DEVICE_HOOK, member_id=organization.member_id)

    async def write() -> list[Comment]:
        made = []
        for n, on in enumerate((first, second, first)):
            text = await stored(organization, "comment", f"Comment {n}")
            comment = Comment(uuid.uuid4(), organization.id, on.id, author, text, T0 + dt.timedelta(minutes=n))
            await comments.add(comment)
            made.append(comment)
        return made

    made = await run(organization, write)
    wanted = [made[0].id, made[1].id, made[2].id, uuid.uuid4()]
    found = await run(organization, lambda: comments.items_of(organization.id, wanted))
    assert found == {made[0].id: first.id, made[1].id: second.id, made[2].id: first.id}


async def test_a_member_watches_an_item_once(work: Any, organization: Any) -> None:
    first, second = item_of(organization, 1), item_of(organization, 2)
    await add_items(organization, first, second)
    me = organization.member_id
    assert await run(organization, lambda: watchers.add(organization.id, first.id, me)) is True
    assert await run(organization, lambda: watchers.add(organization.id, first.id, me)) is False
    assert await run(organization, lambda: watchers.watchers(organization.id, first.id)) == [me]
    assert await run(organization, lambda: watchers.watching(organization.id, me, [first.id, second.id])) == {first.id}
    assert await run(organization, lambda: watchers.remove(organization.id, first.id, me)) is True
    assert await run(organization, lambda: watchers.watchers(organization.id, first.id)) == []


async def test_search_ranks_the_visible_documents_of_the_asked_kinds_and_pages_inside_them(
    work: Any, organization: Any
) -> None:
    hidden_project = uuid.uuid4()
    documents = [
        SearchDocument(
            DocumentKind.ITEM,
            uuid.UUID(int=1, version=4),
            "Refund export",
            "refund refund export",
            organization.project_id,
        ),
        SearchDocument(
            DocumentKind.ITEM, uuid.UUID(int=2, version=4), "Exportación", "refund", organization.project_id
        ),
        SearchDocument(
            DocumentKind.PLAN, uuid.UUID(int=3, version=4), "Refund plan", "refund", organization.project_id
        ),
        SearchDocument(DocumentKind.ITEM, uuid.UUID(int=4, version=4), "Hidden refund", "refund", hidden_project),
        SearchDocument(DocumentKind.INITIATIVE, uuid.UUID(int=5, version=4), "Refunds everywhere", "refund"),
    ]

    async def index() -> None:
        for document in documents:
            await search.upsert(organization.id, document)

    await run(organization, index)

    async def find(query: str, kinds: Any, limit: int = 20, offset: int = 0) -> list[Any]:
        hits = await run(
            organization,
            lambda: search.search(
                organization.id, query, project_ids=[organization.project_id], kinds=kinds, limit=limit, offset=offset
            ),
        )
        return [(hit.kind, hit.record_id.int & 0xFF) for hit in hits]

    everything = await find("refund", list(DocumentKind))
    assert everything[0] == (DocumentKind.ITEM, 1)  # the most occurrences rank first
    assert sorted(record for _, record in everything) == [1, 2, 3, 5]  # never the hidden project's
    assert await find("exportacion", [DocumentKind.ITEM]) == [(DocumentKind.ITEM, 2)]  # accents do not matter
    assert await find("refund", list(DocumentKind), limit=2, offset=1) == everything[1:3]
    assert await find("refund", []) == []
    await run(organization, lambda: search.remove(organization.id, DocumentKind.ITEM, documents[0].record_id))
    assert (DocumentKind.ITEM, 1) not in await find("refund", list(DocumentKind))
