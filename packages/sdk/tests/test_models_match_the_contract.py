"""The SDK's typed models are generated from contracts/openapi.yaml and must match it (R14.3)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
GENERATOR = ROOT / "packages" / "sdk" / "tools" / "generate_models.py"
MODELS = ROOT / "packages" / "sdk" / "src" / "baton_sdk" / "models.py"


def _generator() -> object:
    pytest.importorskip("yaml", reason="the generator reads the YAML contract; the client floor env has no PyYAML")
    spec = importlib.util.spec_from_file_location("generate_models", GENERATOR)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["generate_models"] = module
    spec.loader.exec_module(module)
    return module


def test_the_committed_models_are_what_the_contract_generates() -> None:
    generator = _generator()

    expected = generator.render(ROOT / "contracts" / "openapi.yaml")  # type: ignore[attr-defined]

    assert MODELS.read_text(encoding="utf-8") == expected, (
        "baton_sdk/models.py is out of date: run uv run python packages/sdk/tools/generate_models.py"
    )


def test_a_schema_becomes_a_typed_dict_with_required_and_optional_keys() -> None:
    generator = _generator()
    schemas = {
        "Claim": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "mode": {"type": "string", "enum": ["exclusive", "shared"]},
                "lease_end": {"type": ["string", "null"]},
                "moves": {"type": "array", "items": {"type": "object", "properties": {"from": {"type": "string"}}}},
                "holder": {"anyOf": [{"$ref": "#/components/schemas/Holder"}, {"type": "null"}]},
            },
            "required": ["id", "mode"],
        },
        "Holder": {"type": "object", "properties": {"name": {"type": "string"}}},
    }

    text = generator.render_schemas(schemas)  # type: ignore[attr-defined]

    assert "class Claim(TypedDict):" in text
    assert "    id: str\n" in text
    assert "    mode: Literal['exclusive', 'shared']\n" in text
    assert "    lease_end: NotRequired[str | None]\n" in text
    assert "    moves: NotRequired[list[ClaimMovesItem]]\n" in text
    assert "    holder: NotRequired[Holder | None]\n" in text
    assert "ClaimMovesItem = TypedDict('ClaimMovesItem', {'from': NotRequired['str']})" in text
