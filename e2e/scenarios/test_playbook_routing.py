"""A playbook's steps go to the agents whose capabilities match, the starter's own first (R45.2, R46.2).

Ana has two agents: her Claude Code agent researches and writes, her Codex agent reviews. Ben's Claude Code agent
researches too. Ana creates the research item "EU pricing study", starts the built-in market research playbook for
it and names herself for the first step. Every step finds someone: the research steps go to Ana's researcher before
Ben's, the fact check to her reviewer, the report to her writer.

A person has one agent per host and device (R46.9, D624), and the suite's people enroll a device in every scenario, so
each agent here is the one on the scenario's own device. An agent outlives its device's revocation, so the capabilities
set here would outlive the scenario: each agent's list comes back afterwards.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from e2e.harness.api import Api
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import start_session

QUESTION = "What do small EU merchants pay to price in euros across borders?"
RESEARCH_STEPS = ("plan-sources", "collect", "screen", "extract")


def agent_of(api: Api, member_id: str, host_kind: str, device_id: str) -> dict[str, Any]:
    """The person's agent of ``host_kind`` on ``device_id``: exactly one (D624), on whichever page it is."""
    agents: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        query = {"member": member_id, "limit": 200, "cursor": cursor}
        page = api.call("listAgents", query=query).expect(200).json()
        agents.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    found = [
        agent
        for agent in agents
        if agent["host_kind"] == host_kind and (agent.get("device") or {}).get("id") == device_id
    ]
    assert len(found) == 1, f"{member_id} has {len(found)} {host_kind} agents on {device_id}: {found}"
    return dict(found[0])


@pytest.fixture
def capabilities(acme: Acme) -> Iterator[Any]:
    """Set an agent's capabilities as its person does in the console; each agent's list comes back afterwards."""
    before: list[tuple[Api, dict[str, Any]]] = []

    def give(owner: str, agent: dict[str, Any], *names: str) -> None:
        api = acme.members[owner].api
        before.append((api, agent))
        api.call(
            "updateAgent",
            path={"agentId": agent["id"]},
            body={"capabilities": list(names)},
            if_match=f'"{agent["version"]}"',
        ).expect(200)

    yield give
    for api, agent in reversed(before):
        now = agent_of(api, agent["member"]["id"], agent["host_kind"], agent["device"]["id"])
        api.call(
            "updateAgent",
            path={"agentId": agent["id"]},
            body={"capabilities": list(agent.get("capabilities") or [])},
            if_match=f'"{now["version"]}"',
        ).expect(200)


@pytest.mark.criteria("AC-214")
def test_the_market_research_playbook_starts_with_its_steps_assigned_by_capability(
    acme: Acme, ana: Seat, ben: Seat, capabilities: Any
) -> None:
    project = acme.project()
    session = start_session(ana, project=project)
    start_session(ana, host_kind="codex", project=project)
    start_session(ben, project=project)
    ana_id, ben_id = acme.members["ana"].id, acme.members["ben"].id
    console = acme.members["ana"].api
    anas_device, bens_device = ana.device.login.device_id, ben.device.login.device_id
    researcher = agent_of(console, ana_id, "claude-code", anas_device)
    reviewer = agent_of(console, ana_id, "codex", anas_device)
    bens = agent_of(acme.members["ben"].api, ben_id, "claude-code", bens_device)
    capabilities("ana", researcher, "research", "writing")
    capabilities("ana", reviewer, "review")
    capabilities("ben", bens, "research")

    study = (
        console.call("createItem", body={"project": project.id, "type": "research", "title": "EU pricing study"})
        .expect(201)
        .json()
    )
    run = (
        ana.api.call(
            "startPlaybookRun",
            path={"namespace": "baton", "name": "market-research"},
            body={
                "project": project.id,
                "session": session,
                "item": study["id"],
                "inputs": {"question": QUESTION},
                "assignments": {"frame": {"member": ana_id}},
            },
        )
        .expect(201)
        .json()
    )

    assert run["playbook"] == "baton:playbook/market-research@1"
    assert len(run["playbook_digest"]) == 64
    steps = {step["definition_key"]: step for step in run["steps"]}
    assert list(steps) == ["frame", *RESEARCH_STEPS, "fact-check", "synthesize", "review"]  # the 8 steps of R45.3
    assert [key for key, step in steps.items() if step["optional"]] == ["plan-sources", "screen"]
    assert run["unassigned_steps"] == []

    def holder(key: str) -> str | None:
        assignee = steps[key]["assignee"] or {}
        return (assignee.get("agent") or assignee.get("member") or {}).get("id")

    assert holder("frame") == ana_id
    assert {key: holder(key) for key in RESEARCH_STEPS} == dict.fromkeys(RESEARCH_STEPS, researcher["id"])
    assert holder("fact-check") == reviewer["id"]
    assert holder("synthesize") == researcher["id"]
    assert run["item"] == study["id"]
