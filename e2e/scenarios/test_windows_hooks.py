"""Hooks on Windows meet claims made on Linux (R39.2, R39.3, R39.6, EC-45): Ana's checkout sits under a profile with
a space and an accent, her agent may name a file in another case with a lowercase drive letter, and the hooks run
from every Windows shell and from git's pre-commit.

These scenarios run on the windows-latest job of the end-to-end suite (``platforms("windows")``): only a Windows
client gives a hook a Windows path. The path conversion itself is unit-tested on every platform
(packages/protocol/tests/paths/test_wire.py).
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from e2e.harness import processes
from e2e.harness.hosts import HookTable, Shell, SimulatedHost, shell_argv
from e2e.harness.world import SCENARIO_FILES, Acme, Seat, revoke
from e2e.scenarios.steps import claim, journal, session_handle, start_session
from e2e.scenarios.test_git_hooks import change_users_module, with_baton_hooks

BEN = "Ben Okafor"
NETWORK_BUDGET_SECONDS = 1.5  # NFR-4: each hook call gives up on the network after 1.5 s


@pytest.fixture
def ana_on_windows(acme: Acme, tmp_path: Path) -> Iterator[Seat]:
    """Ana's Windows 11 laptop, with her checkout of Payments under a profile named ``Ana María``."""
    device = acme.device("ana", "ana-win", platform="windows", root=tmp_path / "ana-win")
    checkout = acme.checkout(device, tmp_path / "Users" / "Ana María" / "payments")
    for path, text in SCENARIO_FILES.items():
        checkout.write(path, text)
    checkout.git("add", "--all")
    checkout.git("commit", "--no-verify", "--message", "chore: the files the scenarios edit")
    taken = Seat(acme, device, checkout)
    yield taken
    revoke(taken)


def codex(seat: Seat, shell: Shell | None = None) -> SimulatedHost:
    """Ana's Codex, whose hooks ``baton hooks install --codex`` writes and Codex runs through a shell."""
    host = SimulatedHost("codex", seat.device.machine, seat.checkout.root, HookTable.from_codex_install(), shell=shell)
    seat.acme.hosts.append(host)
    return host


def bens_claim_on_users(acme: Acme, ben: Seat) -> None:
    """Ben's session on Linux holds ``src/api/users.py``."""
    session = start_session(ben, project=acme.project())
    claim(ben.api, acme.project(), ["src/api/users.py"], session=session, reason="refund rounding")


@pytest.mark.platforms("windows")
@pytest.mark.criteria("AC-173")
def test_a_windows_path_in_another_case_meets_bens_linux_claim(acme: Acme, ana_on_windows: Seat, ben: Seat) -> None:
    bens_claim_on_users(acme, ben)
    agent = codex(ana_on_windows)
    session = session_handle(agent.start())
    written = str(ana_on_windows.checkout.root / "Src" / "API" / "Users.py")
    named = written[0].lower() + written[1:]  # c:\Users\…\Ana María\payments\Src\API\Users.py

    call = agent.edit("src/api/users.py", "return 0", "return 1", as_named=named)

    assert call.denied, call.reason
    assert BEN in call.reason, call.reason
    sent = [
        entry
        for entry in journal(ana_on_windows.api, project=acme.project().id, type="edit.inside_foreign_claim")
        if entry["subject"]["id"] == session
    ]
    assert len(sent) == 1, sent
    assert "Src/API/Users.py" in str(sent[0]), sent[0]  # the hook sent the path relative to the checkout, in `/`


def shell_start_seconds(shell: Shell) -> float:
    """How long the shell itself takes to run nothing: the host's cost, which baton's budget does not count."""
    started = time.monotonic()
    completed = processes.run(shell_argv(shell, "exit 0"), cwd=Path.cwd(), env=dict(os.environ), timeout=60)
    assert completed.returncode == 0, completed.stderr_text
    return time.monotonic() - started


@pytest.mark.platforms("windows")
@pytest.mark.criteria("AC-178")
@pytest.mark.parametrize("shell", ["pwsh", "powershell", "cmd", "bash"])
def test_the_hooks_deny_the_edit_from_every_windows_shell_within_the_budget(
    acme: Acme, ana_on_windows: Seat, ben: Seat, shell: Shell
) -> None:
    """PowerShell 7, Windows PowerShell 5.1, cmd.exe and Git Bash: Codex runs its hooks through each."""
    bens_claim_on_users(acme, ben)
    agent = codex(ana_on_windows, shell)
    session_handle(agent.start())
    own_start = shell_start_seconds(shell)

    call = agent.edit("src/api/users.py", "return 0", "return 1")

    assert call.denied, f"{shell}: {call.reason}"
    assert BEN in call.reason, call.reason
    assert all(word in call.reason for word in ("wait", "handoff", "other work")), call.reason  # AC-22's answer
    (pre,) = call.pre
    assert pre.completed.seconds - own_start <= NETWORK_BUDGET_SECONDS, (shell, pre.completed.seconds, own_start)


@pytest.mark.platforms("windows")
@pytest.mark.criteria("AC-178")
def test_claude_codes_hook_and_gits_pre_commit_deny_on_windows(acme: Acme, ana_on_windows: Seat, ben: Seat) -> None:
    """Claude Code starts its hooks with no shell (exec form); Git for Windows runs pre-commit through its own sh."""
    bens_claim_on_users(acme, ben)
    claude = SimulatedHost("claude-code", ana_on_windows.device.machine, ana_on_windows.checkout.root)
    acme.hosts.append(claude)
    session_handle(claude.start())

    call = claude.edit("src/api/users.py", "return 0", "return 1")
    assert call.denied, call.reason
    assert BEN in call.reason, call.reason
    (pre,) = call.pre
    assert pre.completed.seconds <= NETWORK_BUDGET_SECONDS, pre.completed.seconds  # no shell to start first

    repository = with_baton_hooks(ana_on_windows.checkout)
    change_users_module(repository)
    stopped = repository.commit("fix: refund rounding", environment=claude.bash_environment())
    assert stopped.returncode != 0, stopped.stdout_text
    assert BEN in stopped.stderr_text, stopped.stderr_text
