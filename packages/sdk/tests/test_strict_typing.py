"""The SDK is checked by pyright in strict mode (R14.3): its source is in the root configuration's strict list, which
the type-check job runs on every change."""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_pyright_checks_the_sdk_source_in_strict_mode() -> None:
    """AC-486: the SDK's source is in the root configuration's strict list, so the type-check job checks it strictly."""
    configuration = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pyright"]
    assert "packages/sdk/src" in configuration["strict"]
    assert "packages" in configuration["include"]
    assert not any(Path("packages/sdk/src").is_relative_to(path) for path in configuration["exclude"])


def test_pyright_in_strict_mode_reports_no_error_in_the_sdk_source() -> None:
    """AC-486: pyright, run with the root ``pyproject.toml``, checks the SDK's source in strict mode with no error."""
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyright",
            "--outputjson",
            "--project",
            str(ROOT / "pyproject.toml"),
            "packages/sdk/src",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    report = json.loads(run.stdout)
    errors = [
        f"{diagnostic['file']}:{diagnostic['range']['start']['line'] + 1}: {diagnostic['message']}"
        for diagnostic in report["generalDiagnostics"]
        if diagnostic["severity"] == "error"
    ]
    assert errors == []
    assert report["summary"]["filesAnalyzed"] >= len(list((ROOT / "packages/sdk/src").rglob("*.py")))
