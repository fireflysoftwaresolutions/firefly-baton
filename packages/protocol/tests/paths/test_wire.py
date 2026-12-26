"""Wire paths: what the server accepts, and how a client turns a host path into one (claims.md, ADR 0022)."""

import sys
import unicodedata

import pytest
from hypothesis import given
from hypothesis import strategies as st

from baton_protocol.paths import (
    InvalidPathError,
    ancestor_keys,
    path_key,
    to_wire_path,
    validate_wire_path,
)


def test_a_repository_relative_nfc_path_is_accepted_unchanged() -> None:
    assert validate_wire_path("src/api/users.py") == "src/api/users.py"


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("", "empty"),
        ("/src/a.py", "absolute"),
        ("src\\a.py", "character"),
        ("src/a\x00.py", "character"),
        ("src/a\x1b.py", "character"),
        ("src//a.py", "empty-segment"),
        ("src/./a.py", "dot-segment"),
        ("src/../a.py", "dot-dot"),
        ("src/", "empty-segment"),
        ("C:/src/a.py", "drive"),
        ("d:", "drive"),
        (unicodedata.normalize("NFD", "café.md"), "not-nfc"),
        ("a" * 4097, "length"),
        ("/".join(["a"] * 129), "segments"),
        ("b" * 256, "segment-length"),
    ],
)
def test_the_server_refuses_paths_it_would_have_to_repair(path: str, reason: str) -> None:
    with pytest.raises(InvalidPathError) as raised:
        validate_wire_path(path)
    assert raised.value.reason == reason


def test_windows_impossible_names_are_accepted() -> None:
    assert validate_wire_path("src/aux.c") == "src/aux.c"
    assert validate_wire_path("docs/name ending in a period.") == "docs/name ending in a period."
    assert validate_wire_path('odd/a<b>:"|.txt') == 'odd/a<b>:"|.txt'


def test_a_posix_path_inside_the_root_becomes_relative() -> None:
    assert to_wire_path("/home/ana/repo", "/home/ana/repo/src/api/users.py") == "src/api/users.py"


def test_dot_segments_and_repeated_separators_are_removed() -> None:
    assert to_wire_path("/home/ana/repo", "/home/ana/repo/./src//api/./users.py") == "src/api/users.py"


def test_dot_dot_segments_are_resolved_inside_the_root() -> None:
    assert to_wire_path("/home/ana/repo", "/home/ana/repo/src/api/../db/x.sql") == "src/db/x.sql"


def test_a_path_that_climbs_out_of_the_root_is_not_sent() -> None:
    assert to_wire_path("/home/ana/repo", "/home/ana/repo/src/../../other/x") is None
    assert to_wire_path("/home/ana/repo", "/home/ana/other/x") is None
    assert to_wire_path("/home/ana/repo", "/home/ana/repository/x") is None


def test_the_root_itself_is_not_a_path() -> None:
    assert to_wire_path("/home/ana/repo", "/home/ana/repo") is None


def test_windows_separators_and_drive_letter_case_are_normalized() -> None:
    assert (
        to_wire_path("C:/Users/Ana María/repo", "c:\\Users\\Ana María\\repo\\src\\Api.py", case_insensitive=True)
        == "src/Api.py"
    )


def test_the_long_path_prefix_is_dropped() -> None:
    assert to_wire_path("C:\\src\\repo", "\\\\?\\C:\\src\\repo\\a\\b.txt", case_insensitive=True) == "a/b.txt"


def test_the_root_prefix_is_compared_case_insensitively_only_when_asked() -> None:
    assert to_wire_path("/Users/ana/Repo", "/users/ana/repo/x.py", case_insensitive=True) == "x.py"
    assert to_wire_path("/Users/ana/Repo", "/users/ana/repo/x.py") is None


def test_another_drive_is_outside_the_repository() -> None:
    assert to_wire_path("C:\\src\\repo", "D:\\src\\repo\\x.py", case_insensitive=True) is None


def test_a_unc_root_is_compared_without_its_prefix() -> None:
    assert (
        to_wire_path("\\\\wsl.localhost\\Ubuntu\\home\\u\\repo", "\\\\wsl.localhost\\Ubuntu\\home\\u\\repo\\a.py")
        == "a.py"
    )


def test_relative_paths_are_taken_from_the_root() -> None:
    assert to_wire_path("/home/ana/repo", "./src/x.py") == "src/x.py"
    assert to_wire_path("C:\\repo", "src\\x.py", case_insensitive=True) == "src/x.py"


def test_the_client_hands_out_nfc() -> None:
    nfd_path = "/repo/" + unicodedata.normalize("NFD", "café.md")
    wire = to_wire_path("/repo", nfd_path)
    assert wire == unicodedata.normalize("NFC", "café.md")
    assert wire is not None
    assert validate_wire_path(wire) == wire


def test_a_path_key_is_casefolded_unless_the_project_is_case_sensitive() -> None:
    assert path_key("Src/Straße.py") == ("src", "strasse.py")
    assert path_key("Src/Straße.py", case_sensitive=True) == ("Src", "Straße.py")


def test_ancestor_keys_include_the_root_and_the_path_itself() -> None:
    assert ancestor_keys(path_key("src/API/x.py")) == ("", "src", "src/api", "src/api/x.py")


def test_exactly_the_control_and_surrogate_code_points_are_refused_wherever_they_stand() -> None:
    refused = {
        code
        for code in range(sys.maxunicode + 1)
        for text in (f"docs/{chr(code)}.md", f"{chr(code)}docs/a.md", f"docs/a.md{chr(code)}")
        if _refusal(text) == "character"
    }
    controls = {code for code in range(sys.maxunicode + 1) if unicodedata.category(chr(code)) in ("Cc", "Cs")}
    assert refused == controls | {ord("\\")}


def _refusal(path: str) -> str | None:
    try:
        validate_wire_path(path)
    except InvalidPathError as error:
        return error.reason
    return None


@given(st.text(alphabet=st.characters(max_codepoint=0x7F, exclude_characters="/"), min_size=1, max_size=12))
def test_an_ascii_segment_folds_to_its_canonical_caseless_form(segment: str) -> None:
    caseless = unicodedata.normalize("NFC", unicodedata.normalize("NFD", segment).casefold())
    assert path_key(f"docs/{segment}") == ("docs", caseless)
