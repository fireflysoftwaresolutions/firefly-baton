"""A cloud session acts with its member's connector token and only advises (contracts/hooks.md "Cloud sessions";
R38.8, D30): its hooks warn about a conflict but never deny an edit, its records carry the member's cloud device and
are reported, never observed, and the git hooks of the same environment still stop a commit.

The cloud is a client machine with no device login, the environment the cloud setup page gives a session:
``BATON_URL``, the connector token Ben made in the console as ``BATON_TOKEN``, and ``CLAUDE_CODE_REMOTE=true`` in
Claude Code's cloud, with the real CLI's hooks and git hooks. A Codex cloud task runs no hooks of baton's: its setup
script installs the git hooks and starts the task's cloud session with the CLI, and the agent runs ``baton check``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from e2e.harness.cli import ClientMachine
from e2e.harness.gitrepo import GitRepository
from e2e.harness.hosts import SimulatedHost
from e2e.harness.waiting import eventually
from e2e.harness.world import REVOCATION_SECONDS, SCENARIO_FILES, Acme, Seat
from e2e.scenarios.steps import claim, journal, names_the_holder, start_session
from e2e.scenarios.test_document_handoff import claude_connectors  # noqa: F401 - Acme lets its people connect Claude

ANA = "Ana María López"
CLOUD_DEVICE = "cloud · Claude Code on the web"
CODEX_CLOUD_DEVICE = "cloud · Codex cloud"
SCOPES = ["read", "claims", "work", "plans", "ledger", "handoffs", "inbox"]
CLAUDE_CODE_CLOUD = {"CLAUDE_CODE_REMOTE": "true"}


def cloud_checkout(
    acme: Acme, root: Path, connector_token: str, owner: str, cloud: dict[str, str] = CLAUDE_CODE_CLOUD
) -> GitRepository:
    """A fresh clone of Payments in a cloud environment that runs with ``owner``'s connector token; ``cloud`` is
    what the vendor's cloud adds to the environment."""
    member = acme.members[owner]
    machine = ClientMachine(
        root=root,
        server_url=acme.server_url,
        extra={"BATON_TOKEN": connector_token, **cloud},
    )
    checkout = GitRepository.create(
        root / "payments", machine, remote=acme.project().remote, author=(member.name, member.person.email)
    )
    for path, text in SCENARIO_FILES.items():
        checkout.write(path, text)
    checkout.git("add", "--all")
    checkout.git("commit", "--no-verify", "--message", "chore: the files the scenario changes")
    installed = checkout.install_baton_hooks()
    assert installed.returncode == 0, installed.stderr_text
    return checkout


@dataclass
class BenCloud:
    """Ben's cloud environments in one scenario: the connector tokens he made for them in his console, and the agents
    that run there."""

    ben: Seat
    tokens: list[str] = field(default_factory=list[str])
    hosts: list[SimulatedHost] = field(default_factory=list[SimulatedHost])
    tasks: list[GitRepository] = field(default_factory=list[GitRepository])

    def connector_token(self, name: str) -> str:
        made = {"name": name, "scopes": SCOPES}
        issued = self.ben.device.owner.api.call("createConnectorToken", body=made).expect(201).json()
        self.tokens.append(str(issued["token_info"]["id"]))
        return str(issued["token"])

    def host(self, checkout: GitRepository) -> SimulatedHost:
        agent = SimulatedHost("claude-code", checkout.machine, checkout.root)
        self.hosts.append(agent)
        return agent

    def start_task(self, checkout: GitRepository) -> str:
        """A Codex cloud task's setup script ends with the task's cloud session, started with the CLI after the git
        hooks; the task ends it when it finishes."""
        setup = checkout.machine.baton("session", "start", "--host", "codex", "--json", cwd=checkout.root)
        assert setup.returncode == 0, setup.stdout_text + setup.stderr_text
        self.tasks.append(checkout)
        return str(json.loads(setup.stdout_text)["session"])

    def leave(self) -> None:
        """The cloud's agents quit, its tasks end their sessions, and Ben removes the tokens: no cloud session of his
        is live for the next scenario of the shared world, where it would take a claim handed to Ben instead of
        parking it."""
        for agent in self.hosts:
            agent.close()
        for task in self.tasks:
            finished = task.machine.baton("session", "end", cwd=task.root)
            assert finished.returncode == 0, finished.stdout_text + finished.stderr_text
        owner = self.ben.device.owner.api
        for token in self.tokens:
            owner.call("revokeToken", path={"tokenId": token}, body={"reason": "end of the scenario"}).expect(200)

        def ended() -> bool | None:
            live = owner.call("listSessions", query={"member": "me", "live": "true"}).expect(200).json()["items"]
            return True if not [one for one in live if one["device"]["kind"] == "cloud"] else None

        eventually(ended, timeout=REVOCATION_SECONDS, what="Ben's cloud sessions to end")


@pytest.fixture
def ben_cloud(ben: Seat, claude_connectors: None) -> Iterator[BenCloud]:  # noqa: F811 - the fixture imported above
    cloud = BenCloud(ben)
    yield cloud
    cloud.leave()


@pytest.mark.criteria("AC-163")
def test_a_cloud_session_without_a_runner_token_warns_but_never_denies(
    acme: Acme, ana: Seat, ben: Seat, ben_cloud: BenCloud, tmp_path: Path
) -> None:
    """AC-163: Payments enforces and Ana holds ``src/api/**``; Ben's Claude Code on the web session runs with his
    connector token. Its edit of ``src/api/users.py`` proceeds with the conflict as a warning, its records carry the
    device "cloud · Claude Code on the web" and are reported, and ``pre-commit`` stops its commit naming Ana's claim."""
    claim(ana.api, acme.project(), ["src/api/**"], session=start_session(ana), reason="refund refactor")
    token = ben_cloud.connector_token("Claude Code on the web")
    checkout = cloud_checkout(acme, tmp_path / "ben-cloud", token, "ben")
    web = ben_cloud.host(checkout)
    web.start()

    edit = web.edit("src/api/users.py", "return 0", "return 1")

    assert edit.applied, edit.reason  # the edit proceeds in an enforce project
    assert [run.decision for run in edit.pre] == ["allow"]
    assert names_the_holder(edit.reason, display_name=ANA, host="Claude Code", device="ana-mbp"), edit.reason
    entries = [
        entry
        for entry in journal(ben.api, project=acme.project().id, path="src/api/users.py")
        if (entry["attribution"].get("member") or {}).get("id") == ben.device.owner.id
    ]
    assert entries, "nothing was recorded for the cloud session's edit"
    assert {entry["attribution"]["device"]["name"] for entry in entries} == {CLOUD_DEVICE}
    assert {entry["attribution"]["trust"] for entry in entries} == {"cloud_reported"}  # reported, never observed
    assert "edit.inside_foreign_claim" not in {entry["type"] for entry in entries}  # warned, not denied

    checkout.stage("src/api/users.py")
    stopped = checkout.commit("fix: refund rounding", environment=web.bash_environment())

    assert stopped.returncode != 0
    assert names_the_holder(stopped.stderr_text, display_name=ANA, host="Claude Code", device="ana-mbp")


@pytest.mark.criteria("AC-267")
def test_a_codex_cloud_task_checks_from_the_cli_and_its_commit_is_stopped(
    acme: Acme, ana: Seat, ben: Seat, ben_cloud: BenCloud, tmp_path: Path
) -> None:
    """AC-267: Payments enforces and Ana holds ``src/api/**``; Ben's Codex cloud task runs with his connector token and
    the git hooks its setup script installed, and the setup script started the task's cloud session. The agent's
    ``baton check`` of ``src/api/users.py`` answers Ana's claim as a warning, the records carry the device "cloud ·
    Codex cloud" and are reported, and ``pre-commit`` stops the task's commit naming Ana's claim."""
    held = claim(ana.api, acme.project(), ["src/api/**"], session=start_session(ana), reason="refund refactor")
    token = ben_cloud.connector_token("Codex cloud")
    checkout = cloud_checkout(acme, tmp_path / "ben-codex-cloud", token, "ben", cloud={})
    machine = checkout.machine
    session = ben_cloud.start_task(checkout)

    checked = machine.baton("check", "src/api/users.py", "--json", cwd=checkout.root)

    answer = json.loads(checked.stdout_text)
    assert answer["decision"] == "warn", checked.stdout_text  # a warning, never a denial, in an enforce project
    ((result,),) = [answer["results"]]
    assert (result["status"], [conflict["claim"] for conflict in result["conflicts"]]) == (
        "conflict",
        [held["claim"]["id"]],
    )
    assert f"src/api/users.py is held by {ANA}" in answer["text"], answer["text"]

    checkout.write("src/api/users.py", SCENARIO_FILES["src/api/users.py"].replace("return 0", "return 1"))
    checkout.stage("src/api/users.py")
    stopped = checkout.commit("fix: refund rounding")

    assert stopped.returncode != 0
    assert names_the_holder(stopped.stderr_text, display_name=ANA, host="Claude Code", device="ana-mbp")
    entries = [
        entry
        for entry in journal(ben.api, project=acme.project().id)
        if (entry["attribution"].get("member") or {}).get("id") == ben.device.owner.id
    ]
    recorded = {entry["type"] for entry in entries}
    assert {"session.started", "claim.met", "edit.inside_foreign_claim"} <= recorded, recorded
    assert {entry["attribution"]["device"]["name"] for entry in entries} == {CODEX_CLOUD_DEVICE}
    assert {entry["attribution"]["trust"] for entry in entries} == {"cloud_reported"}  # reported, never observed
    assert {(entry["attribution"].get("session") or {}).get("id") for entry in entries} == {session}
