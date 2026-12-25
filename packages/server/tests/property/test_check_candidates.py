"""A check answers the same whichever root-level claims its candidate read leaves out, as long as each one it leaves
out has no pattern whose first glob matches the first segment of a checked path (claims.md P2, "Properties to
test").

``ClaimRepository.check_candidates`` reads a claim when one of its patterns has a prefix key among the checked paths'
ancestors, and a root-level pattern (prefix key ``''``) only when its first glob matches a checked path's first
segment: the integration suite holds that read to ``glob_matches`` over every short glob and segment. Here the two
candidate sets, with and without that condition, are built the same way from random claims and paths, and every
path's status, its claims and their order must be equal."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from baton_protocol.paths import ancestor_keys, glob_matches, path_key
from baton_server.coordination.domain.claims import Claim, Holder, Mode
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.coordination.domain.scope import check_paths
from packages.server.tests.unit.coordination.builders import START, path_claim, session

CALLER = Holder(session("ana").session_id, session("ana").member_id)
SEGMENTS = ("a", "b", "ab", "a.md", "b.md")
GLOBS = ("*", "a*", "*b", "*.md", "a*.md", "**")

segment = st.sampled_from(SEGMENTS)
glob = st.sampled_from(GLOBS)
pattern = st.one_of(
    st.tuples(glob, st.lists(st.one_of(segment, glob), max_size=2)).map(lambda parts: "/".join([parts[0], *parts[1]])),
    st.lists(segment, min_size=1, max_size=3).map("/".join),
    st.tuples(st.lists(segment, min_size=1, max_size=2), glob).map(lambda parts: "/".join([*parts[0], parts[1]])),
)
"""Root-level patterns (a first glob), literal files and folders, and folders with a glob under them."""
claims = st.lists(
    st.tuples(st.sampled_from(("ben", "cai", "ana")), st.lists(pattern, min_size=1, max_size=2), st.booleans()),
    max_size=12,
)
paths = st.lists(st.lists(segment, min_size=1, max_size=3).map("/".join), min_size=1, max_size=6, unique=True)


def candidates(all_claims: list[Claim], keyed: list[tuple[str, tuple[str, ...]]], *, narrowed: bool) -> list[Claim]:
    """The claims the candidate read returns, in their order: one of their patterns has a prefix key among the
    paths' ancestors and, ``narrowed``, a root-level one also a first glob that matches a path's first segment."""
    ancestors = {ancestor for _, key in keyed for ancestor in ancestor_keys(key)}
    firsts = {key[0] for _, key in keyed}

    def read(claim: Claim) -> bool:
        return any(
            p.pattern.prefix_key in ancestors
            and (not narrowed or p.pattern.prefix_key != "" or any(glob_matches(p.pattern.key[0], f) for f in firsts))
            for p in claim.patterns
        )

    return [claim for claim in all_claims if read(claim)]


@settings(max_examples=500, deadline=None)
@given(claims, paths)
def test_a_check_answers_the_same_without_the_root_level_claims_whose_first_glob_matches_no_path(
    drawn: list[tuple[str, list[str], bool]], written: list[str]
) -> None:
    all_claims = [
        path_claim(session(holder), *patterns, mode=Mode.SHARED if shared else Mode.EXCLUSIVE)
        for holder, patterns, shared in drawn
    ]
    keyed = [(path, path_key(path)) for path in written]
    exempt = CoordinationPolicy().exempt()

    def answers(narrowed: bool) -> list[tuple[str, str, tuple[object, ...]]]:
        found = check_paths(
            keyed,
            None,
            candidates(all_claims, keyed, narrowed=narrowed),
            caller=CALLER,
            mode=Mode.EXCLUSIVE,
            exempt=exempt,
            now=START,
        )
        return [(answer.path, answer.answer.value, tuple(claim.id for claim in answer.claims)) for answer in found]

    assert answers(narrowed=True) == answers(narrowed=False)
