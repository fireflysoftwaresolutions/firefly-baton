from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools import docs_mcp_tools
from tools.docs_mcp_tools import clean, main, render

CATALOG: dict[str, object] = {
    "tools": [
        {
            "name": "baton_claim",
            "title": "Claim a resource",
            "description": "Claims a part of the work (R43.1, D90).",
            "annotations": {"readOnlyHint": False, "destructiveHint": False},
            "inputSchema": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["exclusive", "shared"]},
                    "reason": {"type": "string", "description": "Why, shown to <whoever> asks"},
                },
                "required": ["mode"],
            },
            "outputSchema": {"$ref": "#/$defs/ClaimOutcome"},
            "x-baton": {"rest_operations": ["createClaim"], "scopes": ["claims"]},
        },
        {
            "name": "baton_session_end",
            "title": "End the session",
            "description": "Ends the session and releases its claims.",
            "annotations": {"readOnlyHint": False, "destructiveHint": True},
            "inputSchema": {"type": "object", "properties": {}},
            "x-baton": {"rest_operations": ["endSession"], "scopes": ["claims"]},
        },
    ],
    "$defs": {"ClaimOutcome": {"type": "object"}},
}


def test_the_committed_page_matches_the_contract() -> None:
    catalog = json.loads(docs_mcp_tools.CATALOG.read_text(encoding="utf-8"))

    assert render(catalog, docs_mcp_tools._chat_core()) == docs_mcp_tools.REFERENCE.read_text(  # pyright: ignore[reportPrivateUsage]
        encoding="utf-8"
    ), "docs/reference/mcp-tools.md is stale: run uv run python tools/docs_mcp_tools.py"


def test_clean_drops_a_parenthesis_that_names_a_plan_label_and_keeps_the_others() -> None:
    assert clean("Opens the session (R38.5, UC-2) for this chat (ADR 0040).") == (
        "Opens the session for this chat (ADR 0040)."
    )


def test_clean_refuses_a_label_left_in_the_prose() -> None:
    with pytest.raises(ValueError, match="REWORDED"):
        clean("Applies the rule of R54.4 to every path.")


def test_render_marks_chat_and_confirmed_tools_and_says_which_arguments_are_required() -> None:
    page = render(CATALOG, ["baton_claim"])

    claim = page.split("## baton_claim\n", 1)[1].split("## ", 1)[0]
    end = page.split("## baton_session_end\n", 1)[1].split("## ", 1)[0]
    assert "**Claim a resource** · chat\n" in claim
    assert "Claims a part of the work.\n" in claim
    assert "| `mode` | one of `exclusive`, `shared` | yes | — |" in claim
    assert "| `reason` | string | no | Why, shown to &lt;whoever&gt; asks |" in claim
    assert "Returns `ClaimOutcome`. REST: `createClaim`. Scopes: `claims`." in claim
    assert "**End the session** · every tool · confirmed\n" in end
    assert "It takes no arguments." in end


def test_render_refuses_a_chat_tool_the_contract_does_not_have() -> None:
    with pytest.raises(ValueError, match="baton_gone"):
        render(CATALOG, ["baton_claim", "baton_gone"])


def test_check_fails_on_a_stale_page_and_passes_once_it_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = tmp_path / "docs" / "reference" / "mcp-tools.md"
    page.parent.mkdir(parents=True)
    page.write_text("# MCP tools reference\n\nan older page\n", encoding="utf-8")
    monkeypatch.setattr(docs_mcp_tools, "REFERENCE", page)
    monkeypatch.setattr(docs_mcp_tools, "ROOT", tmp_path)

    assert main(["--check"]) == 1
    assert main([]) == 0
    assert main(["--check"]) == 0
    assert "## baton_session\n" in page.read_text(encoding="utf-8")
