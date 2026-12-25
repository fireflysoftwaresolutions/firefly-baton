"""AC-256 (in part: the published budgets; CI has no query plan check a reviewer accepts yet): the budget table of
docs/architecture/overview.md publishes a budget for every path R53.1 names, each with its target. These read files
only, so they run in every suite."""

from __future__ import annotations

import re

import pytest

from e2e.harness.paths import REPO_ROOT

OVERVIEW = REPO_ROOT / "docs" / "architecture" / "overview.md"
HEADING = "## Performance budgets"

# Each budget R53.1 names, and the Path cell of the row that publishes it.
R53_1 = {
    "the claim check (NFR-1)": "Claim check, one path (NFR-1)",
    "the hook round trip (NFR-3)": "Hook round trip (NFR-3)",
    "the briefing": "Briefing",
    "the live stream (NFR-2)": "Live stream (NFR-2)",
    "`as_of` reads": "`as_of` point read",
    "the console (NFR-13)": "Console (NFR-13)",
    "each MCP tool's answer": "MCP tool answer",
}


def published() -> dict[str, tuple[str, str]]:
    """The budget table's rows: the Path cell to its Target and Payload ceiling cells."""
    section = OVERVIEW.read_text(encoding="utf-8").split(HEADING, 1)[1].split("\n## ", 1)[0]
    rows: dict[str, tuple[str, str]] = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) == 4 and cells[0] not in {"Path", ""} and not set(cells[0]) <= {"-"}:
            rows[cells[0]] = (cells[1], cells[2])
    return rows


@pytest.mark.criteria("AC-256")
def test_every_budget_r53_1_names_is_published_with_a_target() -> None:
    rows = published()
    missing = [budget for budget, path in R53_1.items() if not re.search(r"\d", rows.get(path, ("", ""))[0])]
    assert missing == []


@pytest.mark.criteria("AC-256")
def test_each_mcp_tools_answer_is_published_in_characters_and_estimated_tokens() -> None:
    target = published()["MCP tool answer"][0]
    assert re.search(r"\d[\d,]* characters", target), target
    assert re.search(r"\d[\d,]* tokens", target), target
