"""Progress runs, their steps, and playbooks: devkit's ``dev progress`` for any kind of work (R28, R45).

A run's plan of steps is written as devkit writes it: ``"sources=30m; draft=1h after sources; review=20m after
draft"``, each step a name, an estimate and the steps it waits for. A step is named by its ``stp_`` id (see
:mod:`baton_cli.resolve` for how the CLI finds its run).
"""

from __future__ import annotations

import argparse
import re
from typing import Any, cast

from baton_cli import render, resolve
from baton_cli.context import DONE, CommandError, Context
from baton_cli.registry import Commands
from baton_sdk import BatonClient

_DURATION = re.compile(r"^(?:(?P<hours>\d+)h)?(?:(?P<minutes>\d+)m)?$")


def minutes(text: str) -> int:
    """``45m``, ``2h`` or ``1h30m`` in minutes."""
    found = _DURATION.match(text.strip())
    if not found or not text.strip():
        raise CommandError(f"{text}: write a duration as 45m, 2h or 1h30m")
    return int(found["hours"] or 0) * 60 + int(found["minutes"] or 0)


def steps_of(plan: str, *, known: list[str] | None = None) -> list[dict[str, Any]]:
    """``"a=30m; b=1h after a"`` as ``StepCreate`` bodies; ``after`` names earlier steps (or ``known`` ones)."""
    names = list(known or [])
    steps: list[dict[str, Any]] = []
    for part in filter(None, (entry.strip() for entry in plan.split(";"))):
        head, _, after = part.partition(" after ")
        name, _, estimate = head.partition("=")
        step: dict[str, Any] = {"name": name.strip()}
        if not step["name"]:
            raise CommandError(f"{part}: a step needs a name, such as sources=30m")
        if estimate:
            step["estimate_minutes"] = minutes(estimate)
        if after:
            numbers: list[int] = []
            for wanted in (word.strip() for word in after.split(",")):
                if wanted not in names:
                    raise CommandError(f"{part}: no earlier step named {wanted}")
                numbers.append(names.index(wanted) + 1)
            step["depends_on"] = numbers
        names.append(step["name"])
        steps.append(step)
    if not steps:
        raise CommandError('the plan has no steps: write it as "sources=30m; draft=1h after sources"')
    return steps


def _progress(run: Any) -> str:
    progress = render.fields(run, "progress")
    running = ", ".join(str(number) for number in render.items(progress, "running")) or "none"
    eta = ""
    if progress.get("eta_low_minutes") is not None and progress.get("eta_high_minutes") is not None:
        eta = f" · ETA ~{round(progress['eta_low_minutes'])}m to {round(progress['eta_high_minutes'])}m"
    estimate = f" of ~{run['estimate_minutes']}m" if run.get("estimate_minutes") else ""
    skipped = f" · {progress['skipped']} skipped" if progress.get("skipped") else ""
    return (
        f"{progress.get('done', 0)} of {progress.get('counted', 0)} steps{skipped} · now {running} · "
        f"{round(progress.get('active_minutes') or 0)}m active{estimate}{eta}"
    )


def _calibration(run: Any) -> str:
    """A started run's calibration (R28.9) in one line: the median ratio, with the estimate it suggests when the run
    has an estimate; that it is hidden under 3 people; nothing when no run was counted."""
    calibration: dict[str, Any] = run.get("calibration") or {}
    if calibration.get("suppressed"):
        return "Calibration hidden: fewer than 3 people ran this kind of work."
    if not calibration.get("runs_counted") or calibration.get("median_ratio") is None:
        return ""
    suggested = calibration.get("suggested_minutes")
    suggestion = f"; suggested estimate: {suggested} min" if suggested is not None else ""
    return (
        f"Runs like this took {calibration['median_ratio']:g} times their estimates "
        f"(last full block of {calibration['runs_counted']} runs){suggestion}."
    )


def _step_rows(steps: list[Any]) -> list[list[object]]:
    return [
        [
            step["number"],
            step["id"],
            step["state"],
            render.holder(step.get("assignee")),
            f"{step['estimate_minutes']}m" if step.get("estimate_minutes") else None,
            step["name"],
        ]
        for step in steps
    ]


def run_ls(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.optional_project(client, context, options.project) if options.project else None
        runs = list(
            client.iterate(
                client.list_runs,
                project=project,
                state=options.state,
                owner="me" if options.mine else None,
                as_of=options.as_of,
            )
        )
    resolve.remember_runs(context, runs)
    rows = [[run["id"], run["state"], _progress(run), render.dig(run, "goal", "text")] for run in runs]
    context.emit({"items": runs}, render.table(rows) or "No runs.")
    return DONE


def _ended(run: Any) -> str:
    """Who ended the run and why, once the server says: "Ended by Ana Ruiz: <the reason>"; nothing before it ends."""
    by = f" by {render.name(run['ended_by'])}" if run.get("ended_by") else ""
    reason = render.dig(run, "end_reason", "text")
    if not by and not reason:
        return ""
    return f"Ended{by}: {reason}" if reason else f"Ended{by}"


def run_show(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        run = client.get_run(options.run, as_of=options.as_of)
    resolve.remember_runs(context, [run])
    text = render.lines(
        f"{run['id']}  {run['state']}  {run['mode']}  {render.dig(run, 'goal', 'text')}",
        _progress(run),
        _ended(run),
        render.table(_step_rows(run["steps"])),
    )
    context.emit(run, text)
    return DONE


def run_start(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"goal": options.goal, "mode": options.mode}
    if options.estimate:
        body["estimate_minutes"] = minutes(options.estimate)
    if options.kind:
        body["kind_of_work"] = options.kind
    if options.steps:
        body["steps"] = steps_of(options.steps)
    with context.client() as client:
        if options.plan:
            body["plan"] = options.plan
        body["project"] = resolve.project_id(client, context, options.project)
        body["session"] = context.session(client)
        run = client.start_run(cast(Any, body))
    resolve.remember_runs(context, [run])
    context.emit(
        run,
        render.lines(
            f"Started {run['id']}: {render.dig(run, 'goal', 'text')}",
            _calibration(run),
            render.table(_step_rows(run["steps"])),
        ),
    )
    return DONE


def run_end(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {}
    if options.reason:
        body["reason"] = options.reason
    with context.client() as client:
        body["base_version"] = client.get_run(options.run)["version"]
        run = client.end_run(options.run, cast(Any, body))
    context.emit(run, f"{run['id']} is {run['state']}: {_progress(run)}")
    return DONE


def run_carry(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        session = options.session or context.session(client)
        run = client.carry_run(options.run, {"session": session})
    context.emit(run, f"{run['id']} now belongs to {session}.")
    return DONE


def run_note(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"text": options.text}
    if options.next:
        body["next"] = options.next
    with context.client() as client:
        client.post_run_note(options.run, cast(Any, body))
    context.emit({"run": options.run, "noted": True}, f"Noted on {options.run}.")
    return DONE


def run_add(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        run = client.get_run(options.run)
        known = [step["name"] for step in run["steps"]]
        added = client.add_steps(options.run, cast(Any, {"steps": steps_of(options.steps, known=known)}))
    resolve.remember_runs(context, [{"id": options.run, "steps": added}])
    context.emit({"items": added}, render.table(_step_rows(cast(list[Any], added))))
    return DONE


def _current_step(client: BatonClient, run: str, step: str) -> Any:
    for candidate in client.get_run(run)["steps"]:
        if candidate["id"] == step:
            return candidate
    raise CommandError(f"{step} is not a step of {run}", 4)


def step_transition(context: Context, options: argparse.Namespace) -> int:
    event = options.step_action
    body: dict[str, Any] = {"event": event}
    for flag, key in (("outcome", "outcome"), ("glyph", "glyph"), ("text", "text"), ("reason", "reason")):
        value = getattr(options, flag, None)
        if value:
            body[key] = value
    if getattr(options, "result", None):
        body["results"] = options.result
    if event == "close" and not (body.get("text") or body.get("results")):
        raise CommandError('a step closes only with evidence: --glyph ✓ --text "what shows it", or --result <res_ id>')
    with context.client() as client:
        run, step = resolve.step_run(client, context, options.step, options.run)
        body["base_version"] = _current_step(client, run, step)["version"]
        updated = client.transition_step(run, step, cast(Any, body))
    context.emit(updated, f"Step {updated['number']} ({updated['name']}) is {updated['state']}.")
    return DONE


def step_checkpoint(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        run, step = resolve.step_run(client, context, options.step, options.run)
        body: dict[str, Any] = {"note": options.note}
        named = context.environment.get("BATON_SESSION")
        if named:
            body["session"] = named
        checkpoint = client.post_checkpoint(run, step, cast(Any, body))
    context.emit(checkpoint, f"Checkpoint saved on {step}: a crash or a new session resumes from here.")
    return DONE


def step_resume(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        run, step = resolve.step_run(client, context, options.step, options.run)
        session = context.session(client)
        current = _current_step(client, run, step)
        resumed = client.resume_step(run, step, {"session": session, "base_version": current["version"]})
    note = render.dig(resumed, "last_checkpoint", "note")
    text = f"Resumed step {resumed['number']} ({resumed['name']}) in {session}."
    context.emit(resumed, render.lines(text, f"last checkpoint: {note}" if note else ""))
    return DONE


def step_reassign(context: Context, options: argparse.Namespace) -> int:
    reason = options.reason
    if not reason or len(reason) < 10:
        raise CommandError("reassigning a step needs --reason of at least 10 characters")
    with context.client() as client:
        run, step = resolve.step_run(client, context, options.step, options.run)
        holder = cast(dict[str, str], resolve.assignee(client, options.to))
        key, value = next(iter(holder.items()))
        if key == "lane":
            raise CommandError(
                "reassign a step to a person, a team or an agent; a lane takes it with baton work assign"
            )
        body: dict[str, Any] = {f"assignee_{key}": value, "reason": reason}
        body["base_version"] = _current_step(client, run, step)["version"]
        updated = client.reassign_step(run, step, cast(Any, body))
    context.emit(
        updated,
        f"Step {updated['number']} ({updated['name']}) is now held by "
        f"{render.holder(updated.get('assignee'), in_text=True)}.",
    )
    return DONE


def step_approve(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {}
    if options.evidence:
        body["evidence"] = options.evidence
    if options.reason:
        body["reason"] = options.reason
    with context.client() as client:
        run, step = resolve.step_run(client, context, options.step, options.run)
        approval = client.approve_step(run, step, cast(Any, body))
    context.emit(approval, f"Approved {step}.")
    return DONE


def _playbook(client: BatonClient, given: str, project: str | None) -> tuple[str, str]:
    if "/" in given:
        namespace, name = given.split("/", 1)
        return namespace, name
    found = [p for p in client.iterate(client.list_playbooks, project=project) if p["name"] == given]
    if not found:
        raise CommandError(f"no playbook named {given}: baton playbook list shows them", 4)
    namespaces = {p["namespace"] for p in found}
    namespace = "org" if "org" in namespaces else sorted(namespaces)[0]
    return namespace, given


def playbook_list(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.optional_project(client, context, options.project) if options.project else None
        playbooks = list(
            client.iterate(client.list_playbooks, item_type=options.item_type, project=project, as_of=options.as_of)
        )
    rows = [
        [p["namespace"] + "/" + p["name"], f"v{p['version']}", f"{p['steps']} steps", p["title"]] for p in playbooks
    ]
    context.emit({"items": playbooks}, render.table(rows) or "No playbooks.")
    return DONE


def _pairs(values: list[str], flag: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for value in values:
        key, separator, rest = value.partition("=")
        if not separator or not key:
            raise CommandError(f"{flag} {value}: write it as <name>=<value>")
        pairs[key] = rest
    return pairs


def playbook_start(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.project_id(client, context, options.project)
        namespace, name = _playbook(client, options.name, project)
        body: dict[str, Any] = {"project": project, "session": context.session(client), "mode": options.mode}
        if options.item:
            body["item"] = options.item
        if options.title:
            body["title"] = options.title
        if options.plan:
            body["plan"] = options.plan
        if options.input:
            body["inputs"] = _pairs(options.input, "--input")
        if options.assign:
            body["assignments"] = {
                step: resolve.assignee(client, who) for step, who in _pairs(options.assign, "--assign").items()
            }
        if options.skip:
            body["skip"] = options.skip
        run = client.start_playbook_run(namespace, name, cast(Any, body))
    resolve.remember_runs(context, [run])
    context.emit(
        run,
        render.lines(
            f"Started {run['id']} from {namespace}/{name}.", _calibration(run), render.table(_step_rows(run["steps"]))
        ),
    )
    return DONE


def register(commands: Commands) -> None:
    run = commands.group(
        "run",
        "progress runs: a goal, its steps, their evidence and an ETA from the real pace",
        examples=(
            'baton run start "EU heat pump brief" --steps "sources=1h; draft=2h after sources; review=30m after draft"',
            "baton run show run_01jfb0q4z6x8n2m4k6h8g0f2d4",
            'baton run note run_01jfb0q4z6x8n2m4k6h8g0f2d4 "reading the 2026 subsidy tables" --next draft',
        ),
    )
    ls = run.add("ls", "list runs", run_ls, read=True)
    ls.add_argument("--project")
    ls.add_argument(
        "--state",
        choices=["running", "blocked", "done", "ended", "orphaned"],
        help="only runs in that state; done: ended with nothing open; ended: ended with a reason while a step, a "
        "decision or an approval was still open",
    )
    ls.add_argument("--mine", action="store_true", help="only the runs you own")
    show = run.add("show", "one run with its steps and progress, and who ended it and why", run_show, read=True)
    show.add_argument("run")
    start = run.add("start", "start a run in this session", run_start)
    start.add_argument("goal")
    start.add_argument("--steps", help='the plan: "a=30m; b=1h after a"')
    start.add_argument("--estimate", help="the whole run, such as 2h")
    start.add_argument("--mode", choices=["auto", "guided"], default="auto")
    start.add_argument("--kind", metavar="<kind of work>")
    start.add_argument("--project")
    start.add_argument("--plan", metavar="P-…", help="the plan the run belongs to")
    end = run.add("end", "end a run (a reason when steps are open or approvals missing)", run_end)
    end.add_argument("run")
    end.add_argument("--reason")
    carry = run.add("carry", "move a run to another session of yours (after a restart)", run_carry)
    carry.add_argument("run")
    carry.add_argument("--session", help="the ses_ id (default: this session)")
    note = run.add("note", "an update while a step still runs; changes no step", run_note)
    note.add_argument("run")
    note.add_argument("text")
    note.add_argument("--next")
    add = run.add("add", "add steps found during the work", run_add)
    add.add_argument("run")
    add.add_argument("steps", help='"name=30m after other"')

    step = commands.group(
        "step",
        "a run's steps: start, close with evidence, checkpoint, resume, reassign and approve",
        examples=(
            "baton step start stp_01jfb0q4z6x8n2m4k6h8g0f2d4",
            'baton step close stp_01jfb0q4z6x8n2m4k6h8g0f2d4 --glyph ✓ --text "12 sources read, 4 cited"',
            'baton step checkpoint stp_01jfb0q4z6x8n2m4k6h8g0f2d4 --note "tables 1 to 3 done"',
        ),
    )
    for event, verb in (
        ("start", "start a step"),
        ("close", "close a step with its evidence"),
        ("block", "mark a step blocked, with a reason"),
        ("unblock", "unblock a step"),
        ("skip", "skip a step on purpose, with a reason"),
        ("reopen", "reopen a closed step, with a reason; the steps that used it are flagged for recheck"),
    ):
        parser = step.add(event, verb, step_transition)
        parser.add_argument("step", metavar="<stp_ id>")
        parser.add_argument("--run", help="the step's run_ id, when baton cannot find it")
        parser.add_argument("--reason")
        if event == "close":
            parser.add_argument("--outcome", help="one of the step's outcomes (default done)")
            parser.add_argument("--glyph", choices=["✓", "⚠", "✗"])
            parser.add_argument("--text", help="the evidence, in words")
            parser.add_argument("--result", action="append", default=[], metavar="<res_ id>")
    checkpoint = step.add(
        "checkpoint", "save where a step stands, so a crash or a new session resumes from it", step_checkpoint
    )
    checkpoint.add_argument("step", metavar="<stp_ id>")
    checkpoint.add_argument("--note", required=True)
    checkpoint.add_argument("--run")
    resume = step.add("resume", "resume a step in this session from its last checkpoint", step_resume)
    resume.add_argument("step", metavar="<stp_ id>")
    resume.add_argument("--run")
    reassign = step.add("reassign", "give a step to another person, team or agent", step_reassign)
    reassign.add_argument("step", metavar="<stp_ id>")
    reassign.add_argument("--to", required=True, metavar="<member email, mbr_ id or agt_ id>")
    reassign.add_argument("--reason", required=True)
    reassign.add_argument("--run")
    approve = step.add("approve", "approve a step's work, naming the checks you relied on", step_approve)
    approve.add_argument("step", metavar="<stp_ id>")
    approve.add_argument("--evidence", action="append", default=[], metavar="<chk_ or res_ id>")
    approve.add_argument("--reason")
    approve.add_argument("--run")

    playbook = commands.group(
        "playbook",
        "pinned, versioned procedures: market research, a document, a data analysis, a code change",
        examples=(
            "baton playbook list --item-type research",
            "baton playbook start market-research --project acme/market-study --title 'EU heat pumps' "
            "--input region=EU --assign sources=ana@acme.example",
        ),
    )
    listing = playbook.add("list", "the playbooks you may start", playbook_list, read=True)
    listing.add_argument("--item-type", metavar="<key>")
    listing.add_argument("--project")
    begin = playbook.add("start", "start a run from a playbook", playbook_start)
    begin.add_argument("name", metavar="<name or namespace/name>")
    begin.add_argument("--project", required=True)
    begin.add_argument("--item", help="the work item the run serves")
    begin.add_argument("--title", help="the title of a new item, when there is none yet")
    begin.add_argument("--plan", metavar="P-…")
    begin.add_argument("--input", action="append", default=[], metavar="k=v")
    begin.add_argument("--assign", action="append", default=[], metavar="<step>=<member or agent>")
    begin.add_argument("--skip", action="append", default=[], metavar="<optional step>")
    begin.add_argument("--mode", choices=["auto", "guided"], default="auto")
