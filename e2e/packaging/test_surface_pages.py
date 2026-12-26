"""AC-269 (in part: a surface page names its release check's plan and date only once a release has run that check;
until then each page says it has not run, and the release step's run with BATON_SURFACE_CHECK=1 refuses that): every
surface the release check covers has a page with a Release check table, the SDK and API surfaces' page among them,
the release runbook has the step that fills it, and the deployment guide says how the vendors reach a self-hosted
baton over HTTPS on port 443 and which allowlist entry each cloud platform needs."""

from __future__ import annotations

import datetime
import os
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "docs" / "operations" / "deploy.md"
RELEASE = ROOT / "docs" / "operations" / "release.md"

# The SDK and API surfaces need a vendor API account, not a chat plan: each is checked on the maintainer's own
# pay-as-you-go account of its vendor, which its row names as that vendor's API.
API_ACCOUNTS = {
    "The Claude Agent SDK": "Claude API",
    "The Claude API's MCP connector": "Claude API",
    "Claude Managed Agents": "Claude API",
    "The OpenAI Agents SDK": "OpenAI API",
    "The Responses API with remote MCP": "OpenAI API",
}
# The surfaces the release check uses with a real account, each on the page that connects it, and the vendor whose
# individual plans the check runs on, or "API" for the SDK and API surfaces.
SURFACES: dict[str, tuple[str, tuple[str, ...]]] = {
    "docs/connect-claude.md": ("Claude", ("claude.ai on the web", "Claude Desktop chat", "Cowork")),
    "docs/connect-chatgpt.md": ("ChatGPT", ("ChatGPT on the web", "ChatGPT desktop app")),
    "integrations/claude-code-plugin/README.md": (
        "Claude",
        ("Claude Code in the terminal", "Claude Code in the Code tab of Claude Desktop"),
    ),
    "integrations/claude-code-cloud/README.md": ("Claude", ("Claude Code on the web",)),
    "integrations/codex-plugin/README.md": ("ChatGPT", ("The Codex CLI", "The Codex app")),
    "integrations/codex-cloud/README.md": ("ChatGPT", ("Codex cloud",)),
    "docs/connect-sdk-and-api.md": ("API", tuple(API_ACCOUNTS)),
}
# ChatGPT chat is best effort: its check is recorded with what the account allowed and does not stop the release.
BEST_EFFORT = frozenset({"docs/connect-chatgpt.md"})
PLANS = {"Claude": ("Free", "Pro", "Max", "Ultra"), "ChatGPT": ("Plus", "Pro")}
COLUMNS = ("Surface", "Release", "Plan", "Date", "Result")
RELEASE_STEP = "## 2. Check each surface on a real account"
SURFACE_CHECK = os.environ.get("BATON_SURFACE_CHECK") == "1"


def cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def section(text: str, heading: str) -> str:
    """The lines after ``heading`` up to the next second-level heading or the closing "See also"."""
    found = re.search(rf"^{re.escape(heading)}\n(.*?)(?=^## |^See also|\Z)", text, re.MULTILINE | re.DOTALL)
    assert found, f"no section {heading!r}"
    return found.group(1)


def tables(text: str) -> list[list[list[str]]]:
    """Each Markdown table of ``text`` as its rows of cells, the header first and the separator left out."""
    found: list[list[list[str]]] = []
    rows: list[list[str]] = []
    for line in [*text.splitlines(), ""]:
        if line.startswith("|"):
            if not re.fullmatch(r"\|( *:?-+:? *\|)+", line.strip()):
                rows.append(cells(line))
        elif rows:
            found.append(rows)
            rows = []
    return found


def release_check(page: str) -> tuple[str, dict[str, dict[str, str]]]:
    """A surface page's Release check section and its table's rows by surface."""
    assert (ROOT / page).is_file(), f"no page {page}"
    text = section((ROOT / page).read_text(encoding="utf-8"), "## Release check")
    [table] = tables(text)
    assert tuple(table[0]) == COLUMNS, f"{page}: columns {table[0]}"
    return text, {row[0]: dict(zip(COLUMNS, row, strict=True)) for row in table[1:]}


@pytest.mark.criteria("AC-269")
@pytest.mark.parametrize("page", sorted(SURFACES))
def test_each_surface_page_has_a_release_check_row_for_each_of_its_surfaces_and_names_the_release_step(
    page: str,
) -> None:
    text, rows = release_check(page)
    assert tuple(rows) == SURFACES[page][1]
    assert "operations/release.md#2-check-each-surface-on-a-real-account" in text


@pytest.mark.criteria("AC-269")
def test_the_release_runbook_has_the_step_that_fills_every_surface_pages_release_check() -> None:
    step = section(RELEASE.read_text(encoding="utf-8"), RELEASE_STEP)
    linked = {
        (RELEASE.parent / link).resolve().relative_to(ROOT).as_posix()
        for link in re.findall(r"\]\(([^)#]+)#release-check\)", step)
    }
    assert linked == set(SURFACES)
    assert "BATON_SURFACE_CHECK=1 uv run pytest e2e/packaging/test_surface_pages.py" in step


@pytest.mark.criteria("AC-269")
def test_the_deployment_guide_says_how_the_vendors_reach_baton_on_443_and_each_clouds_allowlist_entry() -> None:
    text = DEPLOY.read_text(encoding="utf-8")
    entries = {
        row[0]: row[header.index("Allowlist entry")]
        for header, *rows in tables(text)
        if "Allowlist entry" in header
        for row in rows
    }
    assert "over HTTPS on port 443" in text
    assert "https://platform.claude.com/docs/en/api/ip-addresses" in entries["Anthropic"]
    assert "https://openai.com/chatgpt-connectors.json" in entries["OpenAI"]
    for cloud in ("Claude Code on the web", "Codex cloud"):
        [entry] = [entry for surface, entry in entries.items() if surface.startswith(cloud)]
        assert "baton's host" in entry, cloud


@pytest.mark.criteria("AC-269")
@pytest.mark.skipif(not SURFACE_CHECK, reason="a release check: set BATON_SURFACE_CHECK=1 after filling the pages")
def test_every_surface_page_names_this_release_with_the_plan_and_date_of_its_check() -> None:
    project = tomllib.loads((ROOT / "packages" / "cli" / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    unfilled = []
    for page, (vendor, _surfaces) in SURFACES.items():
        for surface, row in release_check(page)[1].items():
            filled = (
                row["Release"] == f"v{project['version']}"
                and row["Plan"] in plans_of(vendor, surface)
                and is_date(row["Date"])
            )
            if not filled or (page not in BEST_EFFORT and not row["Result"].startswith("Passed")):
                unfilled.append(f"{page}: {surface}: {' · '.join(row[column] for column in COLUMNS[1:])}")
    assert unfilled == []


def plans_of(vendor: str, surface: str) -> set[str]:
    """What a filled row's Plan may say: an individual plan with its vendor's name, or the API account of an SDK or
    API surface's vendor."""
    if vendor == "API":
        return {API_ACCOUNTS[surface]}
    return {f"{vendor} {plan}" for plan in PLANS[vendor]}


def is_date(text: str) -> bool:
    try:
        return datetime.date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False
