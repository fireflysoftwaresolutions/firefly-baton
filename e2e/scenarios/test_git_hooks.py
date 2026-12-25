"""The git hooks are the backstop: commits under a foreign claim are stopped or warned, and each commit is recorded.

The hooks are installed by the real ``baton hooks install --git --repo`` into the checkout (R13.9), and git runs
them as it runs any config-defined hook (git 2.54 or later).
"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

import pytest

from e2e.harness.gitrepo import GitRepository
from e2e.harness.hosts import HookTable
from e2e.harness.server import ServerSettings, run_job
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import (
    claim,
    git_event,
    journal,
    names_the_holder,
    only,
    session_handle,
    start_session,
)

ANA = "Ana María López"


def with_baton_hooks(repository: GitRepository) -> GitRepository:
    installed = repository.install_baton_hooks()
    assert installed.returncode == 0, installed.stderr_text
    configured = repository.hook_configuration()
    assert configured.get("hook.baton-pre-commit.event") == "pre-commit", configured
    return repository


def change_users_module(repository: GitRepository) -> None:
    repository.write("src/api/users.py", "def refund():\n    return 1\n")
    repository.stage("src/api/users.py")


@pytest.mark.criteria("AC-65")
def test_a_commit_under_a_foreign_exclusive_claim_is_stopped_or_warned(
    acme: Acme, ana: Seat, ben: Seat, tmp_path: Path
) -> None:
    session = start_session(ana)
    claim(ana.api, acme.project("acme/payments"), ["src/api/**"], session=session, reason="refund refactor")
    claim(ana.api, acme.project("acme/ledger"), ["src/api/**"], session=session, reason="ledger cleanup")

    enforce = with_baton_hooks(ben.checkout)
    change_users_module(enforce)
    stopped = enforce.commit("fix: refund rounding")

    advise = with_baton_hooks(acme.checkout(ben.device, tmp_path / "ben-ledger", "acme/ledger"))
    advise.write("src/api/users.py", "def refund():\n    return 0\n")
    advise.git("add", "--all")
    advise.git("commit", "--no-verify", "--message", "chore: the file the scenario changes")
    change_users_module(advise)
    head = advise.head()
    warned = advise.commit("fix: ledger rounding")

    assert stopped.returncode != 0
    assert names_the_holder(stopped.stderr_text, display_name=ANA, host="Claude Code", device="ana-mbp")
    assert (warned.returncode, advise.parents()) == (0, [head])
    assert names_the_holder(
        warned.stdout_text + warned.stderr_text, display_name=ANA, host="Claude Code", device="ana-mbp"
    )


@pytest.mark.criteria("AC-66")
def test_a_commit_is_recorded_with_its_session(acme: Acme, ben: Seat) -> None:
    codex = ben.host("codex")
    session = session_handle(codex.start())  # the only live session in Ben's checkout
    repository = with_baton_hooks(ben.checkout)
    parent = repository.head()
    repository.write("src/b.py", "B = 2\n")
    repository.stage("src/b.py")
    committed = repository.commit("fix: b", environment=codex.bash_environment())
    assert committed.returncode == 0, committed.stderr_text

    recorded = only(
        [
            entry
            for entry in journal(ben.api, project=acme.project().id, path="src/b.py", type="result.recorded")
            if entry["payload"].get("kind") == "commit"
        ],
        "commit result for src/b.py",
    )
    details = recorded["payload"]["details"]
    assert (details["sha"], details["parents"], details["branch"]) == (repository.head(), [parent], "main")
    assert recorded["attribution"]["session"]["id"] == session
    assert "email" not in str(details)  # commit results carry a member id, never an email (G-3)


@pytest.mark.criteria("AC-144")
def test_enforcement_holds_when_a_host_hook_fails(acme: Acme, ana: Seat, ben: Seat) -> None:
    claim(ana.api, acme.project(), ["src/api/**"], session=start_session(ana), reason="refund refactor")
    codex = ben.host("codex")
    codex.hooks = HookTable.from_plugin("codex").with_timeout("PreToolUse", 0.01)  # Codex gives up on the hook
    codex.start()

    edit = codex.edit("src/api/users.py", "return 0", "return 1")
    assert edit.pre[0].completed.timed_out  # the host gave up on the hook
    assert edit.applied  # so Codex ran the edit

    repository = with_baton_hooks(ben.checkout)
    repository.stage("src/api/users.py")
    stopped = repository.commit("fix: refund rounding", environment=codex.bash_environment())
    assert stopped.returncode != 0
    assert names_the_holder(stopped.stderr_text, display_name=ANA, host="Claude Code", device="ana-mbp")
    inside = journal(ben.api, project=acme.project().id, path="src/api/users.py", type="edit.inside_foreign_claim")
    assert inside, "the edit inside Ana's claim was not recorded"


def _commit_results(seat: Seat, project_id: str, sha: str) -> list[dict[str, Any]]:
    # A commit's result names no paths of a push (contracts/hooks.md "Pushed commits"), so it is found by its sha.
    return [
        entry
        for entry in journal(seat.api, project=project_id, type="result.recorded")
        if entry["payload"].get("kind") == "commit" and entry["payload"].get("details", {}).get("sha") == sha
    ]


def _coverage(seat: Seat, project_id: str) -> dict[str, Any]:
    report = seat.api.call("reportProject", query={"project": project_id, "days": 7}).expect(200).json()
    return report["journal_coverage"]


@pytest.mark.criteria("AC-124")
def test_a_pushed_commit_no_hook_recorded_is_recorded_once_unattributed_and_lowers_the_coverage(
    acme: Acme, ben: Seat, baton_settings: ServerSettings
) -> None:
    """AC-124: Cara commits in a clone without baton hooks, and Ben pushes her commit with his own. The push names both:
    Ben's, which his post-commit recorded, stays the one result it was, and Cara's becomes one unattributed commit
    result marked as pushed once baton's recorder of pushed commits has run, which the scenario runs now instead of
    waiting for it. The
    same push sent again, as a retried push sends it, records nothing twice, and the project report's journal coverage
    counts one more commit and no more with a session."""
    project = acme.project().id
    bens, caras = secrets.token_hex(20), secrets.token_hex(20)
    paths = ["docs/pricing-survey.md", "docs/pricing-notes.md"]
    done = git_event("commit.done", paths=paths[:1], head=bens, commit={"sha": bens, "parents": []})
    ben.api.call("postGitEvent", body=done).expect(200)
    recorded = only(_commit_results(ben, project, bens), "commit result of Ben's commit")
    before = _coverage(ben, project)

    for attempt in ("first", "retried"):
        pushed = git_event(
            "push.intent",
            paths=paths,
            head=bens,
            push={"remote_ref": "refs/heads/main", "commits": [bens, caras]},
            key=f"git-push-{bens}-{attempt}",
        )
        assert ben.api.call("postGitEvent", body=pushed).expect(200).json()["decision"] == "allow"
    run_job(baton_settings, "PushedCommitRecorder.record")

    caras_result = only(_commit_results(ben, project, caras), "commit result of Cara's commit")
    details = caras_result["payload"]["details"]
    assert caras_result["attribution"]["session"] is None
    assert (details["session_resolution"], details.get("author"), details["branch"]) == ("pushed", None, "main")
    assert [entry["id"] for entry in _commit_results(ben, project, bens)] == [recorded["id"]]
    after = _coverage(ben, project)
    assert (after["commits"], after["with_session"]) == (before["commits"] + 1, before["with_session"])
