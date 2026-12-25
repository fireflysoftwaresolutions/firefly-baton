"""Playbook runs over HTTP: startPlaybookRun, the evidence gate of transitionStep with outcomes, postCheckpoint,
listStepCheckpoints and resumeStep. Every answer, problems included, is checked against contracts/openapi.yaml.

The work is a market study (a question about fees on instant payouts), on the built-in playbook."""

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.canonical import format_time
from baton_protocol.ids import decode, encode
from baton_server.execution.domain.work import StepState
from baton_server.identity.application.api import Agent
from baton_server.ledger.application.api import EvidenceCheck, EvidenceResult, StepEvidence
from baton_server.shared.kernel.work_units import RunItem
from packages.server.tests.unit.coordination.builders import ORG, PROJECT
from packages.server.tests.unit.execution.slices import EXECUTION_BEANS, HOOK_BEANS, Slice, device_caller, member
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.web.support import answer, bearer, web_client
from packages.server.tests.web.test_registry import Web, catalog, web

__all__ = ["catalog", "web"]  # the registry over HTTP, with this release's built-ins loaded

CALLERS = {name: device_caller(name) for name in ("ana", "ben", "cara", "lea")}
QUESTION = "How do small merchants react to a fee on instant payouts?"
DELIVERABLE = "DL-ihu5cyodam52"


@pytest.fixture
def world() -> Slice:
    return Slice()


@pytest.fixture
async def client(world: Slice) -> AsyncIterator[PyFlyTestClient]:
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=world.overrides()) as started:
        yield started


def session_of(client: PyFlyTestClient, who: str = "ana", host: str = "host") -> str:
    request = {
        "host_kind": "claude-code",
        "host_session_id": f"{who}-{host}",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
    }
    return answer(client.post("/v1/sessions", json=request, headers=bearer(who)), "startSession", 201)["session"]["id"]


def start(client: PyFlyTestClient, session: str, **changes: Any) -> Any:
    body = {"project": encode("prj", PROJECT), "session": session, "inputs": {"question": QUESTION}, **changes}
    return client.post("/v1/playbooks/baton/market-research:start", json=body, headers=bearer("ana"))


def step(run: dict[str, Any], key: str) -> dict[str, Any]:
    return next(found for found in run["steps"] if found["definition_key"] == key)


def move(client: PyFlyTestClient, run: dict[str, Any], key: str, event: str, *, who: str = "ana", **body: Any) -> Any:
    path = f"/v1/runs/{run['id']}/steps/{step(run, key)['id']}/transitions"
    return client.post(path, json={"event": event, **body}, headers=bearer(who))


def test_a_playbook_starts_as_a_run_pinned_to_its_version(client: PyFlyTestClient) -> None:
    run = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    assert run["playbook"] == "baton:playbook/market-research@1"
    assert len(run["playbook_digest"]) == 64
    assert [found["definition_key"] for found in run["steps"]][:3] == ["frame", "plan-sources", "collect"]
    frame = step(run, "frame")
    assert frame["performer"] == {"role": "requester"}
    assert frame["outcomes"] == ["done"]
    assert frame["needs"] == []
    assert frame["assignee"]["member"]["display_name"] == "Ana"
    assert step(run, "review")["outcomes"] == ["approved", "changes_requested"]
    assert step(run, "plan-sources")["needs"] == [
        {"type": "step_closed", "detail": "step 1. Frame the question closed"}
    ]
    assert run["inputs"]["question"]["text"] == QUESTION
    assert run["unassigned_steps"] == ["plan-sources", "collect", "screen", "extract", "fact-check", "synthesize"]


def test_a_start_with_a_title_and_a_plan_serves_a_new_item_in_that_plan(client: PyFlyTestClient, world: Slice) -> None:
    world.items.plan("P-ii8hy6i0cnzb")
    body = {"title": "EU heat pumps", "plan": "P-ii8hy6i0cnzb"}
    run = answer(start(client, session_of(client), **body), "startPlaybookRun", 201)
    assert run["goal"]["text"] == "EU heat pumps"
    assert run["item"] == world.items.created_ids[0]
    assert world.items.created == [("research", "EU heat pumps", PROJECT, "P-ii8hy6i0cnzb")]


def test_a_start_answers_the_contracts_problems(client: PyFlyTestClient) -> None:
    session = session_of(client)
    unknown = client.post(
        "/v1/playbooks/baton/vendor-review:start",
        json={"project": encode("prj", PROJECT), "session": session},
        headers=bearer("ana"),
    )
    assert answer(unknown, "startPlaybookRun", 404)["slug"] == "not-found"
    missing = answer(start(client, session, inputs={}), "startPlaybookRun", 422)
    assert missing["errors"] == [{"pointer": "/inputs/question", "message": "required"}]
    skipped = answer(start(client, session, skip=["collect"]), "startPlaybookRun", 422)
    assert skipped["errors"] == [{"pointer": "/skip/0", "message": "collect"}]


def test_a_step_starts_and_closes_only_when_its_criteria_hold(client: PyFlyTestClient) -> None:
    run = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    early = answer(move(client, run, "plan-sources", "start"), "transitionStep", 409)
    assert (early["slug"], early["criterion"]) == ("entry-criteria-unmet", {"type": "step_closed", "step": "frame"})
    answer(move(client, run, "frame", "start"), "transitionStep", 200)
    wrong = answer(
        move(client, run, "frame", "close", glyph="✓", text="Framed", outcome="approved"), "transitionStep", 422
    )
    assert wrong["errors"][0]["pointer"] == "/outcome"
    waiting = answer(
        move(client, run, "frame", "close", glyph="✓", text="The question is framed"), "transitionStep", 200
    )
    assert waiting["state"] == "running"
    assert waiting["needs"] == [{"type": "approval", "detail": "1 approval by maintainer"}]


def test_a_running_step_records_checkpoints_listed_newest_first(client: PyFlyTestClient) -> None:
    run = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    frame = step(run, "frame")
    path = f"/v1/runs/{run['id']}/steps/{frame['id']}/checkpoints"
    early = answer(client.post(path, json={"note": "Read the brief"}, headers=bearer("ana")), "postCheckpoint", 409)
    assert early["slug"] == "transition-not-allowed"
    answer(move(client, run, "frame", "start"), "transitionStep", 200)
    first = answer(client.post(path, json={"note": "Read the brief"}, headers=bearer("ana")), "postCheckpoint", 201)
    assert (first["cause"], first["note"]["text"]) == ("resume_note", "Read the brief")
    listed = client.get(path, headers=bearer("ben"))
    page = answer(listed, "listStepCheckpoints", 200)
    assert [found["id"] for found in page["items"]] == [first["id"]]
    assert listed.headers["baton-journal-position"]
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    assert step(read, "frame")["last_checkpoint"]["id"] == first["id"]


def test_a_step_its_ended_session_left_unverified_is_resumed_in_a_new_one(client: PyFlyTestClient) -> None:
    """AC-237: the step's own checkpoint (10:10 in the criterion) stays, and the end of the session records the step's
    last one, which the step is unverified with and the resume starts from."""
    session = session_of(client)
    run = answer(start(client, session), "startPlaybookRun", 201)
    answer(move(client, run, "frame", "start"), "transitionStep", 200)
    checkpoints = f"/v1/runs/{run['id']}/steps/{step(run, 'frame')['id']}/checkpoints"
    noted = client.post(checkpoints, json={"note": "Validated 3 of 5 tables"}, headers=bearer("ana"))
    own = answer(noted, "postCheckpoint", 201)
    answer(client.post(f"/v1/sessions/{session}:end", json={"reason": "cli"}, headers=bearer("ana")), "endSession", 202)
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    stopped = step(read, "frame")
    assert stopped["state"] == "unverified"
    assert stopped["last_checkpoint"]["cause"] == "session_ended"
    listed = answer(client.get(checkpoints, headers=bearer("ana")), "listStepCheckpoints", 200)["items"]
    # Both carry this slice's frozen clock, so their order here falls to their ids; which one is last does not.
    assert {(found["cause"], found["id"]) for found in listed} == {
        ("resume_note", own["id"]),
        ("session_ended", stopped["last_checkpoint"]["id"]),
    }
    fresh = session_of(client, host="host-2")
    answer(client.post(f"/v1/runs/{run['id']}:carry", json={"session": fresh}, headers=bearer("ana")), "carryRun", 200)
    path = f"/v1/runs/{run['id']}/steps/{stopped['id']}:resume"
    refused = answer(client.post(path, json={"session": fresh}, headers=bearer("ben")), "resumeStep", 404)
    assert refused["slug"] == "not-found"
    resumed = answer(client.post(path, json={"session": fresh}, headers=bearer("ana")), "resumeStep", 200)
    assert resumed["state"] == "running"
    assert resumed["last_checkpoint"]["id"] == stopped["last_checkpoint"]["id"]


def test_only_the_capability_steps_nobody_could_take_are_listed_unassigned(
    world: Slice, client: PyFlyTestClient
) -> None:
    researcher = Agent(
        org_id=ORG,
        id=uuid.uuid4(),
        host_kind="claude-code",
        label="desk research",
        created_at=START,
        member_id=member("ana"),
        capabilities=("research",),
    )
    world.identity.known_agents[(member("ana"), "claude-code", "desk research")] = researcher
    world.identity.member_agents[member("ana")] = [researcher.id]
    run = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    assert run["unassigned_steps"] == ["fact-check", "synthesize"]
    assert step(run, "collect")["assignee"]["agent"]["id"] == encode("agt", researcher.id)


def test_a_skip_moves_the_work_on_as_a_close_does_and_reopens_the_step_it_leads_to(
    client: PyFlyTestClient, world: Slice
) -> None:
    """A data analysis on its second pass (ADR 0034 decision 5): validation ran again, so the preparation is pending
    while the analysis of the first pass is done. Skipping the preparation follows its forward outcome, as closing it
    would: the analysis is pending again, to be redone on the validated data."""
    inputs = {"question": "Which merchants churn after the fee change?", "success_criterion": "Churn by segment"}
    started = client.post(
        "/v1/playbooks/baton/data-analysis:start",
        json={"project": encode("prj", PROJECT), "session": session_of(client), "inputs": inputs},
        headers=bearer("ana"),
    )
    run = answer(started, "startPlaybookRun", 201)
    stored = next(found for found in world.state.runs.values() if encode("run", found.id) == run["id"])
    for found in stored.steps:
        if found.definition_key in ("business-understanding", "data-understanding", "validate", "analysis"):
            found.state, found.outcome = StepState.DONE, "done"
    analysis = next(found.id for found in stored.steps if found.definition_key == "analysis")
    skipped = move(client, run, "preparation", "skip", reason="The dataset is already clean")

    assert answer(skipped, "transitionStep", 200)["state"] == "skipped"
    after = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    assert step(after, "analysis")["state"] == "pending"
    reopened = [
        entry.payload
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == "step.transitioned" and str(entry.subject_id) == str(analysis)
    ]
    assert [(payload["from"], payload["to"]) for payload in reopened] == [("done", "pending")]


def arrange(world: Slice, run: dict[str, Any], **states: tuple[StepState, str | None]) -> None:
    """Put the stored run's steps in the states a scenario starts from (the steps before the one under test)."""
    stored = next(found for found in world.state.runs.values() if encode("run", found.id) == run["id"])
    for found in stored.steps:
        if found.definition_key in states:
            found.state, found.outcome = states[found.definition_key]


def person(world: Slice, name: str) -> str:
    """Another person of Acme, known to the identity slice; answers the member id the API takes."""
    world.identity.names[member(name)] = name.capitalize()
    return encode("mbr", member(name))


def test_a_version_is_approved_only_after_the_editorial_steps_the_run_takes(
    world: Slice, client: PyFlyTestClient
) -> None:
    """AC-412 (D417): approving a version waits for the fact check, the copyedit and the proof, each done or skipped,
    so the version approved is the version published."""
    person(world, "cara")
    lea = person(world, "lea")
    world.projects.maintainers.add(member("lea"))
    inputs = {"document": "EU pricing report", "audience": "EU sales leads", "purpose": "Price the EU launch"}
    started = client.post(
        "/v1/playbooks/baton/document-generation:start",
        json={
            "project": encode("prj", PROJECT),
            "session": session_of(client, "cara"),
            "inputs": inputs,
            "assignments": {"approve": {"member": lea}},
        },
        headers=bearer("cara"),
    )
    run = answer(started, "startPlaybookRun", 201)
    assert step(run, "approve")["assignee"]["member"]["id"] == lea  # the step's assignee is who starts it
    done, approved = (StepState.DONE, "done"), (StepState.DONE, "approved")
    arrange(
        world,
        run,
        outline=done,
        draft=done,
        **{"developmental-review": approved, "fact-check": done, "copyedit": (StepState.RUNNING, None)},
    )

    early = answer(move(client, run, "approve", "start", who="lea"), "transitionStep", 409)
    assert (early["slug"], early["criterion"]) == ("entry-criteria-unmet", {"type": "step_closed", "step": "copyedit"})
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("lea")), "getRun", 200)
    assert step(read, "approve")["state"] == "pending"

    arrange(world, run, copyedit=done)
    waiting = answer(move(client, run, "approve", "start", who="lea"), "transitionStep", 409)
    assert waiting["criterion"] == {"type": "step_closed", "step": "proof"}
    skipped = move(client, run, "proof", "skip", who="cara", reason="one-page note, no print layout")
    assert answer(skipped, "transitionStep", 200)["state"] == "skipped"
    assert answer(move(client, run, "approve", "start", who="lea"), "transitionStep", 200)["state"] == "running"


def test_an_analysis_waits_for_the_data_preparation_its_run_takes(world: Slice, client: PyFlyTestClient) -> None:
    """AC-413 (D419): "analyze" starts only once "prepare the data" is done or skipped, so an analysis never reads
    data still being prepared; a run started with the preparation skipped analyzes once the data is validated."""
    ben = person(world, "ben")

    def churn(who: str, quarter: str, **changes: Any) -> dict[str, Any]:
        body = {
            "project": encode("prj", PROJECT),
            "session": session_of(client, who),
            "inputs": {"question": f"Which merchants churned in {quarter}?", "success_criterion": "Churn by segment"},
            "assignments": {"analysis": {"member": ben}},
            **changes,
        }
        started = client.post("/v1/playbooks/baton/data-analysis:start", json=body, headers=bearer(who))
        return answer(started, "startPlaybookRun", 201)

    done = (StepState.DONE, "done")
    anas = churn("ana", "Q4")
    assert step(anas, "analysis")["assignee"]["member"]["id"] == ben  # the step's assignee is who starts it
    arrange(
        world,
        anas,
        **{"business-understanding": done, "data-understanding": done, "validate": done},
        preparation=(StepState.RUNNING, None),
    )
    refused = answer(move(client, anas, "analysis", "start", who="ben"), "transitionStep", 409)
    assert (refused["slug"], refused["criterion"]) == (
        "entry-criteria-unmet",
        {"type": "step_closed", "step": "preparation"},
    )

    bens = churn("ben", "Q3", skip=["preparation"], reason="The Q3 extract is already clean")
    assert step(bens, "preparation")["state"] == "skipped"
    arrange(world, bens, **{"business-understanding": done, "data-understanding": done})
    early = answer(move(client, bens, "analysis", "start", who="ben"), "transitionStep", 409)
    assert early["criterion"] == {"type": "step_closed", "step": "validate", "outcome": "done"}
    arrange(world, bens, validate=done)
    assert answer(move(client, bens, "analysis", "start", who="ben"), "transitionStep", 200)["state"] == "running"


def test_market_research_collects_and_extracts_only_after_the_optional_steps_its_run_takes(
    world: Slice, client: PyFlyTestClient
) -> None:
    """AC-422 (D424, OQ-143): "collect sources" waits for "plan the sources" and "extract findings with citations" for
    "screen sources", each done or skipped; a run started with both skipped moves on as soon as the step before each
    closes. Ana's run is the one for "EU pricing study", Ben's the one for "EU payout fees" (this slice creates no
    items, and the criteria read only the run's steps). Ana's research agent works through her device, as hosts do."""
    done = (StepState.DONE, "done")
    anas = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    arrange(world, anas, frame=done, **{"plan-sources": (StepState.RUNNING, None)})

    refused = answer(move(client, anas, "collect", "start"), "transitionStep", 409)
    assert (refused["slug"], refused["criterion"]) == (
        "entry-criteria-unmet",
        {"type": "step_closed", "step": "plan-sources"},
    )
    read = answer(client.get(f"/v1/runs/{anas['id']}", headers=bearer("ana")), "getRun", 200)
    assert step(read, "collect")["state"] == "pending"
    arrange(world, anas, **{"plan-sources": done})
    assert answer(move(client, anas, "collect", "start"), "transitionStep", 200)["state"] == "running"

    arrange(world, anas, collect=done, screen=(StepState.RUNNING, None))
    screening = answer(move(client, anas, "extract", "start"), "transitionStep", 409)
    assert (screening["slug"], screening["criterion"]) == (
        "entry-criteria-unmet",
        {"type": "step_closed", "step": "screen"},
    )

    person(world, "ben")
    bens = answer(
        client.post(
            "/v1/playbooks/baton/market-research:start",
            json={
                "project": encode("prj", PROJECT),
                "session": session_of(client, "ben"),
                "inputs": {"question": "What do EU payout fees cost a small merchant?"},
                "skip": ["plan-sources", "screen"],
                "reason": "One market, one source list",
            },
            headers=bearer("ben"),
        ),
        "startPlaybookRun",
        201,
    )
    assert (step(bens, "plan-sources")["state"], step(bens, "screen")["state"]) == ("skipped", "skipped")
    arrange(world, bens, frame=done)
    assert answer(move(client, bens, "collect", "start", who="ben"), "transitionStep", 200)["state"] == "running"
    arrange(world, bens, collect=done)
    assert answer(move(client, bens, "extract", "start", who="ben"), "transitionStep", 200)["state"] == "running"


def test_extracting_from_named_sources_answers_one_instance_per_source(world: Slice, client: PyFlyTestClient) -> None:
    """D761: "extract findings with citations" runs once per source; the start names the sources, and every other
    move that names parts answers 422 at /parts."""
    done = (StepState.DONE, "done")
    run = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    arrange(world, run, frame=done, collect=done, **{"plan-sources": done, "screen": done})

    first = answer(
        move(client, run, "extract", "start", parts=["Pricing pages", "Merchant forums"]), "transitionStep", 200
    )

    assert (first["instance"], first["part"], first["state"]) == (1, "Pricing pages", "running")
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    extracts = [found for found in read["steps"] if found["definition_key"] == "extract"]
    assert [(found["instance"], found["part"], found["state"]) for found in extracts] == [
        (1, "Pricing pages", "running"),
        (2, "Merchant forums", "pending"),
    ]
    assert all(found["part"] is None for found in read["steps"] if found["definition_key"] != "extract")
    closing = move(client, run, "extract", "close", glyph="✓", text="Six findings", parts=["Pricing pages"])
    assert [error["pointer"] for error in answer(closing, "transitionStep", 422)["errors"]] == ["/parts"]


def test_a_skipped_step_answers_its_reason_with_its_author(client: PyFlyTestClient) -> None:
    """R28.3: a step skipped at the start says why and who skipped it; reopened, it no longer does."""
    reason = "The corpus EU fee benchmarks was planned before the run."
    run = answer(start(client, session_of(client), skip=["plan-sources"], reason=reason), "startPlaybookRun", 201)
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    skipped = step(read, "plan-sources")["skip_reason"]
    assert (skipped["text"], skipped["author"]["id"]) == (reason, encode("mbr", member("ana")))
    assert skipped["framed"].startswith("[baton: text by Ana,")
    assert [found["skip_reason"] for found in read["steps"] if found["definition_key"] != "plan-sources"] == [None] * 7

    answer(move(client, run, "frame", "start"), "transitionStep", 200)
    reopened = move(client, run, "plan-sources", "reopen", reason="The benchmarks need a second source list")
    assert answer(reopened, "transitionStep", 200)["skip_reason"] is None


def test_a_step_the_run_never_reached_says_so_without_an_author(world: Slice, client: PyFlyTestClient) -> None:
    """A document whose review approved it at once never needed its revision: once it is published the run follows
    end, and the revision is skipped in baton's own words, with no author."""
    inputs = {"document": "EU pricing report", "audience": "EU sales leads", "purpose": "Price the EU launch"}
    started = client.post(
        "/v1/playbooks/baton/document-generation:start",
        json={"project": encode("prj", PROJECT), "session": session_of(client), "inputs": inputs},
        headers=bearer("ana"),
    )
    run = answer(started, "startPlaybookRun", 201)
    done = (StepState.DONE, "done")
    arrange(
        world,
        run,
        outline=done,
        draft=done,
        **{"developmental-review": (StepState.DONE, "approved"), "fact-check": done, "copyedit": done, "proof": done},
        approve=(StepState.DONE, "approved"),
    )
    publish = step(run, "publish")
    version = EvidenceResult(uuid.uuid4(), "document_version", "recorded")
    world.approvals.evidence[decode_step(publish)] = StepEvidence(results=(version,))
    answer(move(client, run, "publish", "start"), "transitionStep", 200)
    answer(move(client, run, "publish", "close", glyph="✓", text="Published to the sales wiki"), "transitionStep", 200)

    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    assert read["state"] == "done"
    revise = step(read, "revise")
    assert revise["state"] == "skipped"
    assert (revise["skip_reason"]["text"], revise["skip_reason"]["author"]) == (
        "Not reached: the run followed its end.",
        None,
    )
    assert revise["skip_reason"]["framed"].startswith("[baton: text by baton,")


def deliverable_review(world: Slice, client: PyFlyTestClient) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Ana's market study for a deliverable, whose template asks a maintainer's approval beside the requester's
    (D848), with its review closed against a peer-reviewed report and waiting for them; answers the run, its review
    and the review's approveStep path."""
    world.items.add(DELIVERABLE, PROJECT, template="baton:item-type/deliverable@1")
    run = answer(start(client, session_of(client), item=DELIVERABLE), "startPlaybookRun", 201)
    review = step(run, "review")
    done = (StepState.DONE, "done")
    earlier = ("frame", "plan-sources", "collect", "screen", "extract", "fact-check", "synthesize")
    arrange(world, run, **dict.fromkeys(earlier, done))
    report = EvidenceResult(uuid.uuid4(), "report", "recorded")
    checked = EvidenceCheck(uuid.uuid4(), "peer_review", report.id, passed=True, independent=True)
    world.approvals.evidence[decode_step(review)] = StepEvidence(results=(report,), checks=(checked,))
    answer(move(client, run, "review", "start"), "transitionStep", 200)
    held = answer(move(client, run, "review", "close", glyph="✓", text="Read against the brief"), "transitionStep", 200)
    assert held["state"] == "running"
    return run, review, f"/v1/runs/{run['id']}/steps/{review['id']}:approve"


def test_a_contributor_who_holds_no_role_the_review_needs_is_refused_and_nothing_is_recorded(
    world: Slice, client: PyFlyTestClient
) -> None:
    """D858: Ben contributes to the project, but the review of Ana's study waits for the requester's approval and a
    maintainer's, and he is neither. approveStep answers 403 naming what the review still needs; the ledger records
    nothing and the review still waits."""
    person(world, "ben")
    run, review, approve = deliverable_review(world, client)
    refused = answer(client.post(approve, json={"reason": "reads well"}, headers=bearer("ben")), "approveStep", 403)
    assert (refused["slug"], refused["missing"]) == (
        "forbidden",
        ["1 approval by requester", "1 approval by maintainer"],
    )
    assert world.approvals.answered.get(decode_step(review), []) == []
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    assert step(read, "review")["state"] == "running"


def test_a_maintainer_whose_approval_ends_the_run_is_named_as_who_ended_it(
    world: Slice, client: PyFlyTestClient
) -> None:
    """R28.4 (D432): Lea maintains the project but neither owns Ana's market study nor holds its review. Ana
    approves first, as the requester, then Lea's approval as the maintainer of the review, the step whose outcome
    follows end, ends the run done, and the run names her as who ended it."""
    lea = person(world, "lea")
    world.projects.maintainers.add(member("lea"))
    run, review, approve = deliverable_review(world, client)
    assert run["owner"]["id"] != lea
    assert (
        review["assignee"] is None or review["assignee"]["member"] is None or review["assignee"]["member"]["id"] != lea
    )
    answer(client.post(approve, json={"reason": "answers my question"}, headers=bearer("ana")), "approveStep", 201)
    waiting = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    assert (waiting["state"], step(waiting, "review")["state"]) == ("running", "running")

    answer(client.post(approve, json={"reason": "answers the question"}, headers=bearer("lea")), "approveStep", 201)

    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    assert (read["state"], read["end_reason"]) == ("done", None)
    assert (read["ended_by"]["id"], read["ended_by"]["display_name"]) == (lea, "Lea")


def test_a_reopened_step_answers_when_it_started_again_and_no_longer_when_it_closed(
    world: Slice, client: PyFlyTestClient
) -> None:
    """A step's ``started_at`` is its last start, reopen or resume ("Since 10:05"), and ``ended_at`` when it closed;
    reopened, it runs since the reopen and has not closed."""
    run = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    assert (step(run, "frame")["started_at"], step(run, "frame")["ended_at"]) == (None, None)
    started = answer(move(client, run, "frame", "start"), "transitionStep", 200)
    assert (started["started_at"], started["ended_at"]) == (format_time(START), None)
    closed_at = world.clock.advance(minutes=40)
    skipped = answer(
        move(client, run, "frame", "skip", reason="The question is framed in the brief"), "transitionStep", 200
    )
    assert (skipped["started_at"], skipped["ended_at"]) == (format_time(START), format_time(closed_at))
    reopened_at = world.clock.advance(minutes=5)
    reopened = answer(move(client, run, "frame", "reopen", reason="The brief leaves out the EU"), "transitionStep", 200)
    assert (reopened["started_at"], reopened["ended_at"]) == (format_time(reopened_at), None)


def test_each_outcome_names_the_step_it_leads_to_and_an_end_names_none(client: PyFlyTestClient) -> None:
    """R49.2: a step's ``transitions`` name the run's step each outcome leads to, in the playbook's order: past a
    step the run skipped, a change request back to an earlier step, the approval of the review to the run's end
    (``to`` null); a step with no playbook definition has none."""
    planned = "The corpus EU fee benchmarks was planned before the run."
    run = answer(start(client, session_of(client), skip=["plan-sources"], reason=planned), "startPlaybookRun", 201)
    fact_check, synthesize = step(run, "fact-check"), step(run, "synthesize")
    extract, collect = step(run, "extract"), step(run, "collect")
    assert step(run, "frame")["transitions"] == [
        {"outcome": "done", "to": {"number": collect["number"], "name": collect["name"]}}
    ]
    assert fact_check["transitions"] == [
        {"outcome": "done", "to": {"number": synthesize["number"], "name": synthesize["name"]}},
        {"outcome": "changes_requested", "to": {"number": extract["number"], "name": extract["name"]}},
    ]
    assert step(run, "review")["transitions"] == [
        {"outcome": "approved", "to": None},
        {"outcome": "changes_requested", "to": {"number": synthesize["number"], "name": synthesize["name"]}},
    ]
    plain = {
        "goal": "Pricing notes",
        "mode": "auto",
        "session": session_of(client, host="second"),
        "steps": [{"name": "notes"}],
    }
    (only,) = answer(client.post("/v1/runs", json=plain, headers=bearer("ana")), "startRun", 201)["steps"]
    assert only["transitions"] == []


def test_the_runs_of_an_item_list_alone_and_an_unknown_or_hidden_item_lists_none(
    world: Slice, client: PyFlyTestClient
) -> None:
    """``listRuns?item=``: the item's page reads its runs without the project's (their order is the repository's,
    newest first); an unknown item and an item whose runs the reader may not see give the same empty page (R1.5)."""
    study, other = "RS-ihu5cyodam75", "RS-ihu5cyodam76"
    world.items.add(study, PROJECT)
    world.items.add(other, PROJECT)
    first = answer(start(client, session_of(client), item=study), "startPlaybookRun", 201)
    world.clock.advance(minutes=30)
    answer(start(client, session_of(client, host="second"), item=other), "startPlaybookRun", 201)
    world.clock.advance(minutes=30)
    again = answer(start(client, session_of(client, host="third"), item=study), "startPlaybookRun", 201)

    listed = answer(client.get(f"/v1/runs?item={study}", headers=bearer("ana")), "listRuns", 200)
    assert sorted((found["id"], found["item"]) for found in listed["items"]) == sorted(
        [(again["id"], study), (first["id"], study)]
    )
    unknown = answer(client.get("/v1/runs?item=RS-ihu5cyodam77", headers=bearer("ana")), "listRuns", 200)
    world.projects.outsiders.add(member("ben"))
    hidden = answer(client.get(f"/v1/runs?item={study}", headers=bearer("ben")), "listRuns", 200)
    assert unknown == hidden == {"items": [], "next_cursor": None}


def test_a_run_on_a_withdrawn_version_names_the_version_that_fixes_it(world: Slice, client: PyFlyTestClient) -> None:
    """The run keeps its pinned version and says which version fixes it once that version is withdrawn, in getRun
    and listRuns alike (R49.2, AC-281); before the withdrawal it names none."""
    pinned, fix = "baton:playbook/market-research@1", "baton:playbook/market-research@2"
    run = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    world.playbooks.withdraw(pinned, fixed_by=fix)
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    listed = answer(client.get("/v1/runs", headers=bearer("ana")), "listRuns", 200)
    assert run.get("playbook_withdrawn_by", "absent") is None
    assert (read["playbook"], read.get("playbook_withdrawn_by")) == (pinned, fix)
    assert [found.get("playbook_withdrawn_by") for found in listed["items"]] == [fix]


def decode_step(found: dict[str, Any]) -> uuid.UUID:
    return decode(found["id"], "stp")


def test_a_new_organization_has_the_built_in_types_and_the_six_playbooks(web: Web) -> None:
    """AC-242 (D416): the 11 item types of R41.3, each with its default template, and 6 playbooks at a published
    version: the 5 of R45.3 and the single-step procedure of R49.5, each with the steps its contract ships."""
    types = answer(web.client.get("/v1/item-types", headers=bearer("may")), "listItemTypes", 200)
    assert sorted((found["key"], found["template"], found["built_in"]) for found in types) == [
        (key, f"baton:item-type/{key}@1", True)
        for key in (
            "analysis",
            "bug",
            "data",
            "decision",
            "deliverable",
            "document",
            "feature",
            "research",
            "review",
            "spike",
            "task",
        )
    ]
    page = answer(web.client.get("/v1/playbooks?limit=50", headers=bearer("may")), "listPlaybooks", 200)
    assert sorted((found["ref"], found["version"], found["steps"]) for found in page["items"]) == [
        ("baton:playbook/code-change@1", 1, 5),
        ("baton:playbook/data-analysis@1", 1, 8),
        ("baton:playbook/document-analysis@1", 1, 6),
        ("baton:playbook/document-generation@1", 1, 9),
        ("baton:playbook/market-research@1", 1, 8),
        ("baton:playbook/single-step@1", 1, 1),
    ]


def test_a_taken_step_of_a_run_that_serves_an_item_names_the_item(world: Slice, client: PyFlyTestClient) -> None:
    """takeStep answers the step as its work unit, with the item the run serves, so the person who took it sees what
    the work is for (R57.15)."""
    study = "RS-ihu5cyodam75"
    item_id = world.items.add(study, PROJECT)
    world.items.served[item_id] = RunItem(study, "EU pricing study", dt.date(2027, 1, 15), False)
    run = answer(start(client, session_of(client), item=study), "startPlaybookRun", 201)

    path = f"/v1/runs/{run['id']}/steps/{step(run, 'plan-sources')['id']}:take"
    taken = answer(client.post(path, headers=bearer("ben")), "takeStep", 200)

    assert taken["outcome"] == "taken"
    assert (taken["unit"]["item"], taken["unit"]["due_date"]) == (
        {"id": study, "title": "EU pricing study"},
        "2027-01-15",
    )


def test_a_playbook_start_answers_the_calibration_of_its_kind_of_work(client: PyFlyTestClient, world: Slice) -> None:
    """R28.9: a playbook run starts with the median ratio of the last complete block of 20 finished runs of its
    playbook's kind of work; a playbook run has no estimate, so it suggests none. Reads of the run leave it out."""
    people = [uuid.UUID(int=n) for n in (1, 2, 3)]
    world.state.calibration_rows = [(120, 120 * (1.0 + n % 2 / 2), people[n % 3]) for n in range(20)]
    run = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    assert run.get("calibration") == {
        "project": encode("prj", PROJECT),
        "kind_of_work": run["kind_of_work"],
        "runs_counted": 20,
        "median_ratio": 1.25,
        "suggested_minutes": None,
    }
    assert "calibration" not in answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
