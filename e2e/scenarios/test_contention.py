"""Two members and three agents contend for overlapping paths (R5, R6, R7).

Ana's Claude Code works on ``ana-mbp``; Ben runs Claude Code and Codex on ``ben-xps``: two members, three agents, two
devices (R20.1). Every edit goes through the simulated host and the real CLI, so these are the answers agents see.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from e2e.harness.errors import FeatureMissingError
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import claim, get_claim, journal, names_the_holder, only, release, session_handle

ANA = "Ana María López"


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@pytest.mark.criteria("AC-1")
def test_every_claim_carries_the_attribution_chain(acme: Acme, ana: Seat) -> None:
    session = session_handle(ana.host("claude-code").start())
    before = _time(ana.api.call("getMeta").expect(200).json()["time"])
    claim(ana.api, acme.project(), ["src/api/users.py"], session=session)
    after = _time(ana.api.call("getMeta").expect(200).json()["time"])

    granted = journal(ana.api, project=acme.project().id, session=session, type="claim.granted")
    who = only(granted, "claim.granted entry")["attribution"]
    assert (who["member"]["display_name"], who["agent"]["host_kind"]) == (ANA, "claude-code")
    assert (who["device"]["name"], who["session"]["id"]) == ("ana-mbp", session)
    assert before <= _time(who["at"]) <= after  # the server's time, never the client's


@pytest.mark.criteria("AC-16")
def test_a_directory_claim_covers_its_files_and_new_ones(acme: Acme, ana: Seat, ben: Seat) -> None:
    session = session_handle(ana.host("claude-code").start())
    claim(ana.api, acme.project(), ["src/api"], session=session, reason="refund refactor")
    agent = ben.host("claude-code")
    agent.start()

    existing = agent.edit("src/api/users.py", "return 0", "return 1")
    created = agent.create("src/api/new.py", "NEW = 1\n")

    assert (existing.denied, created.denied) == (True, True)
    assert not (ben.checkout.root / "src" / "api" / "new.py").exists()
    for call in (existing, created):
        assert names_the_holder(call.reason, display_name=ANA, host="Claude Code", device="ana-mbp")


@pytest.mark.criteria("AC-22")
def test_an_enforced_conflict_denies_each_host_with_a_useful_answer(acme: Acme, ana: Seat, ben: Seat) -> None:
    session = session_handle(ana.host("claude-code").start())
    held = claim(ana.api, acme.project(), ["src/api/**"], session=session, reason="refund refactor")["claim"]
    granted_at, lease_end = _time(held["granted_at"]), _time(held["lease_end"]["at"])

    answers = {}
    bens_sessions: set[str] = set()
    for kind in ("claude-code", "codex"):
        agent = ben.host(kind)
        bens_sessions.add(session_handle(agent.start()))
        answers[kind] = agent.edit("src/api/users.py", "return 0", "return 1")

    for kind, call in answers.items():
        text = call.reason
        assert call.denied, f"{kind} ran the edit"
        assert names_the_holder(text, display_name=ANA, host="Claude Code", device="ana-mbp"), text
        assert "refund refactor" in text  # the reason
        assert "[baton: text by" in text  # framed as data (R6.3)
        assert granted_at.strftime("%H:%M") in text  # since
        assert lease_end.strftime("%H:%M") in text  # lease end
        assert all(word in text for word in ("wait", "handoff", "other work")), text  # the three options
        assert len(text) <= 600, f"{kind}: the conflict answer has {len(text)} characters"
        assert call.pre[0].ascii_only
    recorded = journal(ana.api, project=acme.project().id, path="src/api/users.py", type="edit.inside_foreign_claim")
    decisions = sorted(
        (entry["attribution"]["session"]["host_kind"], entry["payload"]["decision"])
        for entry in recorded
        if entry["subject"]["id"] in bens_sessions  # the project is shared: earlier scenarios' entries are there too
    )
    assert decisions == [("claude-code", "denied"), ("codex", "denied")]


@pytest.mark.criteria("AC-24", "AC-19", "AC-51")
def test_three_agents_queue_in_arrival_order_with_growing_tokens(acme: Acme, ana: Seat, ben: Seat) -> None:
    ana_session = session_handle(ana.host("claude-code").start())
    ben_claude = ben.host("claude-code")
    ben_claude_session = session_handle(ben_claude.start())
    ben_codex_session = session_handle(ben.host("codex").start())

    first = claim(ana.api, acme.project(), ["src/api/**"], session=ana_session)["claim"]
    second = claim(ben.api, acme.project(), ["src/api/users.py"], session=ben_claude_session, wait=True)
    third = claim(ben.api, acme.project(), ["src/api/*.py"], session=ben_codex_session, wait=True)
    assert (second["outcome"], second["claim"]["queue_position"]) == ("waiting", 1)
    assert (third["outcome"], third["claim"]["queue_position"]) == ("waiting", 2)

    release(ana.api, first["id"], first["fencing_token"])
    granted = eventually(
        lambda: claim_if(ben, second["claim"]["id"], "granted"), timeout=5, what="Ben's Claude Code grant"
    )
    waiting = get_claim(ben.api, third["claim"]["id"])
    assert granted["fencing_token"] > first["fencing_token"]
    assert (waiting["state"], waiting["queue_position"]) == ("waiting", 1)

    notice = "\n".join(text for run in ben_claude.prompt() for text in run.model_text)
    assert "granted: src/api/users.py" in notice  # learned at the next hook call (R10.3)

    overlap = ben.api.call(
        "checkPaths", body={"project": acme.project().id, "paths": ["src/api/users.py"], "session": ben_codex_session}
    )
    holder = overlap.expect(200).json()["results"][0]["conflicts"][0]["holder"]
    assert holder["your_other_session"] is True  # Ben's two sessions conflict, and are named so (AC-19)

    release(ben.api, granted["id"], granted["fencing_token"])
    last = eventually(lambda: claim_if(ben, third["claim"]["id"], "granted"), timeout=5, what="Ben's Codex grant")
    assert last["fencing_token"] > granted["fencing_token"]


def claim_if(seat: Seat, claim_id: str, state: str) -> dict[str, Any] | None:
    current = get_claim(seat.api, claim_id)
    return current if current["state"] == state else None


@pytest.mark.waits_for("B-iiejkez9rtin")
def test_a_named_resource_conflicts_like_a_file_and_the_refusal_names_its_holder(
    acme: Acme, ana: Seat, ben: Seat
) -> None:
    """AC-8: Ana's agent holds environment:staging exclusively; Ben's exclusive claim without waiting is denied, and
    the answer names Ana, her agent, her device, her reason and the lease end."""
    project = acme.project()
    session = session_handle(ana.host("claude-code").start())
    staging = {"kind": "named", "project": project.id, "named": "environment:staging"}
    body = {"resource": staging, "mode": "exclusive", "session": session, "wait": False, "reason": "staging migration"}
    held = ana.api.call("createClaim", body=body).expect(200).json()["claim"]
    bens = session_handle(ben.host("codex").start())

    refused = ben.api.call(
        "createClaim", body={"resource": staging, "mode": "exclusive", "session": bens, "wait": False}
    )

    assert (refused.status, refused.problem) == (409, "claim-conflict")
    text = refused.json()["detail"]
    if "(claude-code on " in text:
        raise FeatureMissingError("the conflict text names the holder's agent by its host code, not its name")
    assert names_the_holder(text, display_name=ANA, host="Claude Code", device="ana-mbp"), text
    assert "staging migration" in text, text
    assert _time(held["lease_end"]["at"]).strftime("%H:%M") in text, text
    (conflict,) = refused.json()["conflicts"]
    assert (conflict["claim"], conflict["holder"]["member"]["display_name"]) == (held["id"], ANA)


@pytest.mark.criteria("AC-20")
@pytest.mark.waits_for("B-iiekdoimd9xk")
def test_a_renewed_intent_claim_lists_the_other_intent_holder_too(acme: Acme, ana: Seat, ben: Seat) -> None:
    """AC-20, R5.8: each holder's answer lists the other. Ben's intent claim on docs/guide.md lists Ana's; when Ana
    claims it again, her renewed answer lists Ben's (decision of the tech lead: shown to both holders)."""
    project = acme.project()
    anas_session, bens_session = (
        session_handle(ana.host("claude-code").start()),
        session_handle(ben.host("codex").start()),
    )
    anas = claim(ana.api, project, ["docs/guide.md"], session=anas_session, mode="intent")
    bens = claim(ben.api, project, ["docs/guide.md"], session=bens_session, mode="intent")

    again = claim(ana.api, project, ["docs/guide.md"], session=anas_session, mode="intent")

    assert (anas["outcome"], bens["outcome"], again["outcome"]) == ("granted", "granted", "renewed")
    assert [one["claim"] for one in bens["listed"]] == [anas["claim"]["id"]]
    if not again["listed"]:
        raise FeatureMissingError("a renewed intent claim's outcome lists no compatible claims of others")
    assert [one["claim"] for one in again["listed"]] == [bens["claim"]["id"]]
