"""Plans, who does what, take requests, the work board, and the rest of a work item's lifecycle.

Each command is a thin call of one operation (contracts/hooks.md, ADR 0044, ADR 0045). A unit of work is an item
(``DOC-…``, ``T-…``) or a step (``stp_…``); ``<who>`` is ``me``, an email, an ``mbr_``, ``agt_`` or ``lan_`` id, or a
team. Assignments, take requests, distributions, board moves and lock renewals are never buffered: while baton is
unreachable they change nothing and exit 5 (R54.9).
"""

from __future__ import annotations

import argparse
import hashlib
from collections.abc import Mapping
from typing import Any, cast

from baton_cli import render, resolve
from baton_cli.context import CONFLICT, DONE, CommandError, Context
from baton_cli.inputs import body_text, need_reason
from baton_cli.registry import Commands
from baton_sdk import BatonClient

_ITEM_EVENTS = ("release", "block", "unblock", "cancel", "reopen")
_STATES = ("backlog", "ready", "in_progress", "blocked", "in_review", "done", "canceled")


# Work items ------------------------------------------------------------------------------------------------


def task_event(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"event": options.action}
    if options.reason:
        body["reason"] = options.reason
    with context.client() as client:
        current = client.get_item(options.item)
        body["base_version"] = current["version"]
        item = client.transition_item(options.item, cast(Any, body))
    context.emit(item, f"{item['id']} is {item['state']} (version {item['version']}).")
    return DONE


def task_renew(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        item = client.renew_item_lock(options.item)
    lock = item.get("lock") or {}
    until = render.moment(cast(dict[str, Any], lock).get("expires_at"))
    context.emit(item, f"Renewed the lock on {item['id']}" + (f" until {until}." if until != "-" else "."))
    return DONE


def task_move_template(context: Context, options: argparse.Namespace) -> int:
    reason = need_reason(options.reason, "moving an item to another template version")
    with context.client() as client:
        current = client.get_item(options.item)
        template = str(current.get("template") or "")
        if not template:
            raise CommandError(f"{options.item} follows no template, so there is no version to move to")
        kind_and_name = template.split(":", 1)[1].rsplit("@", 1)[0]
        body: dict[str, Any] = {"template": f"org:{kind_and_name}@{options.version}", "reason": reason}
        item = client.move_item_template(options.item, cast(Any, body), version=current["version"])
    context.emit(item, f"{item['id']} now follows {item.get('template')}.")
    return DONE


def task_delegate(context: Context, options: argparse.Namespace) -> int:
    reason = need_reason(options.reason, "delegating an item")
    with context.client() as client:
        holder = resolve.assignee(client, options.to)
        current = client.get_item(options.item)
        to = next(iter(cast(dict[str, str], holder).values()))
        body: dict[str, Any] = {"to": to, "reason": reason, "base_version": current["version"]}
        item = client.delegate_item(options.item, cast(Any, body))
    context.emit(
        item, f"Delegated {item['id']} to {render.holder(item.get('assignee'), in_text=True)}; their inbox has it."
    )
    return DONE


def task_changelog(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        entries = list(client.iterate(client.list_item_changelog, item_id=options.item, as_of=options.as_of))
    rows = [
        [
            entry.get("version"),
            render.moment(entry.get("at")),
            entry.get("type"),
            render.dig(entry, "reason", "text"),
        ]
        for entry in entries
    ]
    context.emit({"items": entries}, render.table(rows) or f"No changes recorded for {options.item}.")
    return DONE


def task_reconcile(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.project_id(client, context, options.project)
        if options.apply:
            reason = need_reason(options.reason, "applying a reconcile")
            body: dict[str, Any] = {"reason": reason, "fix_locks": not options.close_merged_only}
            body["close_merged"] = not options.fix_locks_only
            report = client.apply_reconcile(project, cast(Any, body))
        else:
            report = client.get_reconcile_report(project)
    merged = report.get("open_on_merged_branch") or []
    text = render.lines(
        f"In progress without a lock: {', '.join(report.get('in_progress_without_lock') or []) or 'none'}",
        "Open on a merged branch: " + (", ".join(f"{entry['item']} ({entry['branch']})" for entry in merged) or "none"),
        "Same title: " + ("; ".join(", ".join(group) for group in report.get("duplicates") or []) or "none"),
    )
    context.emit(report, text)
    return DONE


# Plans -------------------------------------------------------------------------------------------------------


def _plan_line(plan: Any) -> list[object]:
    return [plan["id"], plan["kind"], plan["state"], f"v{plan['version']}", plan["title"]]


def plan_ls(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        filters: dict[str, Any] = {
            "project": resolve.optional_project(client, context, options.project) if options.project else None,
            "initiative": resolve.initiative_id(client, options.initiative),
            "kind": options.kind,
            "state": options.state,
            "q": options.q,
            "as_of": options.as_of,
        }
        plans = list(client.iterate(client.list_plans, **filters))
    context.emit({"items": plans}, render.table(_plan_line(plan) for plan in plans) or "No plans.")
    return DONE


def plan_show(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        plan = client.get_plan(options.plan, version=options.version, as_of=options.as_of)
    approved = plan.get("approved_version")
    header = render.lines(
        f"{plan['id']}  {plan['kind']}  {plan['state']}  version {plan['version']}  {plan['title']}",
        f"owner {render.name(plan.get('owner'))}" + (f" · approved version {approved}" if approved else ""),
        "the body changed without a revision" if plan.get("body_drift") else "",
    )
    body = render.dig(plan, "body", "text") or ""
    context.emit(plan, header + ("\n\n" + str(body) if body else ""))
    return DONE


def plan_new(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        body: dict[str, Any] = {"kind": options.kind, "title": options.title, "body": body_text(options.file)}
        if options.initiative:
            body["initiative"] = resolve.initiative_id(client, options.initiative)
        else:
            body["project"] = resolve.project_id(client, context, options.project)
        if options.reason:
            body["reason"] = options.reason
        plan = client.create_plan(cast(Any, body))
    context.emit(plan, f"Added {plan['id']} ({plan['kind']}, {plan['state']}, version {plan['version']}).")
    return DONE


def plan_revise(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"body": body_text(options.file), "reason": options.reason}
    if options.title:
        body["title"] = options.title
    with context.client() as client:
        version = options.base_version or client.get_plan(options.plan)["version"]
        plan = client.revise_plan(options.plan, cast(Any, body), version=version)
    reset = " It goes back to draft until it is approved again." if plan["state"] == "draft" and version else ""
    context.emit(plan, f"Revised {plan['id']}: version {plan['version']}.{reset}")
    return DONE


def plan_approve(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"version": options.version}
    if options.reason:
        body["reason"] = options.reason
    with context.client() as client:
        plan = client.approve_plan(options.plan, cast(Any, body))
    context.emit(plan, f"Approved version {options.version} of {plan['id']} ({plan['title']}).")
    return DONE


def plan_supersede(context: Context, options: argparse.Namespace) -> int:
    body = {"by": options.by, "reason": need_reason(options.reason, "superseding a plan")}
    with context.client() as client:
        plan = client.supersede_plan(options.plan, cast(Any, body))
    context.emit(plan, f"{plan['id']} is superseded by {options.by}; its open work moved there.")
    return DONE


def plan_revisions(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        revisions = list(client.iterate(client.list_plan_revisions, plan_id=options.plan, as_of=options.as_of))
    rows = [
        [revision.get("version"), render.moment(revision.get("at")), render.dig(revision, "reason", "text")]
        for revision in revisions
    ]
    context.emit({"items": revisions}, render.table(rows) or "No revisions.")
    return DONE


def plan_anchors(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        anchors = client.list_plan_anchors(options.plan, as_of=options.as_of)
    rows = [[anchor.get("anchor"), anchor.get("title") or anchor.get("text")] for anchor in cast(list[Any], anchors)]
    context.emit({"items": anchors}, render.table(rows) or "No requirement or acceptance criterion ids.")
    return DONE


def plan_verify_body(context: Context, options: argparse.Namespace) -> int:
    digest = hashlib.sha256(body_text(options.file).encode("utf-8")).hexdigest()
    with context.client() as client:
        result = client.verify_plan_body(options.plan, {"sha256": digest})
    same = bool(cast(dict[str, Any], result).get("matches"))
    text = (
        f"{options.file} is the recorded body of {options.plan}."
        if same
        else f"{options.file} differs from the recorded body of {options.plan}: revise the plan with a reason."
    )
    context.emit(result, text)
    return DONE if same else CONFLICT


def _units(client: BatonClient, plan: str, as_of: str | None) -> dict[str, Any]:
    page = client.get_plan_work(plan, as_of=as_of)
    work: dict[str, Any] = dict(page)
    units = list(page["units"])
    cursor = page.get("next_cursor")
    seen: set[str] = set()
    while cursor:
        if cursor in seen:
            raise CommandError("baton repeated a page cursor, so the plan's work cannot be read to its end")
        seen.add(cursor)
        more = client.get_plan_work(plan, as_of=as_of, cursor=cursor)
        units += more["units"]
        cursor = more.get("next_cursor")
    work["units"], work["next_cursor"] = units, None
    return work


def unit_rows(units: list[Any]) -> list[list[object]]:
    return [
        [
            unit["id"],
            unit["state"],
            render.holder(unit.get("responsible")),
            render.name(unit.get("accountable")),
            unit.get("due_date"),
            unit["title"],
        ]
        for unit in units
    ]


def plan_unit_rows(units: list[Any]) -> list[list[object]]:
    """Who does what: each unit with all four roles, its state, due date and capability (R26.10, R31.8)."""

    def holders(refs: list[Any] | None) -> str | None:
        return ", ".join(render.holder(ref) for ref in refs or []) or None

    return [
        [
            unit["id"],
            unit["state"],
            render.holder(unit.get("responsible")),
            render.name(unit.get("accountable")),
            holders(unit.get("consulted")),
            holders(unit.get("informed")),
            unit.get("due_date"),
            unit.get("capability"),
            unit["title"],
        ]
        for unit in units
    ]


def plan_work(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        if options.markdown and not context.as_json:
            context.out.write(client.get_plan_work_markdown(options.plan, as_of=options.as_of))
            return DONE
        work = _units(client, options.plan, options.as_of)
    plan, totals = work["plan"], work["totals"]
    head = f"{plan['id']}  {plan['title']}  owner {render.name(plan.get('owner'))}"
    columns = ["UNIT", "STATE", "RESPONSIBLE", "ACCOUNTABLE", "CONSULTED", "INFORMED", "DUE", "CAPABILITY", "TITLE"]
    rows = [columns, *plan_unit_rows(work["units"])]
    summary = (
        f"{render.counts(totals.get('by_state') or {})} · unassigned {totals['unassigned']} · overdue "
        f"{totals['overdue']} · blocked {totals['blocked']} · take requests waiting {totals['take_requests_waiting']}"
    )
    context.emit(work, render.lines(head, render.table(rows), summary))
    return DONE


def plan_add_remove(context: Context, options: argparse.Namespace) -> int:
    reason = need_reason(options.reason, "changing a plan's work")
    body: dict[str, Any] = {"reason": reason}
    items = [unit for unit in options.units if not unit.startswith("run_")]
    runs = [unit for unit in options.units if unit.startswith("run_")]
    if items:
        body["items"] = items
    if runs:
        body["runs"] = runs
    with context.client() as client:
        call = client.add_plan_work if options.plan_action == "add" else client.remove_plan_work
        work = call(options.plan, cast(Any, body))
    verb = "Added to" if options.plan_action == "add" else "Removed from"
    context.emit(work, f"{verb} {options.plan}: {', '.join(options.units)}. It holds {len(work['units'])} units.")
    return DONE


def plan_set(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {}
    with context.client() as client:
        plan = client.get_plan(options.plan)
        if options.owner:
            body["owner"] = resolve.member_id(client, options.owner)
            need_reason(options.reason, "a new owner")
        if options.open_to_take:
            body["open_to_take"] = options.open_to_take == "on"
        if options.accountable:
            body["default_accountable"] = (
                None if options.accountable == "owner" else resolve.member_id(client, options.accountable)
            )
        if options.milestone:
            project = plan.get("project")
            if not project:
                raise CommandError("an initiative's plan has no project milestones")
            body["milestone"] = resolve.milestone_id(client, project, options.milestone)
        if not body:
            raise CommandError("say what to change: --owner, --open-to-take, --accountable or --milestone")
        if options.reason:
            body["reason"] = options.reason
        settings = cast(dict[str, Any], plan.get("settings") or {})
        updated = client.update_plan_settings(options.plan, cast(Any, body), version=settings.get("version"))
    context.emit(updated, f"Changed the settings of {updated['id']}.")
    return DONE


def _parse_sets(client: BatonClient, sets: list[str]) -> dict[str, Any]:
    chosen: dict[str, Any] = {}
    for entry in sets:
        unit_id, separator, who = entry.partition("=")
        if not separator or not who:
            raise CommandError(f"--set {entry}: write it as <unit>=<who>")
        chosen[unit_id] = resolve.assignee(client, who)
    return chosen


def plan_distribute(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        preview = client.preview_distribution(
            options.plan, by=options.by, reassign_not_started=options.reassign_not_started or None
        )
        chosen = _parse_sets(client, options.set)
        rows = [
            [
                proposal["unit"]["id"],
                render.holder(proposal.get("current")),
                "->",
                _override(options.set, proposal["unit"]["id"]) or render.holder(proposal.get("proposed")),
                proposal.get("why"),
            ]
            for proposal in preview["units"]
            if proposal.get("offered")
        ]
        text = preview.get("message") or render.table(rows)
        if preview.get("remaining"):
            text += f"\n{preview['remaining']} more units wait for the next preview."
        if not options.apply:
            context.emit(preview, text + '\nNothing changed: add --apply --reason "…" to apply it.')
            return DONE
        if not preview["can_apply"]:
            raise CommandError("you may preview this distribution but not apply it: ask the plan's owner")
        changes: list[dict[str, Any]] = []
        for proposal in preview["units"]:
            unit = proposal["unit"]
            holder = chosen.get(unit["id"]) or _write(proposal.get("proposed"))
            if proposal.get("offered") and holder is not None:
                changes.append({"unit": unit["unit"], "responsible": holder})
        body = {
            "basis": preview["basis"],
            "changes": changes,
            "reason": need_reason(options.reason, "applying a distribution"),
        }
        result = client.apply_distribution(options.plan, cast(Any, body))
    warnings = [warning["text"] for warning in result.get("warnings") or []]
    context.emit(result, render.lines(f"Applied {result['applied']} assignments in {options.plan}.", *warnings))
    return DONE


def _override(sets: list[str], unit_id: str) -> str | None:
    """The holder ``--set <unit>=<who>`` names for ``unit_id``, as the person typed it."""
    for entry in sets:
        if entry.split("=", 1)[0] == unit_id:
            return entry.split("=", 1)[1]
    return None


def _write(ref: Any) -> dict[str, str] | None:
    """An AssigneeRef as the AssigneeWrite that names the same holder."""
    if not isinstance(ref, dict):
        return None
    fields = cast(dict[str, Any], ref)
    kind = fields.get("kind")
    if kind == "agent" and fields.get("agent"):
        return {"agent": fields["agent"]["id"]}
    if kind == "team" and fields.get("team"):
        return {"team": fields["team"]["id"]}
    if kind == "lane" and fields.get("lane"):
        return {"lane": fields["lane"]["id"]}
    if fields.get("member"):
        return {"member": fields["member"]["id"]}
    return None


# Who does what -----------------------------------------------------------------------------------------------


def work_assign(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {}
    with context.client() as client:
        if options.unassign:
            body["responsible"] = None
            need_reason(options.reason, "handing work back")
        elif options.to:
            body["responsible"] = resolve.assignee(client, options.to)
        if options.accountable:
            body["accountable"] = resolve.member_id(client, options.accountable)
        for flag, key in (
            ("consult", "consulted_add"),
            ("inform", "informed_add"),
            ("drop_consulted", "consulted_remove"),
            ("drop_informed", "informed_remove"),
        ):
            values = getattr(options, flag)
            if values:
                body[key] = [resolve.assignee(client, who) for who in values]
        if not body:
            raise CommandError("say what to change: --to, --unassign, --accountable, --consult or --inform")
        if options.reason:
            body["reason"] = options.reason
        kind, given = resolve.unit(options.unit)
        if kind == "item":
            version = client.get_item(given)["version"]
            result = client.assign_item(given, cast(Any, body), version=version)
        else:
            run, step = resolve.step_run(client, context, given, options.run)
            current = next(s for s in client.get_run(run)["steps"] if s["id"] == step)
            result = client.assign_step(run, step, cast(Any, body), version=current["version"])
    unit = cast(dict[str, Any], result.get("item") or result.get("step") or {})
    holder = render.holder(unit.get("assignee") or unit.get("responsible"))
    warnings = [warning["text"] for warning in result.get("warnings") or []]
    context.emit(result, render.lines(f"{options.unit}: responsible {holder}.", *warnings))
    return DONE


def work_mine(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.optional_project(client, context, options.project) if options.project else None
        units = list(
            client.iterate(
                client.list_assignments,
                holder="me",
                role=options.role,
                project=project,
                open=True,
                as_of=options.as_of,
            )
        )
    rows = [["UNIT", "STATE", "RESPONSIBLE", "ACCOUNTABLE", "DUE", "TITLE"], *unit_rows(units)]
    context.emit({"items": units}, render.table(rows) if units else "Nothing assigned to you.")
    return DONE


def work_take(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {}
    if options.for_ == "person":
        body["for"] = "person"
    elif options.for_ == "me" and context.in_agent_session():
        body["for"] = "self"
    if options.note:
        body["note"] = options.note
    with context.client() as client:
        kind, given = resolve.unit(options.unit)
        if kind == "item":
            result = client.take_item(given, cast(Any, body))
        else:
            run, step = resolve.step_run(client, context, given, options.run)
            result = client.take_step(run, step, cast(Any, body))
    if result["outcome"] == "taken":
        text = f"You have {result['unit']['id']} now."
    else:
        request = (result.get("request") or {}).get("id", "")
        said = [f"{render.name(result.get('decider'))} has your request."] + [
            f"{render.name(entry['member'])} is {'away' if entry['reason'] == 'away' else 'not on the project'}"
            + (f" until {render.day(entry.get('until'))}" if entry.get("until") else "")
            + "."
            for entry in result.get("passed_over") or []
        ]
        text = f"Asked to take {result['unit']['id']} (request {request}): " + " ".join(said)
    warnings = [warning["text"] for warning in result.get("warnings") or []]
    context.emit(result, render.lines(text, *warnings))
    return DONE


def work_answer(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        if options.answer == "accept":
            request = client.answer_request(options.request, {"accept": True})
        else:
            reason = need_reason(options.reason, "declining a take request")
            request = client.decline_request(options.request, {"reason": reason})
    context.emit(request, f"{request['id']} is {request['state']}.")
    return DONE


def _unit_of(request: Any) -> str:
    """The item or step asked for, as people name it: ``DOC-…`` or ``stp_…`` (the API's ``item:``/``step:`` unit)."""
    unit = str(render.dig(request, "take", "unit") or request.get("subject") or "")
    return unit.split(":", 1)[1] if unit.startswith(("item:", "step:")) else unit


def work_requests(context: Context, options: argparse.Namespace) -> int:
    direction = "sent" if options.mine else "received"
    with context.client() as client:
        requests = [
            request
            for request in client.iterate(client.list_requests, direction=direction, as_of=options.as_of)
            if request["kind"] == "take"
        ]
    rows = [
        [request["id"], request["state"], render.holder(request.get("from")), _unit_of(request)] for request in requests
    ]
    empty = (
        "You sent no take requests."
        if options.mine
        else "No take requests wait for your answer. The ones you sent: baton work requests --mine"
    )
    context.emit({"items": requests}, render.table(rows) or empty)
    return DONE


# The board ---------------------------------------------------------------------------------------------------

_LANES_BEYOND_HOLDERS = frozenset({"plan", "milestone", "priority"})
"""Groupings whose lanes name no holder: a card's line names its lane, then who holds the card."""


def _board_scope(client: BatonClient, context: Context, options: argparse.Namespace) -> dict[str, Any]:
    scope: dict[str, Any] = {}
    if getattr(options, "plan", None):
        scope["plan_board"] = options.plan
    elif getattr(options, "team", None):
        scope["team"] = resolve.team_id(client, options.team)
    elif getattr(options, "mine", False):
        scope["mine"] = True
    else:
        scope["project"] = resolve.project_id(client, context, getattr(options, "project", None))
    return scope


def board_show(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        filters = _board_scope(client, context, options)
        filters.update(
            by=options.by,
            responsible="unassigned" if options.unassigned else resolve.holder_filter(client, options.responsible),
            type=options.type,
            label=options.label,
            overdue=options.overdue or None,
            blocked=options.blocked or None,
            due_within_days=options.due_within,
            as_of=options.as_of,
        )
        if options.milestone:
            project = filters.get("project") or resolve.project_id(client, context, None)
            filters["milestone"] = resolve.milestone_id(client, project, options.milestone)
        if options.markdown and not context.as_json:
            context.out.write(client.get_board_markdown(**filters))
            return DONE
        board = client.get_board(**filters)
        cards: list[tuple[str, str | None, Mapping[str, Any]]] = []
        for lane in board["lanes"]:
            for cell in lane["cells"]:
                cards += [(cell["state"], lane["label"], card) for card in cell.get("cards") or []]
        if options.all:  # every card of each column, without its lane
            cards = []
            for column in board["columns"]:
                for card in client.iterate(client.list_board_cards, state=column["state"], **filters):
                    cards.append((column["state"], None, card))
    columns = " · ".join(
        f"{column['label']} {column['count']}"
        + (f" of {column['limit']}" if column.get("limit") else "")
        + (" (over its limit)" if column.get("over_limit") else "")
        for column in board["columns"]
    )
    labels = {column["state"]: column["label"] for column in board["columns"]}
    named = board.get("by") in _LANES_BEYOND_HOLDERS and not options.all
    rows = [
        [
            labels.get(state, state),
            *([lane] if named else []),
            render.holder(card.get("responsible")),
            card["id"],
            card["title"],
        ]
        for state, lane, card in cards
    ]
    text = render.lines(f"{board['scope']['label']}: {columns}", render.table(rows))
    if board.get("read_only"):
        text += f"\nread only: {board.get('read_only_reason') or 'you may not move cards here'}"
    context.emit(board if not options.all else {"board": board, "cards": [card for *_, card in cards]}, text)
    return DONE


def board_move(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {}
    with context.client() as client:
        if options.event:
            body["event"] = options.event
            if options.reason:
                body["reason"] = options.reason
        if options.unassign:
            body["responsible"] = None
            body["assignment_reason"] = need_reason(options.reason, "handing work back")
        elif options.to:
            body["responsible"] = resolve.assignee(client, options.to)
            if options.reason:
                body["assignment_reason"] = options.reason
        if options.after:
            body["after"] = options.after
        if options.before:
            body["before"] = options.before
        if not body:
            raise CommandError("say how to move it: --event, --to, --unassign, --after or --before")
        if "event" in body or "responsible" in body:
            body["base_version"] = client.get_item(options.item)["version"]
        result = client.move_item(options.item, cast(Any, body))
    item = result["item"]
    text = f"{item['id']} is {item['state']}, held by {render.holder(result['card'].get('responsible'), in_text=True)}."
    if result.get("take_request"):
        text = f"Asked to take {item['id']}: request {render.dig(result, 'take_request', 'id')}."
    warnings = [warning["text"] for warning in result.get("warnings") or []]
    context.emit(result, render.lines(text, *warnings))
    return DONE


def _limit(entry: str) -> tuple[str, int, int | None]:
    state, separator, value = entry.partition("=")
    if not separator or state not in _STATES[:-1]:
        raise CommandError(f"--set {entry}: write it as <state>=<n>[/<lane n>], a state of {', '.join(_STATES[:-1])}")
    limit, _, lane = value.partition("/")
    try:
        return state, int(limit), int(lane) if lane else None
    except ValueError as error:
        raise CommandError(f"--set {entry}: the limits are whole numbers") from error


def board_limits(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        scope = _board_scope(client, context, options)
        board = client.get_board(**scope)
        # The PUT replaces the whole set: every column keeps the limit and lane limit the board read (BoardLimitsPut).
        limits: dict[str, dict[str, Any]] = {
            column["state"]: {
                "state": column["state"],
                "limit": column["limit"],
                **({"lane_limit": per_lane} if (per_lane := column.get("lane_limit")) else {}),
            }
            for column in board["columns"]
            if column.get("limit") and column["state"] != "canceled"
        }
        for state in options.clear:
            limits.pop(state, None)
        for entry in options.set:
            state, limit, lane = _limit(entry)
            kept = limits.get(state, {}).get("lane_limit")
            limits[state] = {"state": state, "limit": limit, **({"lane_limit": lane or kept} if lane or kept else {})}
        body: dict[str, Any] = {"columns": [limits[state] for state in _STATES if state in limits]}
        if version := board.get("limits_version"):
            body["base_version"] = version
        query = {key: value for key, value in scope.items() if key in ("project", "plan_board", "team")}
        result = client.put_board_limits(cast(Any, body), **query)
    text = " · ".join(
        f"{column['state'].replace('_', ' ')} {column['limit']}"
        + (f"/{column.get('lane_limit')}" if column.get("lane_limit") else "")
        for column in result["columns"]
    )
    context.emit(result, f"WIP limits: {text or 'none'}.")
    return DONE


# Registration ------------------------------------------------------------------------------------------------


def register_task(actions: Commands) -> None:
    for event in _ITEM_EVENTS:
        parser = actions.add(event, f"{event} an item (a change of scope needs --reason)", task_event)
        parser.add_argument("item")
        parser.add_argument("--reason", help="why; at least 10 characters for a block, a cancel or a reopen")
    renew = actions.add("renew", "renew your lock on an item while you work on it", task_renew)
    renew.add_argument("item")
    move = actions.add(
        "move-template",
        "move an item to another version of its type's template in your organization",
        task_move_template,
        examples=("baton task move-template RES-k2v9q1m4p7xz --version 3 --reason 'adds the sources section'",),
    )
    move.add_argument("item")
    move.add_argument("--version", type=int, required=True, help="the template version to follow")
    move.add_argument("--reason", required=True)
    delegate = actions.add(
        "delegate",
        "hand an item to a teammate, a team or an agent; their inbox gets it with your reason",
        task_delegate,
        examples=(
            "baton task delegate DOC-4d2kq8m1x0ab --to ben@acme.example --reason 'Ben owns the pricing chapter'",
        ),
    )
    delegate.add_argument("item")
    delegate.add_argument("--to", required=True, metavar="<who>")
    delegate.add_argument("--reason", required=True)
    changelog = actions.add(
        "changelog", "every change of an item: version, time, change and reason", task_changelog, read=True
    )
    changelog.add_argument("item")
    reconcile = actions.add(
        "reconcile",
        "list items in progress without a lock, open items whose branch merged, and duplicates; --apply fixes them",
        task_reconcile,
    )
    reconcile.add_argument("--project")
    reconcile.add_argument("--apply", action="store_true")
    reconcile.add_argument("--fix-locks-only", action="store_true", help="with --apply: only move unlocked items back")
    reconcile.add_argument("--close-merged-only", action="store_true", help="with --apply: only close merged items")
    reconcile.add_argument("--reason")


def register(commands: Commands) -> None:
    plan = commands.group(
        "plan",
        "plans, specs, research briefs and decisions: write, revise, approve, and decide who does their work",
        examples=(
            "baton plan new 'EU heat pump market brief' --kind plan --file brief.md --project acme/market-study",
            "baton plan approve P-ii8hy6i0cnzb --version 3",
            "baton plan work P-ii8hy6i0cnzb --markdown",
            "baton plan distribute P-ii8hy6i0cnzb --by capability,load --apply --reason 'first split of the brief'",
        ),
    )
    ls = plan.add("ls", "list plans", plan_ls, read=True)
    ls.add_argument("--project")
    ls.add_argument("--initiative", help="an initiative's slug or ini_ id")
    ls.add_argument("--kind", choices=["plan", "spec", "spike", "bugfix", "adr", "doc"])
    ls.add_argument("--state", choices=["draft", "approved", "superseded"])
    ls.add_argument("--q", help="words in the title or body")
    show = plan.add("show", "one plan with its body", plan_show, read=True)
    show.add_argument("plan", help="P-… id")
    show.add_argument("--version", type=int, help="an older version")
    new = plan.add("new", "add a plan from a file of Markdown", plan_new)
    new.add_argument("title")
    new.add_argument("--kind", required=True, choices=["plan", "spec", "spike", "bugfix", "adr", "doc"])
    new.add_argument("--file", required=True, help="the body: a Markdown file, or - for standard input")
    new.add_argument("--project")
    new.add_argument("--initiative", help="for an initiative's plan: its slug or ini_ id")
    new.add_argument("--reason")
    revise = plan.add("revise", "record a new version of a plan's body, with a reason", plan_revise)
    revise.add_argument("plan")
    revise.add_argument("--file", required=True, help="the new body, or - for standard input")
    revise.add_argument("--reason", required=True)
    revise.add_argument("--title")
    revise.add_argument("--base-version", type=int, help="the version you edited (default: the current one)")
    approve = plan.add("approve", "approve one version of a plan", plan_approve)
    approve.add_argument("plan")
    approve.add_argument("--version", type=int, required=True, help="the version you read and approve")
    approve.add_argument("--reason")
    supersede = plan.add("supersede", "replace a plan with another; its open work moves there", plan_supersede)
    supersede.add_argument("plan")
    supersede.add_argument("--by", required=True, help="the P-… id of the plan that replaces it")
    supersede.add_argument("--reason", required=True)
    revisions = plan.add("revisions", "every revision of a plan, with its reason", plan_revisions, read=True)
    revisions.add_argument("plan")
    anchors = plan.add(
        "anchors", "the requirement (R4) and acceptance criterion (AC-12) ids in a plan", plan_anchors, read=True
    )
    anchors.add_argument("plan")
    verify = plan.add(
        "verify-body", "check that a file holds a plan's recorded body (exit 3 when it differs)", plan_verify_body
    )
    verify.add_argument("plan")
    verify.add_argument("--file", required=True)
    work = plan.add(
        "work", "who does what: every item and step of a plan with its roles", plan_work, read=True, markdown=True
    )
    work.add_argument("plan")
    for name, verb in (("add", "add items or runs to a plan"), ("remove", "take items or runs out of a plan")):
        change = plan.add(name, verb, plan_add_remove)
        change.add_argument("plan")
        change.add_argument("units", nargs="+", metavar="<item or run_ id>")
        change.add_argument("--reason", required=True)
    settings = plan.add("set", "change a plan's owner, open to take, default accountable or milestone", plan_set)
    settings.add_argument("plan")
    settings.add_argument("--owner", metavar="<member>", help="needs --reason")
    settings.add_argument("--open-to-take", choices=["on", "off"])
    settings.add_argument("--accountable", metavar="<member or owner>")
    settings.add_argument("--milestone", metavar="<name or mst_ id>")
    settings.add_argument("--reason")
    distribute = plan.add(
        "distribute", "propose who takes a plan's unassigned work; --apply makes the change", plan_distribute
    )
    distribute.add_argument("plan")
    distribute.add_argument("--by", required=True, choices=["hand", "capability", "load", "capability,load"])
    distribute.add_argument("--reassign-not-started", action="store_true")
    distribute.add_argument("--set", action="append", default=[], metavar="<unit>=<who>", help="override one proposal")
    distribute.add_argument("--apply", action="store_true")
    distribute.add_argument("--reason")

    work_group = commands.group(
        "work",
        "who does what: assign work, see yours, ask to take work and answer take requests",
        examples=(
            "baton work mine --role accountable",
            "baton work assign DOC-4d2kq8m1x0ab --to ana@acme.example --consult team:Research",
            "baton work take stp_01jfb0q4z6x8n2m4k6h8g0f2d4 --note 'I have the survey data'",
        ),
    )
    assign = work_group.add(
        "assign", "change the responsible, accountable, consulted or informed of an item or a step", work_assign
    )
    assign.add_argument("unit", metavar="<item or stp_ id>")
    who = assign.add_mutually_exclusive_group()
    who.add_argument("--to", metavar="<who>")
    who.add_argument("--unassign", action="store_true", help="hand your own work back (needs --reason)")
    assign.add_argument("--accountable", metavar="<member>")
    for flag in ("consult", "inform", "drop-consulted", "drop-informed"):
        assign.add_argument(f"--{flag}", action="append", default=[], metavar="<who>")
    assign.add_argument("--reason")
    assign.add_argument("--run", help="the step's run_ id, when baton cannot find it")
    mine = work_group.add("mine", "the work you hold a role on", work_mine, read=True)
    mine.add_argument("--role", choices=["responsible", "accountable", "consulted", "informed"])
    mine.add_argument("--project")
    take = work_group.add("take", "take an item or a step, or ask whoever decides", work_take)
    take.add_argument("unit", metavar="<item or stp_ id>")
    take.add_argument(
        "--for", dest="for_", choices=["me", "person"], help="inside an agent session: for the agent or its person"
    )
    take.add_argument("--note")
    take.add_argument("--run", help="the step's run_ id, when baton cannot find it")
    answer = work_group.add("answer", "accept or decline a take request", work_answer)
    answer.add_argument("request", metavar="<req_ id>")
    answer.add_argument("answer", choices=["accept", "decline"])
    answer.add_argument("--reason", help="required to decline: the requester sees it")
    requests = work_group.add(
        "requests", "take requests waiting for you, or the ones you sent", work_requests, read=True
    )
    direction = requests.add_mutually_exclusive_group()
    direction.add_argument(
        "--to-me", action="store_true", help="the requests that wait for your answer, as the decider (the default)"
    )
    direction.add_argument("--mine", action="store_true", help="the requests you sent, such as with baton work take")

    board = commands.add(
        "board",
        "the work board of a project, a plan, a team or your own work",
        board_show,
        read=True,
        markdown=True,
        examples=(
            "baton board --project acme/market-study --by person",
            "baton board --plan P-ii8hy6i0cnzb --overdue",
            "baton board move DOC-4d2kq8m1x0ab --event submit",
            "baton board limits --project acme/market-study --set in_progress=4/2",
        ),
    )
    _board_options(board)
    board.add_argument("--by", choices=["none", "person", "agent", "team", "plan", "milestone", "priority"])
    holder = board.add_mutually_exclusive_group()
    holder.add_argument("--responsible", metavar="<who>")
    holder.add_argument("--unassigned", action="store_true")
    board.add_argument("--milestone", metavar="<name or mst_ id>")
    board.add_argument("--type", help="an item type key")
    board.add_argument("--label")
    board.add_argument("--overdue", action="store_true")
    board.add_argument("--blocked", action="store_true")
    board.add_argument("--due-within", type=int, metavar="<days>")
    board.add_argument("--all", action="store_true", help="every card, not only the first of each cell")
    board_actions = Commands(board.add_subparsers(dest="board_action", metavar="<action>"), commands.common)
    move = board_actions.add("move", "move a card: to another column, another person, or another place", board_move)
    move.add_argument("item")
    move.add_argument(
        "--event",
        choices=[
            "refine",
            "defer",
            "start",
            "release",
            "block",
            "unblock",
            "submit",
            "request_changes",
            "done",
            "cancel",
            "reopen",
        ],
    )
    who_move = move.add_mutually_exclusive_group()
    who_move.add_argument("--to", metavar="<who>")
    who_move.add_argument("--unassign", action="store_true")
    place = move.add_mutually_exclusive_group()
    place.add_argument("--after", metavar="<item>")
    place.add_argument("--before", metavar="<item>")
    move.add_argument("--reason")
    limits = board_actions.add(
        "limits",
        "set or clear the work in progress limits of a board's columns; the others keep theirs",
        board_limits,
        examples=(
            "baton board limits --project acme/market-study --set in_progress=4/2",
            "baton board limits --project acme/market-study --clear in_review --set in_review=3",
        ),
    )
    _board_options(limits, mine=False)
    limits.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="<state>=<n>[/<lane n>]",
        help="a column's limit, and its limit per lane; without /<lane n> the column keeps its lane limit",
    )
    limits.add_argument(
        "--clear",
        action="append",
        default=[],
        metavar="<state>",
        help="remove a column's limits; applied before --set, so --clear X --set X=<n> drops X's lane limit",
    )


def _board_options(parser: argparse.ArgumentParser, *, mine: bool = True) -> None:
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--project")
    scope.add_argument("--plan", metavar="P-…")
    scope.add_argument("--team", metavar="<team>")
    if mine:
        scope.add_argument("--mine", action="store_true")
