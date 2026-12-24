"""The overlap decision procedure on the worked examples of docs/architecture/claims.md."""

import pytest

from baton_protocol.paths import covers, globs_overlap, keys_overlap, parse_pattern, path_key


def key(pattern: str, *, case_sensitive: bool = False) -> tuple[str, ...]:
    return parse_pattern(pattern, case_sensitive=case_sensitive).key


@pytest.mark.parametrize(
    ("claim_a", "claim_b", "expected"),
    [
        ("src/api/**", "src/api/users.py", True),
        ("src/api/*.py", "src/api/v2/x.py", False),
        ("src/api", "src/api/v2/x.py", True),
        ("Src/API/Users.py", "src/api/users.py", True),
        ("**/*.sql", "db/migrations/0001.sql", True),
        ("**/*.sql", "docs/**", True),
        ("src/*/handlers/**", "src/payments/*.py", False),
        ("src/*/handlers/**", "src/payments/**", True),
        ("a*b/**", "*c*/**", True),
        ("a*b/**", "*c/**", False),
    ],
)
def test_worked_examples_of_the_claims_document(claim_a: str, claim_b: str, expected: bool) -> None:
    assert keys_overlap(key(claim_a), key(claim_b)) is expected
    assert keys_overlap(key(claim_b), key(claim_a)) is expected


def test_a_check_of_another_spelling_meets_the_claim_on_the_same_file() -> None:
    """AC-9: Ana claims src/api/Users.py; Ben's check of ./src/api//users.py is the same file once both are normalized
    (dot segments, repeated separators, case), so it meets her claim; another file does not."""
    claimed = key("src/api/Users.py")

    assert key("./src/api//users.py") == claimed
    assert keys_overlap(claimed, key("./src/api//users.py"))
    assert not keys_overlap(claimed, key("./src/api//users2.py"))


def test_case_variants_do_not_overlap_in_a_case_sensitive_project() -> None:
    assert not keys_overlap(key("Src/API/Users.py", case_sensitive=True), key("src/api/users.py", case_sensitive=True))


def test_branch_scopes_main_and_feature_pattern_do_not_overlap() -> None:
    main = parse_pattern("main", branch=True).key
    features = parse_pattern("feat/*", branch=True).key
    assert not keys_overlap(main, features)
    assert keys_overlap(parse_pattern("**", branch=True).key, parse_pattern("feat/x", branch=True).key)


def test_a_branch_pattern_does_not_cover_branches_under_it() -> None:
    assert not keys_overlap(parse_pattern("feat/x", branch=True).key, parse_pattern("feat/x/y", branch=True).key)
    assert not keys_overlap(parse_pattern("feat/x/y", branch=True).key, parse_pattern("feat/x", branch=True).key)


@pytest.mark.parametrize(
    ("s", "t", "expected"),
    [
        ("a*b", "*c*", True),
        ("a*b", "*c", False),
        ("*.py", "x.py", True),
        ("*.py", "*.sql", False),
        ("abc", "abc", True),
        ("abc", "abd", False),
        ("*", "anything", True),
        ("a**b", "ab", True),
    ],
)
def test_globs_overlap_on_one_segment(s: str, t: str, expected: bool) -> None:
    assert globs_overlap(s, t) is expected


def test_a_literal_directory_covers_every_path_under_it() -> None:
    pattern = key("src/api")
    assert covers(pattern, path_key("src/api"))
    assert covers(pattern, path_key("src/api/v2/x.py"))
    assert not covers(pattern, path_key("src/apix/x.py"))
    assert not covers(pattern, path_key("src"))


def test_a_single_star_matches_one_segment_and_what_is_under_it() -> None:
    pattern = key("src/*.py")
    assert covers(pattern, path_key("src/a.py"))
    assert not covers(pattern, path_key("src/v2/a.py"))


def test_covering_uses_the_case_rule_of_the_project() -> None:
    assert covers(key("SRC/**"), path_key("src/a.py"))
    assert not covers(key("SRC/**", case_sensitive=True), path_key("src/a.py", case_sensitive=True))


def test_overlap_at_the_segment_limits_is_decided_quickly() -> None:
    long_a = (*(["*a*b*c*" * 30] * 120), "**")
    long_b = (*(["*b*c*a*" * 30] * 120), "**")
    assert keys_overlap(long_a, long_b) is True
