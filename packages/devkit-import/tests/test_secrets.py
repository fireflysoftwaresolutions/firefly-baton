"""Secrets in imported text are redacted before anything is sent (R32.10). The secrets are built at run time, so
no scanner of this repository finds a credential-shaped string in its files."""

from __future__ import annotations

from pathlib import Path

from baton_import import plan_import
from baton_import.secrets import Redactor

GITHUB = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
AWS = "AKIA" + "Z7Y6X5W4V3U2T6S2"
GENERIC_VALUE = "f9K2mQ7x" + "R4pL8vB3nT6w"


def test_a_known_token_becomes_a_marker_naming_its_rule() -> None:
    redactor = Redactor()
    assert redactor.text(f"push with {GITHUB} then") == "push with [redacted:github-pat] then"
    assert dict(redactor.found) == {"github-pat": 1}


def test_a_generic_assignment_keeps_its_name_and_loses_its_value() -> None:
    redactor = Redactor()
    assert redactor.text(f"api_key = '{GENERIC_VALUE}'") == "api_key = '[redacted:generic-api-key]'"


def test_names_that_only_look_like_assignments_stay() -> None:
    redactor = Redactor()
    text = 'token_budget: "default-budget-name" and secret_store = /etc/app/secret.json'
    assert redactor.text(text) == text


def test_redacting_twice_changes_nothing() -> None:
    redactor = Redactor()
    once = redactor.text(f"{AWS} and {GITHUB}")
    assert redactor.text(once) == once


def test_a_seeded_secret_in_an_item_never_leaves_the_machine(handoff: Path) -> None:
    """AC-503 (in part: report names no note or kind): An import stores a secret it finds redacted."""
    item = handoff / "items/globex/billing/T-iabc00aaaaaa.md"
    item.write_text(item.read_text().replace("POST /refunds answers 201", f"POST /refunds with {AWS}"))
    plan = plan_import(handoff)
    record = next(r for r in plan.records if r.source_id == "item:T-iabc00aaaaaa")
    assert AWS not in repr(record.wire())
    assert "[redacted:aws-access-token]" in record.payload["body"]
    assert plan.summary()["secrets_redacted"] == 1


def test_a_secret_in_a_changelog_reason_is_redacted(handoff: Path) -> None:
    """AC-503 (in part: report names no note or kind): An import stores a secret it finds redacted."""
    item = handoff / "items/globex/billing/T-iabc00aaaaaa.md"
    item.write_text(item.read_text().replace("why: picking it up", f"why: token {GITHUB}"))
    record = next(r for r in plan_import(handoff).records if r.source_id == "item:T-iabc00aaaaaa")
    assert record.changelog[-1].why == "token [redacted:github-pat]"
