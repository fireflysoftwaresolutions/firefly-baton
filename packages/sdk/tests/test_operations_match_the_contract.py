"""The SDK has one typed method per operation of contracts/openapi.yaml, generated from it (R14.3)."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from baton_sdk import BatonClient

ROOT = Path(__file__).resolve().parents[3]
GENERATOR = ROOT / "packages" / "sdk" / "tools" / "generate_models.py"
OPERATIONS = ROOT / "packages" / "sdk" / "src" / "baton_sdk" / "operations.py"
ORIGIN = "https://baton.acme.dev"


def _generator() -> Any:
    pytest.importorskip("yaml", reason="the generator reads the YAML contract; the client floor env has no PyYAML")
    spec = importlib.util.spec_from_file_location("generate_models", GENERATOR)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["generate_models"] = module
    spec.loader.exec_module(module)
    return module


def _contract() -> dict[str, Any]:
    yaml = pytest.importorskip("yaml")
    document: dict[str, Any] = yaml.safe_load((ROOT / "contracts" / "openapi.yaml").read_text(encoding="utf-8"))
    return document


def test_the_committed_operations_are_what_the_contract_generates() -> None:
    """AC-486 (in part: pyright strict reports no error): The SDK is typed and covers the contract."""
    generator = _generator()

    expected = generator.render_operations(ROOT / "contracts" / "openapi.yaml")

    assert OPERATIONS.read_text(encoding="utf-8") == expected, (
        "baton_sdk/operations.py is out of date: run uv run python packages/sdk/tools/generate_models.py"
    )


def test_every_operation_of_the_contract_has_a_client_method() -> None:
    """AC-486 (in part: pyright strict reports no error): The SDK is typed and covers the contract."""
    generator = _generator()
    operations = [
        op["operationId"]
        for item in _contract()["paths"].values()
        for method, op in item.items()
        if method in ("get", "put", "post", "patch", "delete")
    ]

    missing = [
        name
        for name in operations
        if name not in generator.BROWSER_ONLY and not callable(getattr(BatonClient, generator.snake(name), None))
    ]

    assert missing == []
    assert len(operations) - len(generator.BROWSER_ONLY) > 250


def test_an_operation_becomes_a_method_with_path_body_query_and_version_parameters() -> None:
    generator = _generator()
    document = {
        "paths": {
            "/v1/plans/{planId}/sections/{section}": {
                "put": {
                    "operationId": "updatePlanSection",
                    "summary": "Change one section",
                    "parameters": [
                        {"in": "path", "name": "planId", "required": True, "schema": {"type": "string"}},
                        {"in": "path", "name": "section", "required": True, "schema": {"type": "string"}},
                        {"in": "query", "name": "from", "schema": {"type": "string"}},
                        {"in": "query", "name": "dry_run", "required": True, "schema": {"type": "boolean"}},
                        {"in": "header", "name": "If-Match", "schema": {"type": "string"}},
                        {"in": "header", "name": "Idempotency-Key", "schema": {"type": "string"}},
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/SectionUpdate"}}},
                    },
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json": {"schema": {"$ref": "#/components/schemas/Section"}},
                                "text/markdown": {"schema": {"type": "string"}},
                            },
                        }
                    },
                }
            },
            "/v1/plans/{planId}:archive": {
                "post": {
                    "operationId": "archivePlan",
                    "parameters": [{"in": "path", "name": "planId", "required": True, "schema": {"type": "string"}}],
                    "responses": {"204": {"description": "archived"}},
                }
            },
        }
    }

    text = generator.render_operations_text(document)

    assert (
        "def update_plan_section(self, plan_id: str, section: str, body: SectionUpdate, *, dry_run: bool, "
        "from_: str | None = None, version: int | None = None, idempotency_key: str | None = None) -> Section:"
    ) in text
    assert '"from": from_' in text
    assert '"If-Match": etag(version)' in text
    assert "def update_plan_section_markdown(" in text
    assert "-> str:" in text
    assert "def archive_plan(self, plan_id: str, *, idempotency_key: str | None = None) -> None:" in text


def _client(handler: Any) -> tuple[BatonClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        reply: httpx.Response = handler(request)
        return reply

    return BatonClient(ORIGIN, "btn_dev_secret", transport=httpx.MockTransport(record), sleep=lambda _: None), seen


def test_a_versioned_write_sends_its_version_as_if_match_and_encodes_path_parameters() -> None:
    client, seen = _client(lambda request: httpx.Response(200, json={"section": "decisions", "version": 4}))

    client.update_note_section("prj_01jfb0q4z6x8n2m4k6h8g0f2d4", "a/b", {"text": "t", "reason": "why"}, version=3)

    assert seen[0].method == "PUT"
    assert seen[0].url.raw_path == b"/v1/projects/prj_01jfb0q4z6x8n2m4k6h8g0f2d4/note/sections/a%2Fb"
    assert seen[0].headers["if-match"] == '"3"'
    assert seen[0].headers["idempotency-key"]


def test_a_read_sends_only_the_query_values_given_and_the_markdown_form_returns_text() -> None:
    client, seen = _client(lambda request: httpx.Response(200, text="# Who does what\n"))

    text = client.get_plan_work_markdown("P-2f9", as_of="2026-12-20T17:00:00Z")

    assert text == "# Who does what\n"
    assert dict(seen[0].url.params) == {"format": "markdown", "as_of": "2026-12-20T17:00:00Z"}
    assert "idempotency-key" not in seen[0].headers


def test_an_answer_without_a_body_returns_none() -> None:
    client, seen = _client(lambda request: httpx.Response(204))

    result = client.mark_inbox_done("inb_01jfb0q4z6x8n2m4k6h8g0f2d4")

    assert result is None
    assert seen[0].url.path == "/v1/inbox/inb_01jfb0q4z6x8n2m4k6h8g0f2d4:done"


def test_snake_case_names_follow_the_operation_ids() -> None:
    generator = _generator()

    names = [generator.snake(name) for name in ("getPlanWork", "listAwayPeriods", "verifyState", "getMe")]

    assert names == ["get_plan_work", "list_away_periods", "verify_state", "get_me"]
    assert all(re.fullmatch(r"[a-z_]+", name) for name in names)
