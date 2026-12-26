"""Run, step, decision and message use cases against in-memory ports: who may change what, versioned writes, the
calibration a run starts with, approvals through the ledger, guided decisions in the inbox, and execution's
published reads for the ledger and knowledge."""

import dataclasses
import datetime as dt
import uuid
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.playbooks import PlaybookStart
from baton_server.execution.application.runs import StepChanges
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.work import ProgressRun, RunMode, RunState, Step, StepState
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, PreconditionRequired, StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal
from packages.server.tests.unit.execution.world import (
    ANA,
    BEN,
    ORG,
    PROJECT,
    World,
    device_principal,
    session_principal,
)
from packages.server.tests.unit.shared.clock import START


async def started_run(world: World, *steps: Step, mode: RunMode = RunMode.AUTO) -> tuple[Principal, uuid.UUID]:
    """A run of Ana's with ``steps``; Ana and Ben are members, so a step may be theirs."""
    world.identity.names.setdefault(ANA, "Ana")
    world.identity.names.setdefault(BEN, "Ben")
    session = (await world.start()).session
    principal = session_principal(session.id)
    run = await world.runs.start_run(
        principal,
        goal="ship refunds",
        mode=mode,
        kind_of_work="backend",
        estimate_minutes=60,
        project_id=None,
        session_id=None,
        steps=steps,
    )
    return principal, run.id


def journal(world: World, kind: str) -> list[dict[str, object]]:
    return [
        dict(entry.payload)
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == kind
    ]


async def test_a_run_starts_in_its_sessions_project_with_the_calibration_of_its_kind_of_work() -> None:
    """AC-109: the run's start entry names the calibration ratio of the last complete block of 20 runs."""
    world = World()
    people = [uuid.UUID(int=n) for n in (1, 2, 3)]
    world.state.calibration_rows = [(60, actual, people[n % 3]) for n, actual in enumerate([84.0, 72.0, 96.0] * 6)]
    world.state.calibration_rows += [(60, 84.0, people[0])] * 2
    principal, run_id = await started_run(world, Step(uuid.uuid4(), 0, "api", estimate_minutes=60))
    run = await world.runs.run(principal, run_id)
    assert run.project_id == PROJECT.project_id
    (started,) = journal(world, "run.started")
    assert started["calibration_ratio_permille"] == 1400
    assert started["steps"] == 1


async def test_a_run_of_a_project_the_caller_cannot_see_is_unknown() -> None:
    world = World()
    principal, run_id = await started_run(world)
    reader = device_principal(BEN, uuid.uuid4())
    assert (await world.runs.run(reader, run_id)).id == run_id
    world.projects.outsiders.add(BEN)
    with pytest.raises(NotFound):
        await world.runs.run(reader, run_id)
    assert (await world.runs.run(principal, run_id)).id == run_id


async def test_a_runs_owner_removed_from_its_project_loses_the_run_and_admins_and_auditors_keep_it() -> None:
    """getRun follows ``sees_run``: owning a run of a project is no right to read it once the owner no longer reads
    the project; an admin and an auditor keep their organization-wide reads."""
    world = World()
    owner, run_id = await started_run(world)
    world.projects.outsiders.update({ANA, BEN})
    with pytest.raises(NotFound):
        await world.runs.run(owner, run_id)
    for role in (OrgRole.ADMIN, OrgRole.AUDITOR):
        reader = dataclasses.replace(device_principal(BEN, uuid.uuid4()), org_role=role)
        assert (await world.runs.run(reader, run_id)).id == run_id


async def test_a_page_of_runs_holds_only_runs_its_reader_sees_so_hidden_ones_never_hide_hers() -> None:
    """listRuns reads ``sees_run``'s rule in the query: Ben, who no longer reads the project, finds his own run in no
    project on the first page, behind a page of the project's runs."""
    world = World()
    for host in ("host-1", "host-2"):
        session = (await world.start(host)).session
        await world.runs.start_run(
            session_principal(session.id),
            goal="ship refunds",
            mode=RunMode.AUTO,
            kind_of_work=None,
            estimate_minutes=None,
            project_id=None,
            session_id=None,
            steps=(),
        )
    goal = TextField("goal", "Interview five distributors")
    own, _ = ProgressRun.start(
        org_id=ORG, run_id=uuid.uuid4(), session_id=uuid.uuid4(), owner_member_id=BEN, goal=goal, now=START
    )
    world.state.runs[own.id] = own
    world.projects.outsiders.add(BEN)
    reader = device_principal(BEN, uuid.uuid4())
    page = await world.runs.list_runs(
        reader, PageRequest(limit=2), project_id=None, session_id=None, state=None, owner_member_id=None
    )
    assert [run.id for run in page.items] == [own.id]


async def test_a_token_limited_to_some_projects_lists_its_owners_run_in_no_project_as_it_reads_it() -> None:
    """listRuns lists what getRun answers: the owner's own run in no project through a token limited to some
    projects, never another member's run in no project whose open step she is responsible for, which would take her
    run's place on the page."""
    world = World()
    goal = TextField("goal", "Interview five distributors")
    own, _ = ProgressRun.start(
        org_id=ORG, run_id=uuid.uuid4(), session_id=uuid.uuid4(), owner_member_id=BEN, goal=goal, now=START
    )
    anas, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        owner_member_id=ANA,
        goal=TextField("goal", "Price the payout fee"),
        now=START,
        steps=[Step(uuid.uuid4(), 0, "Call the distributors", assignee_member_id=BEN)],
    )
    world.state.runs.update({anas.id: anas, own.id: own})
    reader = dataclasses.replace(device_principal(BEN, uuid.uuid4()), project_ids=frozenset({PROJECT.project_id}))
    page = await world.runs.list_runs(
        reader, PageRequest(limit=1), project_id=None, session_id=None, state=None, owner_member_id=None
    )
    assert (await world.runs.run(reader, own.id)).id == own.id
    assert [run.id for run in page.items] == [own.id]


async def test_updating_a_step_needs_the_version_read() -> None:
    world = World()
    principal, run_id = await started_run(world, Step(uuid.uuid4(), 0, "design"))
    step_id = (await world.runs.run(principal, run_id)).steps[0].id
    changes = StepChanges(estimate_minutes=45)
    with pytest.raises(PreconditionRequired):
        await world.runs.update_step(principal, run_id, step_id, changes, base_version=None, why=None)
    with pytest.raises(StaleVersion):
        await world.runs.update_step(principal, run_id, step_id, changes, base_version=2, why=None)
    _, step = await world.runs.update_step(principal, run_id, step_id, changes, base_version=1, why="smaller")
    assert (step.estimate_minutes, step.version) == (45, 2)
    (changed,) = journal(world, "step.changed")
    assert changed["changed"] == ["estimate_minutes"]


async def test_only_the_assignee_or_the_owner_moves_a_step() -> None:
    world = World()
    principal, run_id = await started_run(world, Step(uuid.uuid4(), 0, "review", assignee_member_id=BEN))
    step_id = (await world.runs.run(principal, run_id)).steps[0].id
    stranger = device_principal(uuid.uuid4(), uuid.uuid4())
    with pytest.raises(Forbidden):
        await world.runs.transition_step(stranger, run_id, step_id, "start")
    _, step = await world.runs.transition_step(device_principal(BEN, uuid.uuid4()), run_id, step_id, "start")
    assert step.state is StepState.RUNNING


async def test_a_guided_decision_waits_in_its_persons_inbox_and_an_auto_one_does_not() -> None:
    world = World()
    principal, run_id = await started_run(world, mode=RunMode.GUIDED)
    guided = await world.runs.open_decision(
        principal,
        question="Keep empty lines?",
        options=[("A", "Skip"), ("B", "Keep")],
        recommended="A",
        mode=None,
        run_id=run_id,
        project_id=None,
        addressee_member_id=None,
    )
    await world.runs.open_decision(
        principal,
        question="Retry twice?",
        options=[("A", "Yes"), ("B", "No")],
        recommended="A",
        mode=RunMode.AUTO,
        run_id=run_id,
        project_id=None,
        addressee_member_id=None,
    )
    assert world.inbox.waiting == [(ANA, guided.id)]


async def test_steps_a_decision_names_wait_for_their_approval_through_the_ledger() -> None:
    world = World()
    principal, run_id = await started_run(world, Step(uuid.uuid4(), 0, "api"))
    step_id = (await world.runs.run(principal, run_id)).steps[0].id
    await world.runs.open_decision(
        principal,
        question="Ship the api?",
        options=[("A", "Yes"), ("B", "No")],
        recommended="A",
        mode=RunMode.AUTO,
        run_id=run_id,
        project_id=None,
        addressee_member_id=None,
        approves_step_ids=(step_id,),
    )
    assert (await world.runs.run(principal, run_id)).missing_approvals() == [step_id]
    reviewer = device_principal(BEN, uuid.uuid4())
    with pytest.raises(Conflict):
        await world.runs.approve_step(
            reviewer, run_id, step_id, evidence=(), reason=None, covers_version=None, session_id=None
        )
    await world.runs.transition_step(principal, run_id, step_id, "start")
    await world.runs.transition_step(principal, run_id, step_id, "close", glyph="✓", text="12 tests pass")
    approval = await world.runs.approve_step(
        reviewer, run_id, step_id, evidence=(), reason="looks right", covers_version=None, session_id=None
    )
    assert approval["verdict"] == "approved"
    assert world.ledger.approvals == [(run_id, step_id, ())]


async def test_the_run_view_shows_each_steps_approvals_as_the_ledger_answers_them_oldest_first() -> None:
    """``Step.approvals`` (the console's Run view, D94) comes from the ledger, one read for every step shown."""
    world = World()
    principal, run_id = await started_run(world, Step(uuid.uuid4(), 0, "sources"), Step(uuid.uuid4(), 1, "draft"))
    run = await world.runs.run(principal, run_id)
    sources, draft = (step.id for step in run.steps)
    older = {"id": encode("apr", uuid.UUID(int=1)), "target": encode("stp", sources), "verdict": "rejected"}
    newer = {"id": encode("apr", uuid.UUID(int=2)), "target": encode("stp", sources), "verdict": "approved"}
    world.ledger.answered[sources] = [older, newer]
    (body,) = await world.views.runs(principal.org_id, [run], START, waiting={}, ratio={})
    assert [step["approvals"] for step in body["steps"]] == [[older, newer], []]
    steps = await world.views.steps(principal.org_id, run, run.steps, START)
    assert [step["approvals"] for step in steps] == [[older, newer], []]
    assert world.ledger.approval_reads == [[sources, draft], [sources, draft]]


async def test_a_note_comes_from_the_runs_session_with_its_text_kept_apart() -> None:
    world = World()
    principal, run_id = await started_run(world)
    with pytest.raises(Forbidden):
        await world.runs.post_note(device_principal(BEN, uuid.uuid4()), run_id, "half way", None)
    await world.runs.post_note(principal, run_id, "half way", "the docs")
    (note,) = journal(world, "run.note_posted")
    assert "half way" not in str(note)
    assert note["after"] == {
        "state": "running", "owner": str(ANA), "session": str(principal.session_id), "playbook": None, "item": None,
        "version": 1,
    }  # fmt: skip


async def test_a_message_is_listed_until_its_receiver_acknowledges_it() -> None:
    """AC-498: A run message stays shown until it is acknowledged."""
    world = World()
    principal, run_id = await started_run(world)
    message = await world.runs.send_message(principal, run_id, kind="question", text="which branch?", to_member_id=BEN)
    ben = device_principal(BEN, uuid.uuid4())
    unread = await world.runs.messages(
        principal, run_id, PageRequest.of(50, None), unacknowledged=True, to_lane_id=None
    )
    (shown,) = unread.items  # with its sender, its receiver and when it was sent
    assert (shown.id, shown.from_session_id, shown.from_member_id, shown.to_member_id, shown.created_at) == (
        message.id,
        principal.session_id,
        principal.member_id,
        BEN,
        world.clock.current,
    )
    with pytest.raises(NotFound):
        await world.runs.acknowledge_message(principal, message.id)
    await world.runs.acknowledge_message(ben, message.id)
    assert (
        await world.runs.messages(principal, run_id, PageRequest.of(50, None), unacknowledged=True, to_lane_id=None)
    ).items == []


async def test_withdrawing_a_decision_needs_its_asker_and_a_reason() -> None:
    world = World()
    principal, run_id = await started_run(world, mode=RunMode.GUIDED)
    decision = await world.runs.open_decision(
        principal,
        question="Keep empty lines?",
        options=[("A", "Skip"), ("B", "Keep")],
        recommended="A",
        mode=None,
        run_id=run_id,
        project_id=None,
        addressee_member_id=BEN,
    )
    with pytest.raises(Forbidden):
        await world.runs.withdraw_decision(device_principal(BEN, uuid.uuid4()), decision.id, "not needed any more")
    with pytest.raises(Exception, match="reason"):
        await world.runs.withdraw_decision(principal, decision.id, "too short")
    withdrawn = await world.runs.withdraw_decision(principal, decision.id, "the step was dropped")
    assert withdrawn.state.value == "withdrawn"


async def test_the_ledger_reads_planned_work_finished_in_its_window() -> None:
    world = World()
    principal, run_id = await started_run(
        world, Step(uuid.uuid4(), 0, "api", estimate_minutes=30, kind_of_work="backend")
    )
    step_id = (await world.runs.run(principal, run_id)).steps[0].id
    await world.runs.transition_step(principal, run_id, step_id, "start")
    world.clock.advance(minutes=20)
    await world.runs.transition_step(principal, run_id, step_id, "close", glyph="✓", text="done")
    await world.runs.end_run(principal, run_id, reason=None, base_version=None)
    window = await world.api.planned(
        principal,
        project_ids=[PROJECT.project_id],
        run_id=None,
        kind_of_work=None,
        start=START,
        end=START + dt.timedelta(hours=1),
    )
    assert [(work.kind, work.id, work.estimate_minutes, work.calibrates) for work in window] == [
        ("step", step_id, 30, True),
        ("run", run_id, 60, True),
    ]
    # the accounting estimates count each in the month of its close (C-SN-07)
    assert [(work.closed_at, work.project_id) for work in window] == [(world.clock.current, PROJECT.project_id)] * 2
    later = await world.api.planned(
        principal,
        project_ids=[PROJECT.project_id],
        run_id=None,
        kind_of_work=None,
        start=START + dt.timedelta(hours=1),
        end=START + dt.timedelta(hours=2),
    )
    assert later == []
    assert (await world.runs.run(principal, run_id)).state is RunState.DONE


async def test_an_ended_runs_closed_steps_count_as_steps_and_stay_out_of_calibration() -> None:
    """D534: a run ended with a reason while a step is open is ended, not done; the step it closed still counts
    against its estimate, but neither the run nor that step calibrates estimates, which count done runs only."""
    world = World()
    written, left = (
        Step(uuid.uuid4(), 0, "draft the readout", estimate_minutes=30, kind_of_work="writing"),
        Step(uuid.uuid4(), 0, "present the readout", estimate_minutes=20, kind_of_work="writing"),
    )
    principal, run_id = await started_run(world, written, left)
    run = await world.runs.run(principal, run_id)
    closed = run.steps[0].id
    await world.runs.transition_step(principal, run_id, closed, "start")
    world.clock.advance(minutes=25)
    await world.runs.transition_step(principal, run_id, closed, "close", glyph="✓", text="drafted")
    await world.runs.end_run(principal, run_id, reason="The readout moved to Q1", base_version=None)
    assert (await world.runs.run(principal, run_id)).state is RunState.ENDED

    window = await world.api.planned(
        principal,
        project_ids=[PROJECT.project_id],
        run_id=None,
        kind_of_work=None,
        start=START,
        end=START + dt.timedelta(hours=1),
    )
    assert [(work.kind, work.id, work.estimate_minutes, work.calibrates) for work in window] == [
        ("step", closed, 30, False)
    ]


async def test_the_ledger_sees_only_its_callers_own_session() -> None:
    world = World()
    session = (await world.start()).session
    own = await world.api.own_session(session_principal(session.id), session.id)
    assert own is not None
    assert (own.member_id, own.device_id, own.project_id) == (ANA, session.device_id, PROJECT.project_id)
    assert await world.api.own_session(device_principal(BEN, uuid.uuid4()), session.id) is None


async def test_presence_lists_each_devices_sessions_with_its_members_work_item_locks() -> None:
    """AC-104 (in part: the per-session fields): Presence shows sessions and locks."""
    world = World()
    session = (await world.start()).session
    lock = {"id": "clm_lock", "resource_key": "item:T-1"}
    world.coordination.locks[ANA] = [lock]
    principal = session_principal(session.id)
    found = await world.sessions.presence(principal, project_id=None, member_id=None)
    body = await world.views.presence(principal, found, world.clock.current)
    (entry,) = body["devices"]
    assert entry["member"]["id"] == encode("mbr", ANA)
    assert [s["id"] for s in entry["sessions"]] == [encode("ses", session.id)]
    assert entry["locks"] == [lock]


async def test_a_direct_session_holding_only_a_work_item_lock_is_no_session_of_presence_but_its_lock_shows() -> None:
    """The one rule getPresence states (D726): a work item lock alone does not list the person's direct session;
    the member's lock shows on the device entry, so Live still shows what she holds."""
    world = World()
    terminal = SessionStartRequest(host_kind="direct", remote="github.com/acme/payments", hooks_state="none")
    direct = (await world.sessions.start(device_principal(), terminal)).session
    lock = {"id": "clm_lock", "resource_key": "item:T-1"}
    world.coordination.locks[ANA] = [lock]
    principal = session_principal(direct.id)
    found = await world.sessions.presence(principal, project_id=None, member_id=None)

    body = await world.views.presence(principal, found, world.clock.current)

    (entry,) = body["devices"]
    assert (entry["sessions"], entry["locks"]) == ([], [lock])


async def test_knowledge_reads_live_rows_with_the_running_step_and_each_projects_latest_status() -> None:
    world = World()
    principal, run_id = await started_run(world, Step(uuid.uuid4(), 0, "api", assignee_member_id=ANA))
    step_id = (await world.runs.run(principal, run_id)).steps[0].id
    await world.runs.transition_step(principal, run_id, step_id, "start")
    assert principal.session_id is not None
    await world.sessions.post_status(principal, principal.session_id, "- **Done:** design")
    ((body, step, run_step, session_id),) = await world.api.live_session_rows(principal, [PROJECT.project_id])
    assert run_step is not None
    assert (step, run_step["id"], session_id) == ("1. api", encode("stp", step_id), principal.session_id)
    assert body["run"]["headline"] == "0 of 1 steps · now 1. api"
    assert await world.api.live_session_rows(principal, [uuid.uuid4()]) == []
    latest = await world.api.latest_status(principal, [PROJECT.project_id])
    assert latest[PROJECT.project_id]["text"]["text"] == "- **Done:** design"
    assert await world.api.live_session_count(principal.org_id, PROJECT.project_id) == 1


async def test_a_direct_session_is_someone_working_while_it_runs_a_step_and_not_while_it_holds_nothing() -> None:
    """The person herself in a terminal (host kind direct, D726): Ana's direct session that runs the survey step is
    a live row of reportWho; Ben's, which runs none and holds no claim, is not."""
    world = World()
    world.identity.names[ANA] = "Ana"
    terminal = SessionStartRequest(host_kind="direct", remote="github.com/acme/payments", hooks_state="none")
    ana = (await world.sessions.start(device_principal(), terminal)).session
    ben = (await world.sessions.start(device_principal(BEN, uuid.uuid4()), terminal)).session
    principal = session_principal(ana.id)
    survey = Step(uuid.uuid4(), 0, "survey", assignee_member_id=ANA)
    run = await world.runs.start_run(
        principal,
        goal="field the churn survey",
        mode=RunMode.AUTO,
        kind_of_work="research",
        estimate_minutes=30,
        project_id=None,
        session_id=None,
        steps=(survey,),
    )
    step_id = (await world.runs.run(principal, run.id)).steps[0].id
    await world.runs.transition_step(principal, run.id, step_id, "start")

    rows = await world.api.live_session_rows(principal, [PROJECT.project_id])

    assert (ana.project_id, ben.project_id) == (PROJECT.project_id, PROJECT.project_id)
    assert [(session_id, step) for _, step, _, session_id in rows] == [(ana.id, "1. survey")]


async def test_the_owners_idle_session_names_no_step_of_its_run_that_another_session_runs() -> None:
    """R16.24, AC-430 (D587): the deprecated step words come from the step a session runs, as ``run_step`` does, so
    the session that owns the run but runs none of its steps names neither; the session that runs it names both."""
    world = World()
    principal, run_id = await started_run(world, Step(uuid.uuid4(), 0, "fact check", assignee_member_id=ANA))
    runner = (await world.start("host-2")).session
    step_id = (await world.runs.run(principal, run_id)).steps[0].id
    await world.runs.transition_step(session_principal(runner.id), run_id, step_id, "start")
    rows = {
        session_id: (step, run_step["id"] if run_step is not None else None)
        for _, step, run_step, session_id in await world.api.live_session_rows(principal, [PROJECT.project_id])
    }
    assert rows == {principal.session_id: (None, None), runner.id: ("1. fact check", encode("stp", step_id))}


async def test_knowledge_reads_session_lines_oldest_first_and_each_projects_last_one() -> None:
    world = World()
    session = (await world.start()).session
    principal = session_principal(session.id)
    for outcome in ("first", "second"):
        await world.sessions.write_log_line(
            principal, project_id=PROJECT.project_id, outcome=outcome, branch="main", commits=()
        )
        world.clock.advance(minutes=1)
    lines = await world.api.session_lines(principal, START, [PROJECT.project_id])
    assert [line["outcome"]["text"] for line in lines] == ["first", "second"]
    later = await world.api.session_lines(principal, START + dt.timedelta(seconds=30), [PROJECT.project_id])
    assert [line["outcome"]["text"] for line in later] == ["second"]
    last = await world.api.last_session_line(principal, [PROJECT.project_id])
    assert last[PROJECT.project_id]["outcome"]["text"] == "second"


# -- a playbook step's close that names a skipped step (ADR 0034 decision 5) --------------------------------------


def brief_step(definition_key: str, transitions: dict[str, str], *, optional: bool = False) -> dict[str, Any]:
    """A step of a small playbook of the test's own: its outcomes are its transitions' names, the first forward."""
    return {
        "key": definition_key,
        "name": definition_key.title(),
        "performer": {"role": "contributor"},
        "optional": optional,
        "checks": [],
        "outcomes": list(transitions),
        "transitions": [{"on": outcome, "to": to} for outcome, to in transitions.items()],
    }


BRIEF = {
    "ref": "org:playbook/brief@1",
    "title": "Brief the board",
    "start": "write",
    "steps": [
        brief_step("write", {"done": "check"}),
        brief_step("check", {"done": "publish"}, optional=True),
        brief_step("publish", {"done": "end", "redo": "write"}),
    ],
}


async def test_a_close_whose_transition_names_a_skipped_step_reopens_the_step_the_run_takes_after_it() -> None:
    world = World()
    world.identity.names.update({ANA: "Ana"})
    world.playbooks_registry.documents[BRIEF["ref"]] = BRIEF
    principal = session_principal((await world.start()).session.id)
    start = PlaybookStart(
        namespace="org", name="brief", project_id=PROJECT.project_id, skip=("check",), reason="A one-page brief"
    )
    run = await world.playbooks.start(principal, start)
    write, check, publish = (next(s for s in run.steps if s.definition_key == key) for key in BRIEF_KEYS)

    for step, outcome in ((write, None), (publish, "redo"), (write, None)):
        await world.runs.transition_step(principal, run.id, step.id, "start")
        await world.runs.transition_step(
            principal, run.id, step.id, "close", glyph="✓", text="Written and read", outcome=outcome
        )

    after = await world.runs.run(principal, run.id)
    assert [after.step(s.id).state for s in (write, check, publish)] == [
        StepState.DONE,
        StepState.SKIPPED,
        StepState.PENDING,
    ]
    assert after.state is RunState.RUNNING


BRIEF_KEYS = ("write", "check", "publish")


async def test_a_run_in_a_plan_on_a_service_built_without_its_plan_work_raises_a_clear_error() -> None:
    """The application always wires the work that admits a run's plan; a service built without it says so, under
    ``python -O`` too, instead of failing on a missing attribute."""
    world = World()
    principal = session_principal((await world.start()).session.id)
    with pytest.raises(RuntimeError, match="built without the work that admits a run's plan"):
        await world.runs.start_run(
            principal,
            goal="size the Nordic market",
            mode=RunMode.AUTO,
            kind_of_work="research",
            estimate_minutes=60,
            project_id=PROJECT.project_id,
            session_id=None,
            plan="P-ii8hy6i0cnzb",
        )
