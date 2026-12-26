"""How much work a check and a claim view do, by the number of pattern tests they make (claims.md P2, ADR 0038's
check budgets): a check tests each path only against the claims whose pattern prefix is one of its ancestors, and a
claim view tests each distinct waiter of its scope once, so neither grows with the product of claims and waiters.

The counts are the observable cost: a check of 1,000 paths against 1,000 claims elsewhere in the source made a
million coverage tests, and a view of a claim behind 200 identical root-like waiters made 400 overlap tests."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from baton_protocol.paths import Pattern, path_key
from baton_server.coordination.application.views import ClaimViews, WaitingQueue, queue_length
from baton_server.coordination.domain.claims import Claim, ClaimPattern, ClaimState, Holder, Mode
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.coordination.domain.scope import PathAnswer, check_path, check_paths
from packages.server.tests.unit.coordination.builders import START, path_claim, session
from packages.server.tests.unit.coordination.fakes import MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import ANA, World
from packages.server.tests.unit.coordination.test_claim_service import BEN as BEN_P
from packages.server.tests.web.support import FakeReferences

BEN = session("ben")
CAI = session("cai")
CALLER = Holder(ANA.session_id, ANA.member_id)


@pytest.fixture
def coverage_tests(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts every coverage test of a pattern against a path."""
    counted = [0]
    original: Callable[[Pattern, tuple[str, ...]], bool] = Pattern.covers_path

    def counting(pattern: Pattern, key: tuple[str, ...]) -> bool:
        counted[0] += 1
        return original(pattern, key)

    monkeypatch.setattr(Pattern, "covers_path", counting)
    return counted


@pytest.fixture
def overlap_tests(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts every overlap test between two claims."""
    counted = [0]
    original: Callable[[Claim, Claim], Any] = Claim.overlap_with

    def counting(claim: Claim, other: Claim) -> Any:
        counted[0] += 1
        return original(claim, other)

    monkeypatch.setattr(Claim, "overlap_with", counting)
    return counted


@pytest.fixture
def live_tests(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts every liveness test of a claim."""
    counted = [0]
    original: Callable[[Claim, dt.datetime], bool] = Claim.live

    def counting(claim: Claim, now: dt.datetime) -> bool:
        counted[0] += 1
        return original(claim, now)

    monkeypatch.setattr(Claim, "live", counting)
    return counted


def _keyed(paths: list[str]) -> list[tuple[str, tuple[str, ...]]]:
    return [(path, path_key(path)) for path in paths]


def test_a_check_tests_each_path_only_against_the_claims_under_its_ancestors(coverage_tests: list[int]) -> None:
    elsewhere = [path_claim(BEN, f"data/table-{index}/**") for index in range(1000)]
    chapters = path_claim(CAI, "chapters/**")
    paths = [f"chapters/{index:04}.md" for index in range(1000)]
    answers = check_paths(
        _keyed(paths), None, [*elsewhere, chapters], caller=CALLER, mode=Mode.EXCLUSIVE, exempt=(), now=START
    )
    assert {answer.answer for answer in answers} == {PathAnswer.CONFLICT}
    assert all(answer.claims == (chapters,) for answer in answers)
    assert coverage_tests[0] == 1000, "one coverage test per path: chapters/** is the only claim under chapters/"


def test_a_root_like_claim_is_a_candidate_of_every_path(coverage_tests: list[int]) -> None:
    root = path_claim(BEN, "**/*.md", mode=Mode.SHARED)
    elsewhere = [path_claim(CAI, f"data/table-{index}/**") for index in range(50)]
    paths = ["chapters/01.md", "data/table-7/rows.csv", "README.md"]
    answers = check_paths(
        _keyed(paths), None, [root, *elsewhere], caller=CALLER, mode=Mode.SHARED, exempt=(), now=START
    )
    assert [answer.answer for answer in answers] == [PathAnswer.LISTED, PathAnswer.CONFLICT, PathAnswer.LISTED]
    assert answers[1].claims == (elsewhere[7],)
    assert coverage_tests[0] == 1 + 2 + 1, "the root-like claim for every path, data/table-7/** for its own path"


ROOT_PATTERNS = ("**/*.md", "**/*.csv", "*.txt", "**/README*")
"""The few patterns a source's many root-level claims share (the NFR-6 load: 196 of a path's 200 candidates)."""


def test_root_level_claims_sharing_a_few_patterns_cost_one_coverage_test_per_pattern_and_path(
    coverage_tests: list[int],
) -> None:
    roots = [
        path_claim(session(f"writer-{index}"), ROOT_PATTERNS[index % len(ROOT_PATTERNS)], mode=Mode.SHARED)
        for index in range(196)
    ]
    chapters = path_claim(CAI, "chapters/**")
    paths = [f"chapters/{index:04}.md" for index in range(100)] + ["notes/plan.md", "data/rows.csv"]
    answers = check_paths(
        _keyed(paths), None, [*roots, chapters], caller=CALLER, mode=Mode.SHARED, exempt=(), now=START
    )
    assert {answer.answer for answer in answers[:100]} == {PathAnswer.CONFLICT}
    assert all(answer.claims == (chapters,) for answer in answers[:100])
    assert answers[100].answer is PathAnswer.LISTED
    assert answers[100].claims == tuple(roots[0::4]), "every root claim of **/*.md, in the candidates' order"
    assert answers[101].claims == tuple(roots[1::4])
    assert coverage_tests[0] == 100 * (4 + 1) + 4 + 4, "the 4 shared patterns once per path, not 196 claims"


def test_a_check_tests_each_candidates_liveness_once_whatever_the_number_of_paths(live_tests: list[int]) -> None:
    tables = [path_claim(BEN, f"data/table-{index}/**") for index in range(10)]
    root = path_claim(CAI, "**", mode=Mode.SHARED)
    paths = [f"data/table-{index % 10}/part-{index}.csv" for index in range(300)]
    answers = check_paths(_keyed(paths), None, [*tables, root], caller=CALLER, mode=Mode.SHARED, exempt=(), now=START)
    assert all(answer.answer is PathAnswer.CONFLICT for answer in answers)
    assert live_tests[0] == 11, "one liveness test per candidate of the check, not per candidate of each path"


def _counting_pattern_reads(claims: list[Claim]) -> list[int]:
    """Counts every read of these claims' pattern lists: how often a check walks its candidates."""
    reads = [0]

    class Counted(tuple[ClaimPattern, ...]):
        def __iter__(self) -> Iterator[ClaimPattern]:
            reads[0] += 1
            return super().__iter__()

    for claim in claims:
        claim.patterns = Counted(claim.patterns)
    return reads


def test_a_check_walks_a_sources_root_level_claims_once_not_once_per_path() -> None:
    """200 root-level claims share 4 patterns (the NFR-6 load): a check tests the 4 shared patterns for each path and
    walks the 200 claims only when one of their patterns covers the path, so free paths cost 4 tests, not 200 claims
    (the 10,000-path check spent a second walking them for its 8,000 free paths)."""
    roots = [
        path_claim(session(f"writer-{index}"), ROOT_PATTERNS[index % len(ROOT_PATTERNS)], mode=Mode.SHARED)
        for index in range(200)
    ]
    chapters = path_claim(CAI, "chapters/**")
    candidates = [*roots, chapters]
    reads = _counting_pattern_reads(candidates)
    paths = [f"notes/{index:04}.txt" for index in range(500)]

    answers = check_paths(_keyed(paths), None, candidates, caller=CALLER, mode=Mode.SHARED, exempt=(), now=START)

    assert {answer.answer for answer in answers} == {PathAnswer.OK}
    assert reads[0] <= len(candidates), "each candidate's patterns read once for the check, not once per path"


def test_a_root_level_claims_own_literal_pattern_is_tested_only_for_the_paths_under_it(
    coverage_tests: list[int],
) -> None:
    """66 of the NFR-6 load's 200 root-level claims carry a second pattern of their own (``*.md`` and one file
    elsewhere), so each is a group of its own beside every path: a check tests a pattern only for the paths under its
    prefix, so a free path costs a test per root-level pattern, not one more per such file (the 10,000-path check
    spent most of its decide stage testing those 66 files for every path)."""
    editors = [
        path_claim(session(f"editor-{index}"), "*.md", f"archive/drafts/chapter-{index}.docx", mode=Mode.SHARED)
        for index in range(66)
    ]
    writers = [
        path_claim(session(f"writer-{index}"), ROOT_PATTERNS[index % len(ROOT_PATTERNS)], mode=Mode.SHARED)
        for index in range(134)
    ]
    paths = [f"notes/{index:04}.txt" for index in range(100)] + ["archive/drafts/chapter-7.docx", "README.md"]

    answers = check_paths(
        _keyed(paths), None, [*editors, *writers], caller=CALLER, mode=Mode.SHARED, exempt=(), now=START
    )

    assert {answer.answer for answer in answers[:100]} == {PathAnswer.OK}
    assert (answers[100].answer, answers[100].claims) == (PathAnswer.LISTED, (editors[7],))
    readme = tuple(writer for index, writer in enumerate(writers) if index % 4 in (0, 3))
    assert answers[101].claims == (*editors, *readme), "*.md, **/*.md and **/README* cover README.md"
    assert coverage_tests[0] == 100 * 5 + (5 + 1) + 5, (
        "the 5 root-level patterns for each path, and a file's own pattern only for that file"
    )


def test_a_check_tests_an_exempt_pattern_only_for_the_paths_under_its_prefix(coverage_tests: list[int]) -> None:
    """The default exempt list names 10 files at the root (lock files) beside 7 root-like patterns: a path outside
    those 10 files is tested against the 7 root-like ones only."""
    exempt = CoordinationPolicy().exempt()
    assert sum(1 for pattern in exempt if pattern.root_like) == 7
    paths = [f"drafts/new-{index}.md" for index in range(100)]

    answers = check_paths(_keyed(paths), None, [], caller=CALLER, mode=Mode.SHARED, exempt=exempt, now=START)

    assert {answer.answer for answer in answers} == {PathAnswer.OK}
    assert coverage_tests[0] == 100 * 7, "the 7 root-like exempt patterns for each path, not the 10 files at the root"
    exempted = check_paths(
        _keyed(["package-lock.json", "web/node_modules/app.js", "Cargo.lock"]),
        None,
        [],
        caller=CALLER,
        mode=Mode.SHARED,
        exempt=exempt,
        now=START,
    )
    assert [answer.answer for answer in exempted] == [PathAnswer.EXEMPT] * 3


SEGMENTS = st.sampled_from(["a", "b", "A", "*", "a*", "*b", "**"])
PATH_SEGMENTS = st.sampled_from(["a", "b", "A", "ab", "c.md"])


@st.composite
def _claims(draw: st.DrawFn) -> list[Claim]:
    holders = [CALLER, BEN, CAI]
    found: list[Claim] = []
    for _ in range(draw(st.integers(0, 6))):
        patterns = ["/".join(draw(st.lists(SEGMENTS, min_size=1, max_size=3))) for _ in range(draw(st.integers(1, 2)))]
        claim = path_claim(
            draw(st.sampled_from(holders)),
            *patterns,
            mode=draw(st.sampled_from(list(Mode))),
            branch=draw(st.sampled_from(["**", "main", "feat/*"])),
            lease=dt.timedelta(minutes=draw(st.sampled_from([-1, 10]))),
            exempt_exact=draw(st.booleans()),
        )
        found.append(claim)
    return found


@settings(max_examples=300, deadline=None)
@given(
    candidates=_claims(),
    paths=st.lists(st.lists(PATH_SEGMENTS, min_size=1, max_size=3).map("/".join), min_size=1, max_size=4),
    branch=st.sampled_from([None, "main", "feat/x"]),
    mode=st.sampled_from(list(Mode)),
)
def test_the_indexed_check_answers_what_testing_every_candidate_answers(
    candidates: list[Claim], paths: list[str], branch: str | None, mode: Mode
) -> None:
    from baton_protocol.paths import parse_pattern

    branch_key = parse_pattern(branch, branch=True).key if branch else None
    exempt = (parse_pattern("a/c.md"),)
    indexed = check_paths(_keyed(paths), branch_key, candidates, caller=CALLER, mode=mode, exempt=exempt, now=START)
    one_by_one = [
        check_path(path, key, branch_key, candidates, caller=CALLER, mode=mode, exempt=exempt, now=START)
        for path, key in _keyed(paths)
    ]
    assert indexed == one_by_one


@st.composite
def _claims_sharing_patterns(draw: st.DrawFn) -> list[Claim]:
    """Up to 12 claims of different holders, modes, branches, leases and exempt flags whose patterns come from a pool
    of at most 3: the shape where one coverage test answers for many claims."""
    pool = draw(st.lists(st.lists(SEGMENTS, min_size=1, max_size=3).map("/".join), min_size=1, max_size=3, unique=True))
    holders = [CALLER, BEN, CAI]
    return [
        path_claim(
            draw(st.sampled_from(holders)),
            *draw(st.lists(st.sampled_from(pool), min_size=1, max_size=2)),
            mode=draw(st.sampled_from(list(Mode))),
            branch=draw(st.sampled_from(["**", "main", "feat/*"])),
            lease=dt.timedelta(minutes=draw(st.sampled_from([-1, 10]))),
            exempt_exact=draw(st.booleans()),
        )
        for _ in range(draw(st.integers(0, 12)))
    ]


@settings(max_examples=300, deadline=None)
@given(
    candidates=_claims_sharing_patterns(),
    paths=st.lists(st.lists(PATH_SEGMENTS, min_size=1, max_size=3).map("/".join), min_size=1, max_size=4),
    branch=st.sampled_from([None, "main", "feat/x"]),
    mode=st.sampled_from(list(Mode)),
)
def test_a_check_testing_each_shared_pattern_once_answers_what_testing_every_candidate_answers(
    candidates: list[Claim], paths: list[str], branch: str | None, mode: Mode
) -> None:
    from baton_protocol.paths import parse_pattern

    branch_key = parse_pattern(branch, branch=True).key if branch else None
    exempt = (parse_pattern("a/c.md"),)
    indexed = check_paths(_keyed(paths), branch_key, candidates, caller=CALLER, mode=mode, exempt=exempt, now=START)
    one_by_one = [
        check_path(path, key, branch_key, candidates, caller=CALLER, mode=mode, exempt=exempt, now=START)
        for path, key in _keyed(paths)
    ]
    assert indexed == one_by_one


GROUP_POOL = st.sampled_from(
    [
        *("**", "*.md", "a/**", "a/*", "a/c.md", "a/b", "b/**", "b/a", "a/b/**", "**/c.md", "a/b/c.md", "c.md/x"),
        *("Straße/**", "STRASSE/*.md", "\u00e9/c.md", "**/E\u0301*", "*ß*"),
    ]
)
"""Patterns that overlap, root-like ones beside literals elsewhere, literal keys equal to checked paths, above and
below them, the exempt path ``a/c.md`` itself, and Unicode text that folds (``ß`` and ``SS``, NFC and NFD written
as escapes, case)."""
GROUP_PATHS = st.sampled_from(
    [
        *("a/c.md", "a/b", "a/b/c.md", "b/a", "c.md", "a/x.md", "b/c.md"),
        *("strasse/c.md", "STRAßE/x.md", "e\u0301/c.md", "\u00c9/c.md", "\u00e9", "aß/x"),
    ]
)
GROUP_EXEMPT = st.sampled_from(
    [(), ("a/c.md",), ("a/c.md", "b/**"), ("**/c.md", "a/b", "c.md"), ("Straße/**", "**/\u00e9*", "a/b/c.md")]
)
"""No exempt list, literals, root-like patterns beside literals, and Unicode exempt patterns."""


@st.composite
def _claims_in_groups(draw: st.DrawFn) -> list[Claim]:
    """Up to 24 claims whose pattern sets repeat, so a check groups them: the same pattern lists under different
    holders, the caller's own among them, modes, branches, lapsed leases and exact claims on the exempt path."""
    sets = draw(st.lists(st.lists(GROUP_POOL, min_size=1, max_size=2, unique=True), min_size=1, max_size=4))
    holders = [CALLER, BEN, CAI]
    return [
        path_claim(
            draw(st.sampled_from(holders)),
            *draw(st.sampled_from(sets)),
            mode=draw(st.sampled_from(list(Mode))),
            branch=draw(st.sampled_from(["**", "main", "feat/*"])),
            lease=dt.timedelta(minutes=draw(st.sampled_from([-1, 10]))),
            exempt_exact=draw(st.booleans()),
        )
        for _ in range(draw(st.integers(0, 24)))
    ]


@settings(max_examples=600, deadline=None)
@given(
    candidates=_claims_in_groups(),
    paths=st.lists(GROUP_PATHS, min_size=1, max_size=5),
    branch=st.sampled_from([None, "main", "feat/x"]),
    mode=st.sampled_from(list(Mode)),
    exempt=GROUP_EXEMPT,
)
def test_a_check_of_claims_grouped_by_their_patterns_answers_what_the_one_by_one_check_answers(
    candidates: list[Claim], paths: list[str], branch: str | None, mode: Mode, exempt: tuple[str, ...]
) -> None:
    from baton_protocol.paths import parse_pattern

    branch_key = parse_pattern(branch, branch=True).key if branch else None
    excluded = tuple(parse_pattern(pattern) for pattern in exempt)
    grouped = check_paths(_keyed(paths), branch_key, candidates, caller=CALLER, mode=mode, exempt=excluded, now=START)
    one_by_one = [
        check_path(path, key, branch_key, candidates, caller=CALLER, mode=mode, exempt=excluded, now=START)
        for path, key in _keyed(paths)
    ]
    assert grouped == one_by_one


def _waiting(holder: Holder, pattern: str, minute: int) -> Claim:
    return path_claim(holder, pattern, state=ClaimState.WAITING, at=START + dt.timedelta(minutes=minute))


def _views(world: World) -> ClaimViews:
    return ClaimViews(FakeReferences(), world.store, MemoryItems(), world.clock, projects=world.store)


async def test_a_view_tests_identical_waiters_once(overlap_tests: list[int]) -> None:
    world = World()
    held = path_claim(BEN, "chapters/01-intro.md")
    waiters = [_waiting(session(f"writer-{index}"), "**", index) for index in range(200)]
    for claim in (held, *waiters):
        world.store.rows[claim.id] = claim
    view = await _views(world).view(ANA, world.store.rows[held.id], now=START)
    assert view.queue_length == 200
    assert overlap_tests[0] == 1, "200 identical root-like waiters cost one overlap test"


def test_a_queue_groups_waiters_by_what_an_overlap_test_reads_and_keeps_queue_order() -> None:
    first = _waiting(session("first"), "**", 1)
    second = _waiting(session("second"), "chapters/**", 2)
    third = _waiting(session("third"), "**", 3)
    queue = WaitingQueue([first, second, third])
    held = path_claim(BEN, "chapters/01.md")
    assert queue.overlapping(held) == [first, second, third]
    assert queue.overlapping(path_claim(BEN, "data/x.csv")) == [first, third]
    assert queue.overlapping(first) == [second, third], "a waiter is not in its own queue"
    assert queue_length(held, [first, second, third]) == 3
    assert queue_length(first, [first, second, third]) == 3, "a waiter counts itself"


def test_claims_with_one_resource_share_their_overlap_key_and_other_resources_do_not() -> None:
    one = path_claim(BEN, "chapters/**", mode=Mode.SHARED)
    same = _waiting(CAI, "chapters/**", 5)
    other_branch = path_claim(BEN, "chapters/**", branch="main")
    other_pattern = path_claim(BEN, "chapters/*.md")
    assert one.overlap_key() == same.overlap_key()
    assert one.overlap_key() != other_branch.overlap_key()
    assert one.overlap_key() != other_pattern.overlap_key()
    other_source = path_claim(BEN, "chapters/**")
    other_source.source_id = uuid.UUID(int=99)
    assert one.overlap_key() != other_source.overlap_key()


async def test_a_check_of_many_paths_behind_one_claim_builds_its_view_once(overlap_tests: list[int]) -> None:
    world = World()
    holder = await world.claim(BEN_P, "chapters/**")
    waiting = _waiting(CAI, "**", 1)
    world.store.rows[waiting.id] = waiting
    result = await world.service.check(
        ANA, source_id=holder.claim.source_id, branch=None, paths=[f"chapters/{n:03}.md" for n in range(300)]
    )
    overlap_tests[0] = 0
    view = await _views(world).check(ANA, result)
    assert {result.status for result in view.results} == {PathAnswer.CONFLICT.value}
    assert all(result.conflicts[0].view.queue_length == 1 for result in view.results)
    assert overlap_tests[0] == 1, "one claim in the way of 300 paths, one waiter: one overlap test"
