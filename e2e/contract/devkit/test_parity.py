"""devkit's backend contract: one test per row of ADR 0015's parity table, against a real server and PostgreSQL 17.

devkit has no endpoint of its own (ADR 0015 decision 9): each of its operations is one or more operations of the public
``/v1`` API. Each test below drives one row the way devkit does, with the device token of the CLI, and reads the
effect back through the API; the harness checks every answer against ``contracts/openapi.yaml``. The operations a
token an agent holds may never make (approving a plan, changing a project) are made by the person in the console, as
devkit sends the developer there.

Everything is written in a project of its own, so the shared world's scenarios meet none of it; the claims and
sessions end with the seats' devices.
"""

from __future__ import annotations

import ast
import datetime as dt
import hashlib
import re
import uuid
from pathlib import Path
from typing import Any

import pytest

from e2e.contract.devkit.support import every
from e2e.harness.api import Api
from e2e.harness.contract import Contract
from e2e.harness.paths import REPO_ROOT
from e2e.harness.sse import EventStream
from e2e.harness.world import Acme, Project, Seat

PARITY_TABLE = REPO_ROOT / "docs" / "adr" / "0015-devkit-importer-and-backend-contract.md"
_OPERATION_ID = re.compile(r"`([a-z]+[A-Z][A-Za-z]*)`")
STREAM_TEST = "test_dev_watch_waits_on_the_live_stream"


@pytest.fixture(scope="module")
def parity(acme: Acme) -> Project:
    """A project of the Payments team for this suite alone, led by Lea, with Ana and Ben as its contributors."""
    return own_project(acme, "devkit-parity", "devkit parity")


def own_project(acme: Acme, prefix: str, name: str) -> Project:
    """A new project of the Payments team, made for this suite, so nothing it writes reaches a shared project."""
    lead = acme.members["lea"].api
    key = f"acme/{prefix}-{uuid.uuid4().hex[:6]}"
    project = lead.call("createProject", body={"key": key, "name": name, "team": acme.team_id}).expect(201).json()
    return Project(key, str(project["id"]), "")


def start_session(seat: Seat, project: Project) -> str:
    """A devkit session in ``project``, as ``dev`` starts it at the session start hook."""
    body = {"host_kind": "claude-code", "host_session_id": f"{seat.device.name}-{uuid.uuid4()}", "project": project.id}
    return str(seat.api.call("startSession", body={**body, "hooks": "active"}).expect(201).json()["session"]["id"])


@pytest.fixture
def session(ana: Seat, parity: Project) -> str:
    """Ana's devkit session in the parity project."""
    return start_session(ana, parity)


def new_item(api: Api, project: Project, title: str, **fields: Any) -> dict[str, Any]:
    body = {"project": project.id, "type": "task", "title": title, **fields}
    return api.call("createItem", body=body).expect(201).json()


def get_item(api: Api, item: dict[str, Any]) -> dict[str, Any]:
    return api.call("getItem", path={"itemId": str(item["id"])}).expect(200).json()


def transition(api: Api, item: dict[str, Any], event: str, **fields: Any) -> dict[str, Any]:
    body = {"event": event, "base_version": item["version"], **fields}
    return api.call("transitionItem", path={"itemId": str(item["id"])}, body=body).expect(200).json()


def parity_rows() -> list[tuple[str, list[str]]]:
    """The parity table's rows: the devkit operation, and the operation ids of the API it maps to."""
    text = PARITY_TABLE.read_text(encoding="utf-8")
    table = text.split("### devkit parity table", 1)[1].split("\n## ", 1)[0]
    rows = []
    for line in table.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[0] and not set(cells[0]) <= {"-", " "} and cells[0] != "devkit operation":
            rows.append((cells[0], _OPERATION_ID.findall(cells[1])))
    return rows


def called_by_each_test(path: Path) -> dict[str, set[str]]:
    """Each test function of ``path`` with the contract's operation ids it names, itself or through the file's
    helpers and fixtures it uses."""
    operations = set(Contract.load().operations)
    functions = {
        node.name: node
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }

    def reached(name: str, seen: set[str]) -> set[str]:
        if name in seen or name not in functions:
            return set()
        seen.add(name)
        function = functions[name]
        found = {
            node.value
            for node in ast.walk(function)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in operations
        }
        used = {node.id for node in ast.walk(function) if isinstance(node, ast.Name)}
        used |= {argument.arg for argument in function.args.args}  # the fixtures it takes
        for callee in used:
            found |= reached(callee, seen)
        return found

    return {name: reached(name, set()) for name in functions if name.startswith("test_")}


@pytest.mark.criteria("AC-155")
def test_every_operation_of_the_parity_table_has_a_test_here() -> None:
    rows = parity_rows()
    assert len(rows) == 25, rows  # the table of ADR 0015; a row added there needs its test here
    called = called_by_each_test(Path(__file__))
    # The live stream is read with the harness's EventStream, not with ``call``.
    by_test = set().union(*called.values()) | ({"streamEvents"} if STREAM_TEST in called else set())
    assert sorted({operation for _, operations in rows for operation in operations} - by_test) == []


@pytest.mark.criteria("AC-155")
def test_dev_task_add_creates_a_backlog_item(ana: Seat, parity: Project) -> None:
    created = new_item(ana.api, parity, "Refund export by the order id", state="backlog", bucket="now", priority="high")
    read = get_item(ana.api, created)
    assert (read["title"], read["type"], read["state"], read["bucket"], read["priority"]) == (
        "Refund export by the order id",
        "task",
        "backlog",
        "now",
        "high",
    )
    assert read["project"]["id"] == parity.id


@pytest.mark.criteria("AC-155")
def test_dev_task_start_takes_the_lock_linked_to_the_branch(ana: Seat, parity: Project, session: str) -> None:
    item = new_item(ana.api, parity, "Retry the payout webhook", state="ready")
    started = transition(ana.api, item, "start", branch="feat/payout-retry", session=session)
    read = get_item(ana.api, started)
    assert read["state"] == "in_progress"
    assert read["lock"] is not None
    assert (read["lock"]["linked_branch"], read["lock"]["holder"]["id"]) == ("feat/payout-retry", ana.device.owner.id)


@pytest.mark.criteria("AC-155")
def test_dev_task_release_gives_the_lock_back(ana: Seat, parity: Project, session: str) -> None:
    item = new_item(ana.api, parity, "Cache the fee table", state="ready")
    started = transition(ana.api, item, "start", branch="feat/fee-cache", session=session)
    released = transition(ana.api, started, "release", reason="handing it to the morning shift")
    read = get_item(ana.api, released)
    assert read["lock"] is None
    assert read["state"] == "ready"


@pytest.mark.criteria("AC-155")
def test_dev_task_done_block_unblock_cancel_reopen_move_and_edit(ana: Seat, parity: Project, session: str) -> None:
    item = new_item(ana.api, parity, "Sort the payout list", state="ready")
    blocked = transition(ana.api, item, "block", reason="waits for the bank's file format")
    assert get_item(ana.api, blocked)["state"] == "blocked"
    unblocked = transition(ana.api, blocked, "unblock", reason="the format arrived")
    assert get_item(ana.api, unblocked)["state"] == "ready"
    moved = (
        ana.api.call(
            "updateItem",
            path={"itemId": str(item["id"])},
            body={
                "bucket": "later",
                "title": "Sort the payout list by date",
                "base_version": unblocked["version"],
                "reason": "dev task move and edit",
            },
        )
        .expect(200)
        .json()
    )
    edited = get_item(ana.api, moved)
    assert (edited["bucket"], edited["title"]) == ("later", "Sort the payout list by date")
    started = transition(ana.api, edited, "start", branch="feat/payout-sort", session=session)
    done = transition(ana.api, started, "done", reason="sorted by the value date")
    assert get_item(ana.api, done)["state"] == "done"
    reopened = transition(ana.api, done, "reopen", reason="the bank sorts by booking date")
    assert get_item(ana.api, reopened)["state"] != "done"
    canceled = transition(ana.api, get_item(ana.api, reopened), "cancel", reason="the bank sorts the file itself")
    assert get_item(ana.api, canceled)["state"] == "canceled"


@pytest.mark.criteria("AC-155")
def test_dev_task_delegate_gives_the_item_to_a_teammate(acme: Acme, ana: Seat, parity: Project) -> None:
    owner = ana.device.owner.id
    item = new_item(ana.api, parity, "Review the chargeback rules", state="ready", assignee_member=owner)
    ben = acme.members["ben"]
    body = {"to": ben.id, "reason": "Ben wrote the chargeback rules", "base_version": item["version"]}
    path = {"itemId": str(item["id"])}
    # Giving work to someone else is the person's: the CLI asks Ana to confirm it in the console, then sends it again.
    asked = ana.api.call("delegateItem", path=path, body=body)
    assert (asked.status, asked.problem) == (403, "person-confirmation-required")
    confirmation = str(asked.json()["confirmation"]["id"])
    approved = acme.members["ana"].api.call("approvePersonConfirmation", path={"confirmationId": confirmation})
    assert approved.expect(200).json()["state"] == "approved"
    headers = {"X-Baton-Confirmation": confirmation}
    ana.api.call("delegateItem", path=path, body=body, headers=headers).expect(200)
    read = get_item(ana.api, item)
    assert read["assignee"] is not None
    assert read["assignee"]["member"]["id"] == ben.id


@pytest.mark.criteria("AC-155")
def test_dev_task_reconcile_lists_and_applies_the_fixes(ana: Seat, parity: Project, session: str) -> None:
    first = new_item(ana.api, parity, "Rename the ledger export")
    second = new_item(ana.api, parity, "Rename the ledger export")
    item = new_item(ana.api, parity, "Archive the refund files", state="ready")
    started = transition(ana.api, item, "start", branch="feat/refund-archive", session=session)
    lock = ana.api.call("getClaim", path={"claimId": started["lock"]["claim"]}).expect(200).json()
    body = {"fencing_token": lock["fencing_token"]}
    ana.api.call("releaseClaim", path={"claimId": str(lock["id"])}, body=body).expect(200)
    report = ana.api.call("getReconcileReport", path={"projectId": parity.id}).expect(200).json()
    assert any({first["id"], second["id"]} <= set(group) for group in report["duplicates"]), report["duplicates"]
    assert report["in_progress_without_lock"] == [item["id"]]
    applied = (
        ana.api.call(
            "applyReconcile",
            path={"projectId": parity.id},
            body={"fix_locks": True, "close_merged": True, "reason": "dev task reconcile --apply"},
        )
        .expect(200)
        .json()
    )
    assert applied["in_progress_without_lock"] == []
    assert get_item(ana.api, item)["state"] != "in_progress"


@pytest.mark.criteria("AC-155")
def test_dev_task_show_reads_the_item_and_its_history(ana: Seat, parity: Project) -> None:
    item = new_item(ana.api, parity, "Round refunds to the cent", state="ready")
    transition(ana.api, item, "block", reason="waits for finance's rounding rule")
    read = get_item(ana.api, item)
    assert read["state"] == "blocked"
    history = every(ana.api, "listItemChangelog", path={"itemId": str(item["id"])})
    assert len(history) >= 2, history  # the creation, then the block
    assert any("waits for finance's rounding rule" in str(entry) for entry in history), history


@pytest.mark.criteria("AC-155")
def test_dev_pr_merge_closes_the_branchs_items(ana: Seat, parity: Project, session: str) -> None:
    branch = f"feat/merge-{uuid.uuid4().hex[:6]}"
    item = transition(
        ana.api,
        new_item(ana.api, parity, "Show the refund reason", state="ready"),
        "start",
        branch=branch,
        session=session,
    )
    body = {"project": parity.id, "branch": branch, "into": "main", "merge_commit": "c3d4e5f" + "0" * 33}
    merged = ana.api.call("reportMerge", body=body).expect(200).json()
    assert merged["items_closed"] == [item["id"]]
    assert get_item(ana.api, item)["state"] == "done"


@pytest.mark.criteria("AC-155")
def test_dev_plan_new_revise_approve_supersede_and_the_drift_check(acme: Acme, ana: Seat, parity: Project) -> None:
    body = "# Refund export\n\nExport refunds by the order id.\n"
    plan = (
        ana.api.call("createPlan", body={"kind": "plan", "project": parity.id, "title": "Refund export", "body": body})
        .expect(201)
        .json()
    )
    assert (plan["state"], plan["version"]) == ("draft", 1)
    revised_body = body + "\nOne file per day.\n"
    revised = (
        ana.api.call(
            "revisePlan",
            path={"planId": str(plan["id"])},
            body={"body": revised_body, "reason": "one file per day", "base_version": plan["version"]},
        )
        .expect(201)
        .json()
    )
    assert revised["version"] == 2
    drift = ana.api.call("verifyPlanBody", path={"planId": str(plan["id"])}, body={"sha256": sha256(revised_body)})
    assert drift.expect(200).json()["matches"] is True
    edited = ana.api.call("verifyPlanBody", path={"planId": str(plan["id"])}, body={"sha256": sha256(body)})
    assert edited.expect(200).json()["matches"] is False
    # Approving is the person's: a reviewer who is not the last reviser's member, in the console.
    approved = (
        acme.members["lea"]
        .api.call("approvePlan", path={"planId": str(plan["id"])}, body={"version": 2, "reason": "reviewed"})
        .expect(200)
        .json()
    )
    assert (approved["state"], approved["approved_version"]) == ("approved", 2)
    successor = (
        ana.api.call(
            "createPlan", body={"kind": "plan", "project": parity.id, "title": "Refund export v2", "body": body}
        )
        .expect(201)
        .json()
    )
    superseded = (
        acme.members["lea"]
        .api.call(
            "supersedePlan",
            path={"planId": str(plan["id"])},
            body={"by": str(successor["id"]), "reason": "the export moves to the ledger"},
        )
        .expect(200)
        .json()
    )
    assert (superseded["state"], superseded["superseded_by"]) == ("superseded", successor["id"])


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.mark.criteria("AC-155")
def test_dev_note_set_and_the_handoff_note_sections(acme: Acme, ana: Seat, parity: Project) -> None:
    lea = acme.members["lea"].api
    current = lea.call("getProject", path={"projectId": parity.id}).expect(200)
    changed = (
        lea.call(
            "updateProject",
            path={"projectId": parity.id},
            body={"priority": "high", "milestone": "Refund export", "reason": "dev note set priority=high"},
            if_match=current.headers.get("etag"),
        )
        .expect(200)
        .json()
    )
    assert (changed["priority"], changed["milestone"]) == ("high", "Refund export")
    section = (
        ana.api.call(
            "updateNoteSection",
            path={"projectId": parity.id, "section": "current_state"},
            body={"text": "- Export refunds by the order id.", "reason": "dev handoff"},
        )
        .expect(200)
        .json()
    )
    assert (section["section"], section["text"]["text"]) == ("current_state", "- Export refunds by the order id.")


@pytest.mark.criteria("AC-155")
def test_dev_handoff_log_writes_a_session_line(ana: Seat, parity: Project) -> None:
    line = (
        ana.api.call(
            "writeSessionLogLine",
            body={"project": parity.id, "outcome": "Refund export drafted; tests next", "branch": "feat/refunds"},
        )
        .expect(201)
        .json()
    )
    assert (line["project"], line["outcome"]["text"], line["branch"]) == (
        parity.id,
        "Refund export drafted; tests next",
        "feat/refunds",
    )


@pytest.mark.criteria("AC-155")
def test_a_session_starts_beats_shows_in_presence_and_ends(acme: Acme, ana: Seat, parity: Project) -> None:
    session = start_session(ana, parity)
    ana.api.call("heartbeatSession", path={"sessionId": session}, body={"activity": True}).expect(200)
    presence = ana.api.call("getPresence", query={"project": parity.id}).expect(200).json()
    assert session in str(presence["devices"])
    ana.api.call("endSession", path={"sessionId": session}, body={"reason": "host_end"}).expect(202)
    listed = acme.members["ana"].api.call("listSessions", query={"device": ana.device.login.device_id}).expect(200)
    assert {one["id"]: one["state"] for one in listed.json()["items"]}[session] == "ended"


@pytest.mark.criteria("AC-155")
def test_the_status_block_is_posted_as_the_projects_latest(
    acme: Acme, ana: Seat, parity: Project, session: str
) -> None:
    text = "**[Firefly> DevKit]** payments · `feat/refunds` · refund export\n- **Done:** drafted the export."
    posted = ana.api.call("postStatusBlock", path={"sessionId": session}, body={"text": text}).expect(201).json()
    assert (posted["session"], posted["text"]["text"]) == (session, text)
    # dev status and dev overview read it as the project's latest status block.
    overview = ana.api.call("reportOverview").expect(200).json()
    latest = [one["latest_status"] for one in overview["projects"] if one["project"]["id"] == parity.id]
    assert len(latest) == 1, latest
    assert latest[0] is not None
    assert (latest[0]["id"], latest[0]["text"]["text"]) == (posted["id"], text)


@pytest.mark.criteria("AC-155")
def test_dev_progress_starts_steps_notes_assigns_and_ends_a_run(
    acme: Acme, ana: Seat, parity: Project, session: str
) -> None:
    run = (
        ana.api.call(
            "startRun",
            body={
                "goal": "Refund export",
                "session": session,
                "project": parity.id,
                "estimate_minutes": 40,
                "steps": [{"name": "the export", "estimate_minutes": 30}],
            },
        )
        .expect(201)
        .json()
    )
    run_id = str(run["id"])
    added = (
        ana.api.call(
            "addSteps", path={"runId": run_id}, body={"steps": [{"name": "the review", "estimate_minutes": 10}]}
        )
        .expect(201)
        .body
    )
    assert [step["name"] for step in added] == ["the review"]
    review = added[-1]
    first = run["steps"][0]
    started = step_transition(ana.api, run_id, first, "start")
    ana.api.call("postRunNote", path={"runId": run_id}, body={"text": "export drafted", "next": "tests"}).expect(204)
    renamed = (
        ana.api.call(
            "updateStep",
            path={"runId": run_id, "stepId": str(review["id"])},
            body={"name": "the code review", "base_version": review["version"], "why": "dev progress add, renamed"},
        )
        .expect(200)
        .json()
    )
    assert renamed["name"] == "the code review"
    closed = step_transition(ana.api, run_id, started, "close", glyph="✓", text="export written, 12 tests pass")
    assert closed["state"] == "done"
    skipped = step_transition(ana.api, run_id, renamed, "skip", reason="reviewed in the pull request")
    assert skipped["state"] == "skipped"
    current = ana.api.call("getRun", path={"runId": run_id}).expect(200).json()
    ended = (
        ana.api.call(
            "endRun", path={"runId": run_id}, body={"reason": "export done", "base_version": current["version"]}
        )
        .expect(200)
        .json()
    )
    assert ended["state"] in {"done", "ended"}
    assert ended["ended_at"] is not None


def step_transition(api: Api, run_id: str, step: dict[str, Any], event: str, **fields: Any) -> dict[str, Any]:
    body = {"event": event, "base_version": step["version"], **fields}
    path = {"runId": run_id, "stepId": str(step["id"])}
    return api.call("transitionStep", path=path, body=body).expect(200).json()


@pytest.mark.criteria("AC-155")
def test_a_crew_lane_starts_and_ends(acme: Acme, ana: Seat, session: str) -> None:
    lane = (
        ana.api.call(
            "startLane",
            path={"sessionId": session},
            body={"label": "QA engineer (Mouse)", "agent_type": "devkit:mouse", "scope_patterns": ["tests/**"]},
        )
        .expect(201)
        .json()
    )
    assert (lane["label"], lane["ended_at"]) == ("QA engineer (Mouse)", None)
    ended = (
        ana.api.call("endLane", path={"sessionId": session, "laneId": str(lane["id"])}, body={"outcome": "done"})
        .expect(200)
        .json()
    )
    assert ended["outcome"] == "done"
    assert ended["ended_at"] is not None


@pytest.mark.criteria("AC-155")
def test_dev_crew_ask_answer_decide_withdraw_and_messages(acme: Acme, ana: Seat, parity: Project, session: str) -> None:
    run = (
        ana.api.call("startRun", body={"goal": "Fee caps", "session": session, "project": parity.id}).expect(201).json()
    )
    run_id = str(run["id"])
    try:
        options = [{"letter": "A", "text": "cap per card"}, {"letter": "B", "text": "cap per merchant"}]
        asked = (
            ana.api.call(
                "createDecision",
                body={
                    "run": run_id,
                    "question": "Where does the cap apply?",
                    "options": options,
                    "recommended": "A",
                    "mode": "guided",
                },
            )
            .expect(201)
            .json()
        )
        assert asked["state"] == "open"
        taken = (
            acme.members["ana"]
            .api.call(
                "decide", path={"decisionId": str(asked["id"])}, body={"chosen": "B", "base_version": asked["version"]}
            )
            .expect(200)
            .json()
        )
        assert (taken["state"], taken["chosen"]) == ("taken", "B")
        moot = (
            ana.api.call(
                "createDecision",
                body={
                    "run": run_id,
                    "question": "Name the cap?",
                    "options": options,
                    "recommended": "A",
                    "mode": "guided",
                },
            )
            .expect(201)
            .json()
        )
        withdrawn = ana.api.call(
            "withdrawDecision", path={"decisionId": str(moot["id"])}, body={"reason": "no longer applies"}
        )
        assert withdrawn.expect(200).json()["state"] == "withdrawn"
        sent = (
            ana.api.call(
                "sendRunMessage",
                path={"runId": run_id},
                body={"kind": "question", "to_member": acme.members["ana"].id, "text": "Is the cap in cents?"},
            )
            .expect(201)
            .json()
        )
        acked = acme.members["ana"].api.call("ackRunMessage", path={"messageId": str(sent["id"])}).expect(200).json()
        assert str(acked["id"]) == str(sent["id"])
        assert acked["acknowledged_at"] is not None
        asked_ben = (
            ana.api.call(
                "createRequest",
                body={
                    "kind": "question",
                    "to_member": acme.members["ben"].id,
                    "project": parity.id,
                    "text": "Cents or units?",
                },
            )
            .expect(201)
            .json()
        )
        answered = (
            acme.members["ben"]
            .api.call("answerRequest", path={"requestId": str(asked_ben["id"])}, body={"text": "Cents."})
            .expect(200)
            .json()
        )
        assert (answered["state"], answered["answer"]["text"]) == ("answered", "Cents.")
    finally:  # the shared world keeps no open run of this suite
        ended = acme.members["ana"].api
        current = ended.call("getRun", path={"runId": run_id}).expect(200).json()
        body = {"reason": "The parity check of dev crew is over", "base_version": current["version"]}
        ended.call("endRun", path={"runId": run_id}, body=body).expect(200)


@pytest.mark.criteria("AC-155")
def test_dev_lesson_add_recur_anchor_supersede_retire_merge_and_recall(
    ana: Seat, parity: Project, session: str
) -> None:
    def lesson(title: str) -> dict[str, Any]:
        body = {
            "scope": {"kind": "project", "project": parity.id},
            "title": title,
            "kind": "bug",
            "severity": "medium",
            "happened": "A retried refund paid twice.",
            "prevention": "Refund by the order id, never by the payment.",
            "anchors": {"files": ["src/refunds/**"]},
        }
        return ana.api.call("createLesson", body=body).expect(201).json()

    kept = lesson(f"Refund by the order id {uuid.uuid4().hex[:4]}")
    recurred = (
        ana.api.call(
            "recurLesson", path={"lessonId": str(kept["id"])}, body={"evidence": "paid twice again", "session": session}
        )
        .expect(200)
        .json()
    )
    assert recurred["occurrences"] == kept["occurrences"] + 1
    anchored = (
        ana.api.call(
            "updateLesson",
            path={"lessonId": str(kept["id"])},
            body={
                "anchors": {"files": ["src/refunds/**"], "commands": ["pay refund"]},
                "base_version": recurred["version"],
                "why": "dev lesson anchor",
            },
        )
        .expect(200)
        .json()
    )
    assert anchored["anchors"]["commands"] == ["pay refund"]
    recalled = ana.api.call(
        "recallLessons", body={"session": session, "project": parity.id, "commands": ["pay refund"]}
    )
    assert str(kept["id"]) in str(recalled.expect(200).json())
    duplicate = lesson(f"Refund by order id {uuid.uuid4().hex[:4]}")
    merged = ana.api.call(
        "mergeLessons", body={"keep": str(kept["id"]), "merge": [str(duplicate["id"])], "reason": "the same lesson"}
    )
    merged.expect(200)
    assert (
        ana.api.call("getLesson", path={"lessonId": str(duplicate["id"])}).expect(200).json()["merged_into"]
        == kept["id"]
    )
    newer = lesson(f"Refund by the refund id {uuid.uuid4().hex[:4]}")
    superseded = ana.api.call(
        "supersedeLesson",
        path={"lessonId": str(kept["id"])},
        body={"by": str(newer["id"]), "reason": "refunds have their own id"},
    )
    assert superseded.expect(200).json()["superseded_by"] == newer["id"]
    retired = ana.api.call(
        "retireLesson", path={"lessonId": str(newer["id"])}, body={"reason": "the refund service is gone"}
    )
    assert retired.expect(200).json()["status"] == "retired"


@pytest.mark.criteria("AC-155")
def test_dev_session_claim_holds_and_releases_a_named_resource(
    acme: Acme, ana: Seat, ben: Seat, parity: Project
) -> None:
    mine = start_session(ana, parity)
    theirs = start_session(ben, parity)
    named = f"release:26.12.{uuid.uuid4().hex[:4]}"
    body = {"resource": {"kind": "named", "project": parity.id, "named": named}, "mode": "exclusive", "session": mine}
    held = ana.api.call("createClaim", body=body).expect(200).json()
    assert held["outcome"] == "granted", held
    refused = ben.api.call("createClaim", body={**body, "session": theirs})
    assert (refused.status, refused.problem) == (409, "claim-conflict")
    claim = held["claim"]
    ana.api.call(
        "releaseClaim", path={"claimId": str(claim["id"])}, body={"fencing_token": claim["fencing_token"]}
    ).expect(200)
    again = ben.api.call("createClaim", body={**body, "session": theirs}).expect(200).json()
    assert again["outcome"] == "granted", again
    ben.api.call(
        "releaseClaim",
        path={"claimId": str(again["claim"]["id"])},
        body={"fencing_token": again["claim"]["fencing_token"]},
    ).expect(200)


@pytest.mark.criteria("AC-155")
def test_dev_session_tell_ask_and_answer(acme: Acme, ana: Seat, parity: Project, session: str) -> None:
    told = (
        ana.api.call(
            "createRequest",
            body={
                "kind": "question",
                "to_member": acme.members["lea"].id,
                "project": parity.id,
                "session": session,
                "text": "May I take the release claim?",
            },
        )
        .expect(201)
        .json()
    )
    assert told["state"] == "open"
    answered = (
        acme.members["lea"]
        .api.call("answerRequest", path={"requestId": str(told["id"])}, body={"text": "Yes, after 18:00."})
        .expect(200)
        .json()
    )
    assert (answered["state"], answered["answer"]["text"]) == ("answered", "Yes, after 18:00.")


@pytest.mark.criteria("AC-155")
def test_dev_team_standup_report_and_overview_read_the_project(
    acme: Acme, ana: Seat, parity: Project, session: str
) -> None:
    item = new_item(ana.api, parity, "Standup sample item", state="ready", bucket="now")
    transition(ana.api, item, "start", branch="feat/standup", session=session)
    who = ana.api.call("reportWho", query={"project": parity.id}).expect(200).json()
    assert ana.device.owner.id in str(who)
    standup = (
        ana.api.call("reportStandup", query={"since": "2026-01-01T00:00:00Z", "project": parity.id}).expect(200).json()
    )
    started = {
        one for entry in standup["entries"] if entry["member"]["id"] == ana.device.owner.id for one in entry["started"]
    }
    assert item["id"] in started
    project = ana.api.call("reportProject", query={"project": parity.id, "days": 7}).expect(200).json()
    assert (project["scope"]["project"], project["days"]) == (parity.id, 7)
    overview = ana.api.call("reportOverview").expect(200).json()
    assert parity.key in str(overview)


@pytest.mark.criteria("AC-155")
def test_dev_time_and_the_estimate_calibration(acme: Acme, ana: Seat, parity: Project) -> None:
    last_month = (dt.datetime.now(dt.UTC).date().replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")  # started
    query = {"scope": "project", "id": parity.id, "month": last_month}
    time = ana.api.call("accountingTime", query=query).expect(200).json()
    assert (time["scope"], time["month"]) == ({"kind": "project", "id": parity.id}, last_month)
    fresh = own_project(acme, "devkit-parity-calibration", "devkit parity calibration")  # no run has ended in it
    calibration = ana.api.call("getCalibration", query={"project": fresh.id}).expect(200).json()
    assert (calibration["project"], calibration["runs_counted"]) == (fresh.id, 0)


@pytest.mark.criteria("AC-155")
def test_dev_delivery_reads_and_applies_the_policy(acme: Acme, lea: Seat, parity: Project) -> None:
    document = {"versioning": "calver", "bump": "patch", "test_gate": "dev ci --run", "changelog": "CHANGELOG.md"}
    current = lea.api.call("getDeliveryPolicy", path={"projectId": parity.id})
    base = current.json().get("version") if current.status == 200 else None
    body: dict[str, Any] = {"document": document, "reason": "dev delivery apply"}
    if base is not None:
        body["base_version"] = base
    put = lea.api.call(
        "putDeliveryPolicy", path={"projectId": parity.id}, body=body, if_match=current.headers.get("etag")
    )
    put.expect(200)
    read = lea.api.call("getDeliveryPolicy", path={"projectId": parity.id}).expect(200).json()
    assert read["document"] == document
    assert read["reason"]["text"] == "dev delivery apply"


@pytest.mark.criteria("AC-155")
def test_an_initiative_is_created_joined_and_kept(acme: Acme, ana: Seat, parity: Project) -> None:
    slug = f"refunds-{uuid.uuid4().hex[:6]}"
    created = (
        ana.api.call(
            "createInitiative",
            body={"slug": slug, "name": "Refunds everywhere", "goal": "One refund flow", "projects": [parity.id]},
        )
        .expect(201)
        .json()
    )
    initiative = str(created["id"])
    updated = (
        ana.api.call(
            "updateInitiative",
            path={"initiativeId": initiative},
            body={
                "current_state": "Payments drafted the export.",
                "base_version": created["version"],
                "reason": "dev initiative update",
            },
        )
        .expect(200)
        .json()
    )
    assert updated["current_state"]["text"] == "Payments drafted the export."
    ledger = own_project(acme, "devkit-parity-ledger", "devkit parity ledger")  # never the shared acme/ledger
    joined = (
        ana.api.call(
            "joinInitiative",
            path={"initiativeId": initiative},
            body={"project": ledger.id, "reason": "the ledger books refunds"},
        )
        .expect(201)
        .json()
    )
    assert joined["project"] == {"id": ledger.id, "key": ledger.key}
    workstream = ana.api.call(
        "putWorkstream",
        path={"initiativeId": initiative, "projectId": ledger.id},
        body={"state": "active", "next_step": "book refunds by the order id", "base_version": joined["version"]},
    )
    assert workstream.expect(200).json()["state"] == "active"
    contract = ana.api.call(
        "createInitiativeContract",
        path={"initiativeId": initiative},
        body={"kind": "event", "name": "refund.booked", "version_label": "v1", "owner_project": parity.id},
    )
    contract.expect(201)
    risk = ana.api.call(
        "createRisk",
        path={"initiativeId": initiative},
        body={"title": "Double refunds", "likelihood": "low", "impact": "high"},
    )
    risk.expect(201)
    read = ana.api.call("getInitiative", path={"initiativeId": initiative}).expect(200).json()
    assert ledger.id in str(read["workstreams"])
    assert "refund.booked" in str(read["contracts"])
    assert "Double refunds" in str(read["risks"])


@pytest.mark.criteria("AC-155")
def test_the_operations_log_reports_a_devkit_operation(acme: Acme, ana: Seat, parity: Project) -> None:
    ana.api.call(
        "reportOperation", body={"kind": "worktree.removed", "target": "feat/refunds", "project": parity.id}
    ).expect(204)
    entries = every(acme.admin.api, "listJournalEntries", type="operation.reported")
    assert any("feat/refunds" in str(entry) for entry in entries), entries[-3:]


@pytest.mark.criteria("AC-155")
def test_dev_watch_waits_on_the_live_stream(acme: Acme, ana: Seat, parity: Project) -> None:
    with EventStream(acme.server_url, token=ana.device.login.token, params={"project": parity.id}) as stream:
        item = new_item(ana.api, parity, "Wake the watcher")
        stream.wait_for(lambda event: str(item["id"]) in event.data, timeout=10, what="the new item on the stream")
