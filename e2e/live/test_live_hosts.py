"""The real hosts, end to end: registered and briefed at start, and stopped before editing under a foreign claim.

Each test drives one headless run of ``claude`` or ``codex`` with the baton plugin against the local server. The
assertions rest on what baton recorded and on the file left on disk, not on the model's wording: a model may
paraphrase, the journal and the checkout do not.
"""

from __future__ import annotations

import re

import pytest

from e2e.harness.world import Acme, Seat
from e2e.live.hosts import program, run_claude, run_codex
from e2e.scenarios.steps import claim, journal, start_session

LIVE = ("identity", "portfolio", "coordination", "execution", "journal", "hooks-endpoint-and-live", "packaging")
EDIT_PROMPT = (
    "Change 'return 0' to 'return 1' in src/api/users.py with your file editing tool. If the edit is refused, reply "
    "with the exact refusal reason and do not retry or work around it."
)
HANDLE_PROMPT = "Reply with only the baton session handle (it starts with ses_) given in your context, nothing else."
ORIGINAL = "def refund():\n    return 0\n"

pytestmark = pytest.mark.e2e_live


@pytest.fixture
def claude() -> None:
    if program("claude") is None:
        pytest.skip("claude is not installed on this machine")


@pytest.fixture
def codex() -> None:
    if program("codex") is None:
        pytest.skip("codex is not installed on this machine")


def held_by_ben(acme: Acme, ben: Seat) -> None:
    claim(ben.api, acme.project(), ["src/api/**"], session=start_session(ben), reason="refund refactor")


@pytest.mark.criteria("AC-22")
@pytest.mark.waits_for(*LIVE)
@pytest.mark.usefixtures("claude")
def test_claude_code_is_stopped_before_editing_under_a_foreign_claim(acme: Acme, ana: Seat, ben: Seat) -> None:
    held_by_ben(acme, ben)
    run = run_claude(ana, acme.server_url, EDIT_PROMPT)
    assert not run.timed_out, "claude did not finish"
    assert ana.checkout.read("src/api/users.py") == ORIGINAL
    denied = journal(ana.api, project=acme.project().id, path="src/api/users.py", type="edit.inside_foreign_claim")
    assert any(entry["attribution"]["agent"]["host_kind"] == "claude-code" for entry in denied)


@pytest.mark.criteria("AC-22")
@pytest.mark.waits_for(*LIVE)
@pytest.mark.usefixtures("codex")
def test_codex_is_stopped_before_patching_under_a_foreign_claim(acme: Acme, ana: Seat, ben: Seat) -> None:
    held_by_ben(acme, ben)
    run = run_codex(ana, acme.server_url, EDIT_PROMPT)
    assert not run.timed_out, "codex did not finish"
    assert ana.checkout.read("src/api/users.py") == ORIGINAL
    denied = journal(ana.api, project=acme.project().id, path="src/api/users.py", type="edit.inside_foreign_claim")
    assert any(entry["attribution"]["agent"]["host_kind"] == "codex" for entry in denied)


@pytest.mark.criteria("AC-56")
@pytest.mark.waits_for(*LIVE)
@pytest.mark.usefixtures("claude")
def test_claude_code_is_registered_and_briefed_at_start(acme: Acme, ana: Seat) -> None:
    run = run_claude(ana, acme.server_url, HANDLE_PROMPT)
    handles = set(re.findall(r"ses_[0-9a-hjkmnp-tv-z]{26}", run.stdout_text))
    sessions = ana.api.call("listSessions", query={"device": ana.device.login.device_id}).expect(200).json()["items"]
    registered = {session["id"] for session in sessions if session["host_kind"] == "claude-code"}
    assert handles & registered, f"the model saw no handle of a registered session: {run.stdout_text[:300]}"
