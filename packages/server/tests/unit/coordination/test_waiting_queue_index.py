"""The waiting queue's index (``WaitingQueue``): a claim is tested only against the waiters whose patterns' literal
prefixes lie on one line with its own, and the answer is exactly what testing every waiter answers, in queue order:
for overlapping patterns, a prefix, a glob, a whole-document claim and a synced folder's claims."""

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Mapping

from hypothesis import example, given, settings
from hypothesis import strategies as st
from pyfly.data.transaction.registry import TransactionManagerRegistry, bind_registry

from baton_server.coordination.application.commands import ClaimQuery, ListClaims
from baton_server.coordination.application.handlers import ListClaimsHandler
from baton_server.coordination.application.views import ClaimViews, WaitingQueue
from baton_server.coordination.domain.claims import Claim, ClaimState, ResourceKind
from baton_server.shared.kernel.pagination import Cursor, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole
from packages.server.tests.unit.coordination.builders import SOURCE, START, path_claim, session
from packages.server.tests.unit.coordination.fakes import MemoryClaims, MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import BEN as BEN_CALLER
from packages.server.tests.unit.coordination.test_claim_service import World
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager
from packages.server.tests.web.support import FakeReferences

HIDDEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")

BEN = session("ben")
REPORT = "https://acme.sharepoint.com/sites/research/Shared/report.docx"
LIBRARY = "https://acme.sharepoint.com/sites/research/Shared/"
OTHER_FOLDER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000f01d2")
SUB_FOLDER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000f01d3")
SUB_LIBRARY = LIBRARY + "src/"
"""What ``SUB_FOLDER`` syncs: the library's ``src/`` folder, so its ``api/users.py`` is the library's
``src/api/users.py`` and its own prefixes are not its keys in the library."""


def waiting(*patterns: str, at: int = 0, branch: str = "**") -> Claim:
    return path_claim(BEN, *patterns, state=ClaimState.WAITING, at=START + dt.timedelta(seconds=at), branch=branch)


def document(uri: str = REPORT, *, at: int = 0) -> Claim:
    """A claim of a whole document, waiting."""
    claim = waiting("x", at=at)
    return dataclasses.replace(claim, kind=ResourceKind.DOC, patterns=(), doc_uri=uri, scope="doc:acme")


def synced(*patterns: str, at: int = 0, source: uuid.UUID = OTHER_FOLDER, library: str = LIBRARY) -> Claim:
    """A path claim in a folder that syncs the documents' library or a folder of it (D75), waiting: by default
    another folder than the plain path claims' source."""
    claim = waiting(*patterns, at=at)
    return dataclasses.replace(claim, source_id=source, doc_uri=library)


def every_waiter(waiters: list[Claim], claim: Claim) -> list[Claim]:
    """The answer of testing each waiter in queue order, which the index must give."""
    return [waiter for waiter in waiters if waiter.id != claim.id and waiter.overlaps(claim)]


def test_a_claim_is_queued_behind_exactly_the_waiters_it_overlaps() -> None:
    root = waiting("**", at=0)
    api = waiting("src/api/**", at=1)
    users = waiting("src/api/users.py", at=2)
    tests = waiting("tests/**", at=3)
    glob = waiting("src/*/users.py", at=4)
    named = waiting("src/a*/**", at=5)
    whole = document(at=6)
    folder = synced("report.docx", at=7)
    waiters = [root, api, users, tests, glob, named, whole, folder]
    queue = WaitingQueue(waiters)

    assert queue.overlapping(waiting("src/api/users.py", at=9)) == [root, api, users, glob, named]
    assert queue.overlapping(waiting("src/**", at=9)) == [root, api, users, glob, named], "a prefix"
    assert queue.overlapping(waiting("*/api/*.py", at=9)) == [root, api, users, tests, glob, named], "a glob"
    assert queue.overlapping(waiting("docs/**", at=9)) == [root]
    assert queue.overlapping(document(at=9)) == [whole, folder], "a whole document: its own claim and the folder"
    assert queue.overlapping(api) == [root, users, glob, named], "a waiter is not in its own queue"


SEGMENTS = st.sampled_from(["src", "Src", "api", "a*", "*", "**", "users.py", "tests"])
PATTERNS = st.lists(SEGMENTS, min_size=1, max_size=4).map("/".join).filter(lambda text: "**/**" not in text)
BRANCHES = st.sampled_from(["**", "main", "feat/*"])


@st.composite
def claims(draw: st.DrawFn, at: int) -> Claim:
    kind = draw(st.sampled_from(["path", "path", "path", "document", "synced", "synced-sub", "synced-here"]))
    if kind == "document":
        return document(draw(st.sampled_from([REPORT, LIBRARY, "https://docs.example/plan.docx"])), at=at)
    patterns = draw(st.lists(PATTERNS, min_size=1, max_size=3, unique=True))
    if kind == "synced":
        return synced(*patterns, at=at)
    if kind == "synced-sub":  # compared in the library's keys, which its own prefixes do not give
        return synced(*patterns, at=at, source=SUB_FOLDER, library=SUB_LIBRARY)
    if kind == "synced-here":  # in the plain claims' own source, so compared with them by its patterns
        return synced(*patterns, at=at, source=SOURCE)
    return waiting(*patterns, at=at, branch=draw(BRANCHES))


@st.composite
def queues(draw: st.DrawFn) -> tuple[list[Claim], Claim]:
    size = draw(st.integers(min_value=0, max_value=12))
    waiters = [draw(claims(n)) for n in range(size)]
    probe = draw(st.one_of(claims(99), st.sampled_from(waiters) if waiters else claims(99)))
    return waiters, probe


@settings(max_examples=400, deadline=None)
@given(queues())
@example(([synced("api/users.py", source=SUB_FOLDER, library=SUB_LIBRARY)], synced("src/api/**", at=99)))
@example(([synced("src/**", source=SOURCE)], waiting("src/api/users.py", at=99)))
def test_the_index_answers_what_testing_every_waiter_answers(case: tuple[list[Claim], Claim]) -> None:
    waiters, probe = case
    assert WaitingQueue(waiters).overlapping(probe) == every_waiter(waiters, probe)


class CountingProjects(MemoryClaims):
    """The in-memory store as the portfolio, counting how often the reader's project roles are read."""

    def __init__(self, world: World) -> None:
        self.__dict__.update(world.store.__dict__)
        self.role_reads = 0

    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        self.role_reads += 1
        return await super().role_of(principal, project_id)

    async def project_roles(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, ProjectRole]:
        self.role_reads += 1
        return await super().project_roles(principal, project_ids)

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        self.role_reads += 1
        return await super().visible_projects(principal)


async def test_a_claim_list_reads_the_readers_project_roles_once_whatever_the_number_of_claims() -> None:
    """listClaims tests each claim's project against the reader's roles, read once per request: a list of 500
    claims spent about 14% of its time reading them again for every claim."""
    world = World()
    for n in range(4):
        await world.claim(BEN_CALLER, f"src/part-{n}/**")
    next(iter(world.store.rows.values())).project_id = HIDDEN
    world.store.hidden_projects.add(HIDDEN)
    projects = CountingProjects(world)
    views = ClaimViews(FakeReferences(), projects, MemoryItems(), world.clock, projects=projects)
    handler = ListClaimsHandler(projects, views, projects)

    registry = TransactionManagerRegistry()
    registry.register(MemoryTransactionManager(), default=True)
    with bind_registry(registry):
        page = await handler.do_handle(ListClaims(BEN_CALLER, ClaimQuery(states=(ClaimState.GRANTED,))))

    assert len(page.items) == 3, "the claim of a project the reader may not see is left out"
    assert projects.role_reads == 1


async def test_a_claim_lists_pages_and_cursors_name_only_claims_the_reader_may_see() -> None:
    """AC-72 (in part: the default page size).

    The projects are filtered in the read itself: a page that ended on a claim of a project the reader may not
    see handed out its time and id in the cursor (a cursor is base64 JSON, D185)."""
    world = World()
    claims = [(await world.claim(BEN_CALLER, f"src/part-{n}/**")).claim for n in range(5)]
    hidden = {claims[1].id, claims[3].id}
    for claim_id in hidden:
        world.store.rows[claim_id].project_id = HIDDEN
    world.store.hidden_projects.add(HIDDEN)
    projects = CountingProjects(world)
    views = ClaimViews(FakeReferences(), projects, MemoryItems(), world.clock, projects=projects)
    handler = ListClaimsHandler(projects, views, projects)
    registry = TransactionManagerRegistry()
    registry.register(MemoryTransactionManager(), default=True)

    shown: list[uuid.UUID] = []
    named: list[uuid.UUID | None] = []
    after: Cursor | None = None
    with bind_registry(registry):
        for _ in range(5):
            wanted = ClaimQuery(states=(ClaimState.GRANTED,), page=PageRequest(limit=2, after=after))
            page = await handler.do_handle(ListClaims(BEN_CALLER, wanted))
            shown += [view.claim.id for view in page.items]
            if page.next_cursor is None:
                break
            after = Cursor.decode(page.next_cursor)
            named.append(after.id)

    assert sorted(shown) == sorted(claim.id for claim in claims if claim.id not in hidden)
    assert named, "the list took more than one page"
    assert not hidden & set(named), "no cursor names a claim the reader may not see"


async def listed(world: World, reader: Principal) -> tuple[list[Claim], CountingProjects]:
    """The granted claims ``reader`` lists, and the portfolio that counted its role reads."""
    projects = CountingProjects(world)
    views = ClaimViews(FakeReferences(), projects, MemoryItems(), world.clock, projects=projects)
    registry = TransactionManagerRegistry()
    registry.register(MemoryTransactionManager(), default=True)
    with bind_registry(registry):
        page = await ListClaimsHandler(projects, views, projects).do_handle(
            ListClaims(reader, ClaimQuery(states=(ClaimState.GRANTED,)))
        )
    return [view.claim for view in page.items], projects


async def test_a_claim_list_leaves_out_the_projects_outside_the_readers_token() -> None:
    """A token limited to some projects lists only their claims, though its member has a role in the others."""
    world = World()
    kept = [(await world.claim(BEN_CALLER, f"src/part-{n}/**")).claim for n in range(2)]
    other = (await world.claim(BEN_CALLER, "docs/**")).claim
    world.store.rows[other.id].project_id = HIDDEN  # the member has a role there; the token does not reach it
    limited = dataclasses.replace(BEN_CALLER, project_ids=frozenset({kept[0].project_id or HIDDEN}))

    claims, _ = await listed(world, limited)

    assert [claim.id for claim in claims] == [claim.id for claim in kept]


async def test_a_claim_list_with_no_project_the_reader_may_see_lists_nothing_after_one_read_of_its_projects() -> None:
    world = World()
    for n in range(2):
        await world.claim(BEN_CALLER, f"src/part-{n}/**")
    elsewhere = dataclasses.replace(BEN_CALLER, project_ids=frozenset({HIDDEN}))

    claims, projects = await listed(world, elsewhere)

    assert claims == []
    assert projects.role_reads == 1, "the reader's projects are read once, before the claims, to filter the read"
