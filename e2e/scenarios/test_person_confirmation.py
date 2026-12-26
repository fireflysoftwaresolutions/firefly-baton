"""A person-only write from the device CLI waits for its person (D169, ADR 0047; contracts/hooks.md, the CLI flow).

An agent with a shell can run the CLI with the device token, so baton answers such a write 403
``person-confirmation-required`` with a pending ``pcf_`` confirmation. The CLI prints the console page and waits; the
person approves it in the console; the CLI sends the same request again with ``X-Baton-Confirmation`` and the write
lands once. The confirmation is good for that one request, once.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from e2e.harness import processes
from e2e.harness.cli import scripts_directory
from e2e.harness.errors import FeatureMissingError
from e2e.harness.waiting import eventually
from e2e.harness.world import Member, Seat
from e2e.scenarios.steps import journal

# The CLI's line on stderr: "Confirm in the console: <origin>/confirm/pcf_… (expires HH:MM)" (baton_cli/confirm.py).
_ASKED = re.compile(r"Confirm in the console: https?://\S+/confirm/(pcf_[0-9a-hjkmnp-tv-z]{26}) \(expires \d\d:\d\d\)")
CLI_WAIT_SECONDS = 60.0


def confirmation_asked(cli: processes.Background) -> str | None:
    """The ``pcf_`` id the waiting CLI printed; a CLI that finished without asking means the gate is not built."""
    found = _ASKED.search(cli.output())
    if found:
        return found.group(1)
    if not cli.running():
        raise FeatureMissingError(f"the device CLI's write needed no person confirmation:\n{cli.output()}")
    return None


def approve_as_the_person(member: Member, confirmation: str) -> None:
    """The person approves the confirmation in their console session (approvePersonConfirmation, console only)."""
    view = member.api.call("approvePersonConfirmation", path={"confirmationId": confirmation}).expect(200).json()
    assert view["state"] == "approved", view


@pytest.mark.criteria("AC-340")
def test_a_device_cli_write_lands_once_after_its_person_approves(ana: Seat, tmp_path: Path) -> None:
    member = ana.device.owner
    before = member.api.call("getMember", path={"memberId": member.id}).expect(200).json()
    capacity = 7 if before["capacity"] != 7 else 6

    command = [str(scripts_directory() / "baton"), "me", "capacity", str(capacity), "--no-browser"]
    cli = processes.Background(
        command, cwd=ana.checkout.root, env=ana.device.machine.environment(), log=tmp_path / "cli.log"
    )
    try:
        confirmation = eventually(lambda: confirmation_asked(cli), timeout=CLI_WAIT_SECONDS, what="the CLI to ask")
        pending = ana.api.call("getPersonConfirmation", path={"confirmationId": confirmation}).expect(200).json()
        assert (pending["state"], pending["operation"]) == ("pending", "setMemberWork")
        assert str(capacity) in pending["summary"]

        approve_as_the_person(member, confirmation)
        eventually(lambda: None if cli.running() else True, timeout=CLI_WAIT_SECONDS, what="the CLI to finish")
    finally:
        exit_code = cli.stop()
    assert exit_code == 0, cli.output()

    after = member.api.call("getMember", path={"memberId": member.id}).expect(200).json()
    assert after["capacity"] == capacity
    changes = [e for e in journal(member.api, type="member.capacity_changed") if e["subject"]["id"] == member.id]
    assert len(changes) == 1, changes  # the write landed once
    used = ana.api.call("getPersonConfirmation", path={"confirmationId": confirmation}).expect(200).json()
    assert used["state"] == "used"

    again = ana.api.call(
        "setMemberWork",
        path={"memberId": member.id},
        body={"capacity": capacity, "base_version": after["version"]},
        headers={"X-Baton-Confirmation": confirmation},
    )
    assert (again.status, again.problem) == (403, "person-confirmation-required")  # used once, never twice
    assert again.json()["confirmation"]["id"] != confirmation  # a retry starts a new confirmation
