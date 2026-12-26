"""Paths from Codex apply_patch headers (contracts/hooks.md, Codex host mapping)."""

from __future__ import annotations

from baton_protocol.hooks.patch import patch_paths


def test_add_update_and_delete_headers_give_their_paths_in_order() -> None:
    patch = (
        "*** Begin Patch\n"
        "*** Add File: /repo/new.txt\n"
        "+new\n"
        "*** Update File: notes.txt\n"
        "@@\n"
        "-hello\n"
        "+hello world\n"
        "*** Delete File: old/gone.py\n"
        "*** End Patch"
    )

    assert patch_paths(patch) == [
        ("/repo/new.txt", "create"),
        ("notes.txt", "modify"),
        ("old/gone.py", "delete"),
    ]


def test_a_move_reports_both_sides() -> None:
    patch = "*** Begin Patch\n*** Update File: src/a.py\n*** Move to: lib/a.py\n@@\n-x\n+y\n*** End Patch\n"

    assert patch_paths(patch) == [("src/a.py", "move_from"), ("lib/a.py", "move_to")]


def test_header_text_inside_content_lines_is_not_a_header() -> None:
    patch = (
        "*** Begin Patch\n"
        "*** Update File: doc.md\n"
        "@@\n"
        "+*** Add File: not-a-file.txt\n"
        " *** Delete File: also-not.txt\n"
        "*** End Patch"
    )

    assert patch_paths(patch) == [("doc.md", "modify")]


def test_windows_line_endings_and_spaces_in_paths_are_kept_apart() -> None:
    patch = (
        "*** Begin Patch\r\n*** Update File: C:\\Users\\Ana María\\repo\\a b.txt\r\n@@\r\n-x\r\n+y\r\n*** End Patch\r\n"
    )

    assert patch_paths(patch) == [("C:\\Users\\Ana María\\repo\\a b.txt", "modify")]


def test_a_patch_without_headers_names_no_path() -> None:
    assert patch_paths("echo hello") == []
    assert patch_paths("") == []


def test_an_empty_header_path_is_ignored() -> None:
    assert patch_paths("*** Begin Patch\n*** Add File:   \n*** End Patch") == []
