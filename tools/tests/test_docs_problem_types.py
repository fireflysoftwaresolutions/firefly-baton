"""docs/reference/problem-types.md describes every problem type the API answers, and only those."""

from __future__ import annotations

import re
from pathlib import Path

from baton_protocol.problems import ProblemType

PAGE = Path(__file__).resolve().parents[2] / "docs" / "reference" / "problem-types.md"
ROW = re.compile(r"^\| `([a-z-]+)` \| (.+?) \| (.+?) \|$", re.MULTILINE)


def _described() -> dict[str, tuple[str, str]]:
    return {slug: (meaning, action) for slug, meaning, action in ROW.findall(PAGE.read_text(encoding="utf-8"))}


def test_every_problem_type_has_a_row_and_no_row_names_an_unknown_one() -> None:
    described = _described()
    slugs = {problem.value for problem in ProblemType}

    assert sorted(slugs - described.keys()) == [], "problem types without a row in docs/reference/problem-types.md"
    assert sorted(described.keys() - slugs) == [], "rows for problem types baton does not answer"


def test_every_row_says_what_it_means_and_what_to_do() -> None:
    empty = [slug for slug, (meaning, action) in _described().items() if not meaning.strip() or not action.strip()]

    assert empty == []
