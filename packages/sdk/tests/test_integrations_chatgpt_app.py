"""The ChatGPT app definition (integrations/chatgpt-app): its tool list is the chat profile, its listing fits
ChatGPT's limits, and its plugin package points at one deployment with the brand's icons."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import sys
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
BATON = "https://baton.example.org"
ISSUER = "https://id.example.org/realms/firefly"
NOTICE = "https://example.org/baton/processing-notice"


def load_app() -> ModuleType:
    spec = importlib.util.spec_from_file_location("chatgpt_app", ROOT / "integrations" / "chatgpt-app" / "app.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["chatgpt_app"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def app() -> ModuleType:
    return load_app()


@pytest.fixture
def definition(app: ModuleType) -> dict[str, Any]:
    return copy.deepcopy(app.load_definition(ROOT))


def test_the_definition_lists_the_chat_core_set_in_the_contracts_order(app: ModuleType) -> None:
    assert app.check(ROOT) == []
    core = app.contract_core_set(ROOT)
    assert len(core) == 22
    assert core[:3] == ["baton_session", "baton_status", "baton_board"]
    assert core[-3:] == ["baton_take_answer", "baton_work_board", "baton_standup"]


def test_a_missing_an_extra_and_a_moved_tool_are_each_named(app: ModuleType, definition: dict[str, Any]) -> None:
    catalog = app.load_catalog(ROOT)
    core = app.contract_core_set(ROOT)
    tools = definition["tools"]

    missing = [name for name in tools if name != "baton_take"]
    extra = [*tools, "baton_plan_get"]
    moved = [tools[1], tools[0], *tools[2:]]

    assert app.tool_problems(missing, core, catalog) == ["the definition leaves out baton_take"]
    assert app.tool_problems(extra, core, catalog) == ["baton_plan_get is not in the chat core set"]
    assert app.tool_problems(moved, core, catalog) == [
        "the tools are not in the contract's order: baton_status before baton_session"
    ]


def test_a_tool_without_its_confirmation_hints_is_named(app: ModuleType, definition: dict[str, Any]) -> None:
    catalog = copy.deepcopy(app.load_catalog(ROOT))
    release = next(tool for tool in catalog if tool["name"] == "baton_release")
    del release["annotations"]["destructiveHint"]

    problems = app.tool_problems(definition["tools"], app.contract_core_set(ROOT), catalog)

    assert problems == ["baton_release has no destructiveHint, so ChatGPT cannot tell whether to confirm it"]


def test_the_listing_must_fit_chatgpts_limits(app: ModuleType, definition: dict[str, Any]) -> None:
    definition["displayName"] = "firefly baton for teams of people and agents"
    definition["defaultPrompt"] = [*definition["defaultPrompt"], "One more prompt than ChatGPT shows."]
    definition["brandColor"] = "amber"

    assert app.listing_problems(definition, ROOT) == [
        "displayName is 44 characters; ChatGPT allows 30",
        "defaultPrompt has 4 prompts; ChatGPT allows 3",
        "brandColor is not a #rrggbb color",
    ]


def test_an_icon_must_come_from_the_brand_folder(app: ModuleType, definition: dict[str, Any]) -> None:
    definition["icons"]["logo"] = "integrations/chatgpt-app/logo.png"

    assert app.listing_problems(definition, ROOT) == ["icons.logo must be a PNG under brand/exports/"]


def test_the_package_points_at_one_deployment_with_the_brands_icons(app: ModuleType, tmp_path: Path) -> None:
    archive = app.build_package(ROOT, tmp_path, baton_url=BATON, issuer=ISSUER, privacy_url=NOTICE)

    with zipfile.ZipFile(archive) as package:
        names = set(package.namelist())
        plugin = json.loads(package.read("firefly-baton/plugin.json"))
        mcp = json.loads(package.read("firefly-baton/mcp.json"))
        logo = package.read("firefly-baton/assets/logo.png")

    assert "firefly-baton/assets/composer-icon.png" in names
    interface = plugin["extensions"]["com.openai"]["interface"]
    assert interface["logo"] == "./assets/logo.png"
    assert interface["privacyPolicyURL"] == NOTICE
    brand_logo = (ROOT / "brand" / "exports" / "baton-symbol-color-512.png").read_bytes()
    assert hashlib.sha256(logo).hexdigest() == hashlib.sha256(brand_logo).hexdigest()
    server = mcp["mcpServers"]["baton"]
    assert server == {
        "type": "streamable-http",
        "url": f"{BATON}/mcp",
        "extensions": {
            "com.openai": {
                "auth": {
                    "type": "oauth",
                    "authorizationUrl": f"{ISSUER}/protocol/openid-connect/auth",
                    "tokenUrl": f"{ISSUER}/protocol/openid-connect/token",
                    "registrationUrl": f"{ISSUER}/clients-registrations/openid-connect",
                    "client": {"mode": "dcr"},
                    "baseScopes": [
                        "baton.read",
                        "baton.claims",
                        "baton.work",
                        "baton.ledger",
                        "baton.handoffs",
                        "baton.inbox",
                        "offline_access",
                    ],
                }
            }
        },
    }
    assert "secret" not in json.dumps(mcp).lower()


def test_the_full_tool_set_package_uses_the_full_sets_resource(app: ModuleType, tmp_path: Path) -> None:
    archive = app.build_package(ROOT, tmp_path, baton_url=BATON, issuer=ISSUER, privacy_url=NOTICE, full=True)

    with zipfile.ZipFile(archive) as package:
        mcp = json.loads(package.read("firefly-baton/mcp.json"))

    assert mcp["mcpServers"]["baton"]["url"] == f"{BATON}/mcp/all"


@pytest.mark.parametrize(
    "url",
    ["http://baton.example.org", "https://ana:secret@baton.example.org", "https://baton.example.org/mcp?x=1"],
)
def test_the_package_refuses_an_address_chatgpt_must_not_use(app: ModuleType, tmp_path: Path, url: str) -> None:
    with pytest.raises(ValueError, match="HTTPS address"):
        app.build_package(ROOT, tmp_path, baton_url=url, issuer=ISSUER, privacy_url=NOTICE)
