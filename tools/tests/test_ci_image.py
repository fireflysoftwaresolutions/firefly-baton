from __future__ import annotations

import hashlib
from pathlib import Path

from tools.ci_image import (
    DOCKERIGNORE,
    Health,
    allowed_contract_patterns,
    contract_problems,
    expected_contracts,
)

DOCKERIGNORE_TEXT = """\
*
!pyproject.toml
!contracts/openapi.yaml
!contracts/schemas/
**/__pycache__
"""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _contracts(tmp_path: Path) -> Path:
    contracts = tmp_path / "contracts"
    (contracts / "schemas" / "item").mkdir(parents=True)
    (contracts / "openapi.yaml").write_text("openapi: 3.1.0\n", encoding="utf-8")
    (contracts / "schemas" / "item" / "1.json").write_text("{}", encoding="utf-8")
    (contracts / "hooks.md").write_text("# Hooks\n", encoding="utf-8")
    return contracts


def test_the_allowed_contract_paths_come_from_the_negated_lines() -> None:
    assert allowed_contract_patterns(DOCKERIGNORE_TEXT) == ["openapi.yaml", "schemas/"]


def test_the_image_build_lets_in_the_documents_the_server_reads() -> None:
    patterns = allowed_contract_patterns(DOCKERIGNORE.read_text(encoding="utf-8"))

    assert {"openapi.yaml", "mcp-tools.json", "schemas/", "playbooks/"} <= set(patterns)


def test_expected_contracts_are_the_allowed_files_with_their_digests(tmp_path: Path) -> None:
    expected = expected_contracts(_contracts(tmp_path), ["openapi.yaml", "schemas/"])

    assert expected == {"openapi.yaml": _sha("openapi: 3.1.0\n"), "schemas/item/1.json": _sha("{}")}


def test_an_image_with_the_same_readable_read_only_documents_passes() -> None:
    expected = {"openapi.yaml": "a1"}

    assert contract_problems(expected, {"openapi.yaml": {"sha256": "a1", "writable": False}}) == []


def test_a_missing_unreadable_changed_writable_or_extra_document_is_named() -> None:
    expected = {"a.json": "1", "b.json": "2", "c.json": "3", "d.json": "4"}
    found = {
        "b.json": {"error": "PermissionError: Permission denied"},
        "c.json": {"sha256": "9", "writable": False},
        "d.json": {"sha256": "4", "writable": True},
        "e.json": {"sha256": "5", "writable": False},
    }

    assert contract_problems(expected, found) == [
        "/app/contracts/a.json is missing",
        "/app/contracts/b.json cannot be read by user 10001:10001: PermissionError: Permission denied",
        "/app/contracts/c.json differs from contracts/c.json",
        "/app/contracts/d.json can be changed by user 10001:10001",
        "/app/contracts/e.json is in the image but not in contracts/",
    ]


def test_a_container_is_settled_once_healthy_unhealthy_or_stopped() -> None:
    starting = Health.from_state({"Running": True, "Health": {"Status": "starting"}})
    healthy = Health.from_state({"Running": True, "Health": {"Status": "healthy"}})
    exited = Health.from_state({"Running": False, "ExitCode": 3, "Health": {"Status": "starting"}})

    assert (starting.settled(), healthy.settled(), exited.settled()) == (False, True, True)
    assert exited.exit_code == 3


def test_a_container_without_a_health_check_reports_none() -> None:
    assert Health.from_state({"Running": True}).status == "none"
