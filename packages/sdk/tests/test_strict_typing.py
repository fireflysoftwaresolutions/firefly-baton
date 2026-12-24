"""The SDK is checked by pyright in strict mode (R14.3): its source is in the root configuration's strict list, which
the type-check job runs on every change."""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_pyright_checks_the_sdk_source_in_strict_mode() -> None:
    """AC-486 (in part: pyright strict reports no error): The SDK is typed and covers the contract."""
    configuration = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pyright"]
    assert "packages/sdk/src" in configuration["strict"]
    assert "packages" in configuration["include"]
    assert not any(Path("packages/sdk/src").is_relative_to(path) for path in configuration["exclude"])
