"""baton coordinates any shared work, code is one kind of it: the demo worlds must say so.

The console's fixture world (the end-to-end flows and the visual captures) and the MCP tool examples are what people
and models see first. These tests fail when they lose their research, document and dataset work, or when code
comes first again.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "console" / "e2e" / "fixtures"
CODE_TYPES = frozenset({"software"})


def _board_card_types(source: str) -> list[str]:
    seeds = source.split("const SEEDS: Seed[] = [", 1)[1].split("\n];", 1)[0]
    return re.findall(r"^\s*\{id: '[^']+', title: '[^']*', type: '([a-z_]+)'", seeds, flags=re.MULTILINE)


def _project_calls(source: str) -> list[str]:
    body = source.split("export function projects(", 1)[1].split("\n}\n", 1)[0]
    return [call for call in re.split(r"\n\s*(?=project\(')", body) if call.lstrip().startswith("project('")]


def _session_place_kinds(source: str) -> list[str]:
    seeds = source.split("const seeds: SessionSeed[] = [", 1)[1]
    return re.findall(r"place: place\('[^']+', '([a-z]+)'", seeds)


def _examples(node: object) -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        for key, value in cast(dict[str, object], node).items():
            if key == "examples" and isinstance(value, list):
                found.extend(str(one) for one in cast(list[object], value))
            else:
                found.extend(_examples(value))
    elif isinstance(node, list):
        for value in cast(list[object], node):
            found.extend(_examples(value))
    return found


def board_problems(source: str) -> list[str]:
    types = _board_card_types(source)
    found = [f"the board has no {kind} card" for kind in ("research", "writing", "analysis") if kind not in types]
    if not types:
        found.append("the board has no cards")
    elif types[0] in CODE_TYPES:
        found.append(f"the board's first card is {types[0]} work")
    return found


def project_problems(source: str) -> list[str]:
    calls = _project_calls(source)
    if not calls:
        return ["the fixture world has no projects"]
    return ["the first project is a repository"] if "remote_url:" in calls[0] else []


def place_problems(source: str) -> list[str]:
    kinds = _session_place_kinds(source)
    found = [f"no session works in a {kind} place" for kind in ("documents", "dataset", "corpus") if kind not in kinds]
    if kinds and kinds[0] == "git":
        found.append("the first session works in a repository")
    return found


def mcp_example_problems(document: dict[str, Any]) -> list[str]:
    examples = _examples(document)
    wanted: dict[str, Callable[[str], bool]] = {
        "research item": lambda one: one.startswith(("RS-", "item:RS-")) or one == "research",
        "document item": lambda one: one.startswith(("DOC-", "item:DOC-")),
        "dataset": lambda one: one.startswith(("postgres://", "s3://")) or "orders" in one,
    }
    return [f"no MCP example names a {name}" for name, test in wanted.items() if not any(map(test, examples))]


def test_the_console_board_leads_with_research_writing_and_analysis() -> None:
    assert board_problems((FIXTURES / "worlds" / "work.ts").read_text(encoding="utf-8")) == []


def test_the_console_world_starts_with_a_project_that_is_not_a_repository() -> None:
    assert project_problems((FIXTURES / "world.ts").read_text(encoding="utf-8")) == []


def test_the_console_sessions_work_in_documents_datasets_and_corpora_first() -> None:
    assert place_problems((FIXTURES / "world.ts").read_text(encoding="utf-8")) == []


def test_the_mcp_examples_name_research_documents_and_datasets() -> None:
    document = json.loads((ROOT / "contracts" / "mcp-tools.json").read_text(encoding="utf-8"))

    assert mcp_example_problems(document) == []


def test_a_board_that_leads_with_code_is_refused() -> None:
    source = (
        "const SEEDS: Seed[] = [\n"
        "  {id: 'F-1', title: 'Engine', type: 'software', state: 'ready'},\n"
        "  {id: 'RS-1', title: 'Desk research', type: 'research', state: 'ready'},\n"
        "];\n"
    )

    assert board_problems(source) == [
        "the board has no writing card",
        "the board has no analysis card",
        "the board's first card is software work",
    ]


def test_a_world_whose_first_project_is_a_repository_is_refused() -> None:
    source = (
        "export function projects(reader: Person): Project[] {\n  return [\n"
        "    project('prj_payments', 'acme/payments', 'Payments', teams[0], {\n"
        "      remote_url: 'https://github.com/acme/payments',\n    }),\n"
        "    project('prj_fee_study', 'acme/fee-pricing', 'Fee pricing study', teams[0], {tags: ['research']}),\n"
        "  ];\n}\n"
    )

    assert project_problems(source) == ["the first project is a repository"]


def test_sessions_only_in_repositories_are_refused() -> None:
    source = "const seeds: SessionSeed[] = [\n  {place: place('src_payments', 'git', 'acme/payments')},\n];"

    assert place_problems(source) == [
        "no session works in a documents place",
        "no session works in a dataset place",
        "no session works in a corpus place",
        "the first session works in a repository",
    ]


def test_mcp_examples_with_only_code_items_are_refused() -> None:
    document = {"tools": [{"inputSchema": {"properties": {"item": {"examples": ["T-ihu5cyodam75"]}}}}]}

    assert mcp_example_problems(document) == [
        "no MCP example names a research item",
        "no MCP example names a document item",
        "no MCP example names a dataset",
    ]
