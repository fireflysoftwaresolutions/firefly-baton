"""Pattern validation and the normal form of docs/architecture/claims.md."""

import unicodedata

import pytest

from baton_protocol.paths import InvalidPatternError, parse_pattern, path_key


def test_the_normal_form_table_of_the_claims_document() -> None:
    pattern = parse_pattern("Src/API/*.py")
    assert pattern.pattern == "Src/API/*.py"
    assert pattern.pattern_key == "src/api/*.py/**"
    assert pattern.prefix_key == "src/api"
    assert pattern.is_literal is False
    assert pattern.root_like is False


def test_a_literal_file_pattern_is_its_own_prefix() -> None:
    pattern = parse_pattern("src/api/users.py")
    assert pattern.prefix_key == "src/api/users.py"
    assert pattern.is_literal is True
    assert pattern.pattern_key == "src/api/users.py/**"


def test_a_leading_wildcard_is_root_like() -> None:
    pattern = parse_pattern("**/*.md")
    assert pattern.prefix_key == ""
    assert pattern.root_like is True


@pytest.mark.parametrize("written", ["src/api", "src/api/", "src/api/**", "src/api/**/**", "./src//api/."])
def test_directory_spellings_share_one_key(written: str) -> None:
    assert parse_pattern(written).pattern_key == "src/api/**"


def test_consecutive_segment_wildcards_collapse_in_the_stored_pattern() -> None:
    assert parse_pattern("src/**/**/x.py").pattern == "src/**/x.py"


def test_casefold_can_change_the_length_of_a_key() -> None:
    assert parse_pattern("Straße/x").pattern_key == "strasse/x/**"


def test_case_sensitive_keys_keep_the_case() -> None:
    assert parse_pattern("Src/A.py", case_sensitive=True).pattern_key == "Src/A.py/**"


def test_nfd_input_is_stored_in_nfc() -> None:
    nfd = unicodedata.normalize("NFD", "café/menu.md")
    pattern = parse_pattern(nfd)
    assert pattern.pattern == unicodedata.normalize("NFC", "café/menu.md")


@pytest.mark.parametrize(
    ("written", "reason"),
    [
        ("", "empty"),
        ("/etc/passwd", "absolute"),
        ("src/../x", "dot-dot"),
        ("src\\api", "character"),
        ("src/a?.py", "character"),
        ("src/[ab].py", "character"),
        ("src/{a,b}.py", "character"),
        ("src/a\x00b", "character"),
        ("src/a\x7fb", "character"),
        ("src/a\u0085b", "character"),
        ("C:/repo/x", "drive"),
        ("c:x", "drive"),
        ("a" * 256, "segment-length"),
        ("/".join(["a"] * 129), "segments"),
        ("/".join(["abcdefgh"] * 456), "length"),
    ],
)
def test_invalid_patterns_are_refused_with_the_reason(written: str, reason: str) -> None:
    """AC-21 (in part: no 422 over HTTP): The pattern language and the root are guarded."""
    with pytest.raises(InvalidPatternError) as raised:
        parse_pattern(written)
    assert raised.value.reason == reason


def test_a_leading_exclamation_mark_is_a_literal_character() -> None:
    pattern = parse_pattern("!important.md")
    assert pattern.is_literal
    assert pattern.prefix_key == "!important.md"


def test_branch_patterns_get_no_coverage_closure() -> None:
    branch = parse_pattern("feat/x", branch=True)
    assert branch.pattern_key == "feat/x"
    assert branch.key == ("feat", "x")


def test_the_every_branch_scope_is_one_segment_wildcard() -> None:
    assert parse_pattern("**", branch=True).key == ("**",)


def test_a_pattern_tells_whether_it_covers_a_path() -> None:
    exempt = parse_pattern("**/*.lock")
    assert exempt.covers_path(path_key("web/Package.LOCK"))
    assert not exempt.covers_path(path_key("web/package.json"))
