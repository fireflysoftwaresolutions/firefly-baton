"""devkit's record reader where a body quotes what a record's own parts look like."""

from __future__ import annotations

from baton_import import markdown

EXAMPLE = "# Release notes\n\nHow a changelog looks:\n\n```markdown\n## Changelog\n- v2 · added refunds\n```\n"


def test_a_changelog_heading_in_a_fenced_example_is_body_text_when_the_record_has_no_changelog() -> None:
    record = markdown.read_record(EXAMPLE)
    assert record.changelog == ()
    assert record.body == EXAMPLE.strip("\n")


def test_a_changelog_followed_by_text_that_is_not_an_entry_is_body_text() -> None:
    text = "# Notes\n\n## Changelog\n\nWe keep one in the wiki.\n"
    record = markdown.read_record(text)
    assert (record.changelog, record.body) == ((), text.strip("\n"))
