"""Projects, milestones, handoff notes, initiatives, sources and corpora, teams, your own work profile, your agents
and the organization's surfaces (R21, R22, R42, R58, R59, ADR 0042, ADR 0045).

Project, milestone, team, capacity and away commands change what only a person changes: they need the device or
admin token, outside any agent session, and are never buffered while baton is unreachable (hooks.md).
"""

from __future__ import annotations

import argparse
import datetime as dt
from typing import Any, cast

from baton_cli import render, resolve
from baton_cli.context import DONE, CommandError, Context
from baton_cli.inputs import body_text, need_reason
from baton_cli.registry import Commands
from baton_sdk import BatonClient

_SURFACES = {"claude-connectors": "claude_connectors", "chatgpt-app": "chatgpt_app", "api-tokens": "api_tokens"}


def _project_row(project: Any) -> list[object]:
    return [project["key"], project["status"], project["priority"], render.name(project.get("team")), project["name"]]


def _handover(preview: Any) -> str:
    people = render.items(preview, "people")
    if not people:
        return "No open work changes hands."
    rows = [
        [
            render.name(person.get("member")),
            f"{len(render.items(person, 'items'))} items",
            f"{len(render.items(person, 'locks'))} locks",
            f"{len(render.items(person, 'claims'))} claims",
            f"{len(render.items(person, 'running_steps'))} running steps",
        ]
        for person in people
    ]
    return "This work changes hands:\n" + render.table(rows)


# Projects and milestones -------------------------------------------------------------------------------------


def project_ls(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        team = resolve.team_id(client, options.team) if options.team else None
        projects = list(client.iterate(client.list_projects, status=options.status, team=team, as_of=options.as_of))
    context.emit({"items": projects}, render.table(_project_row(p) for p in projects) or "No projects.")
    return DONE


def project_show(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = client.get_project(resolve.project_id(client, context, options.project), as_of=options.as_of)
    text = render.lines(
        f"{project['key']}  {project['name']}",
        f"status {project['status']} · priority {project['priority']} · team {render.name(project.get('team'))}"
        f" · your role {project.get('your_role') or 'none'}",
    )
    context.emit(project, text)
    return DONE


def project_create(context: Context, options: argparse.Namespace) -> int:
    context.require_person("baton project create")
    with context.client() as client:
        body: dict[str, Any] = {"key": options.key, "name": options.name or options.key.rsplit("/", 1)[-1]}
        body["team"] = resolve.team_id(client, options.team)
        if options.time_zone:
            body["time_zone"] = options.time_zone
        if options.visibility:
            body["visibility"] = options.visibility
        project = client.create_project(cast(Any, body))
    context.emit(project, f"Created project {project['key']} for team {render.name(project.get('team'))}.")
    return DONE


def project_set(context: Context, options: argparse.Namespace) -> int:
    context.require_person("baton project set")
    body: dict[str, Any] = {}
    for flag, key in (
        ("status", "status"),
        ("priority", "priority"),
        ("time_zone", "time_zone"),
        ("visibility", "visibility"),
        ("default_type", "default_item_type"),
        ("name", "name"),
    ):
        value = getattr(options, flag)
        if value:
            body[key] = value
    if options.open_to_take:
        body["open_to_take_default"] = options.open_to_take == "on"
    if options.visibility or options.team:
        body["reason"] = need_reason(options.reason, "a change of visibility or team")
    elif options.reason:
        body["reason"] = options.reason
    with context.client() as client:
        project = resolve.project_id(client, context, options.project)
        if options.team:
            if not options.work_to:
                raise CommandError("moving a project to another team needs --work-to <member> for the open work")
            team = resolve.team_id(client, options.team)
            body["team"] = team
            body["work_to"] = resolve.member_id(client, options.work_to)
            context.warn(_handover(client.preview_project_move(project, team=team)))
        if not body or set(body) == {"reason"}:
            raise CommandError("say what to change: --status, --priority, --time-zone, --visibility, --team, …")
        version = client.get_project(project)["version"]
        updated = client.update_project(project, cast(Any, body), version=version)
    context.emit(updated, f"Changed {updated['key']} (version {updated['version']}).")
    return DONE


def project_archive(context: Context, options: argparse.Namespace) -> int:
    context.require_person(f"baton project {options.project_action}")
    reason = need_reason(options.reason, f"{options.project_action} of a project")
    with context.client() as client:
        project = resolve.project_id(client, context, options.project)
        call = client.archive_project if options.project_action == "archive" else client.unarchive_project
        updated = call(project, {"reason": reason})
    state = "archived: read only, no new claims" if updated.get("archived") else "active again"
    context.emit(updated, f"{updated['key']} is {state}.")
    return DONE


def project_overview(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.project_id(client, context, options.project)
        if options.markdown and not context.as_json:
            context.out.write(client.report_project_overview_markdown(project=project, as_of=options.as_of))
            return DONE
        overview = client.report_project_overview(project=project, as_of=options.as_of)
    milestones = [
        [m.get("name"), m.get("due_date"), f"{m.get('items_done')} of {m.get('items_total')} done"]
        for m in cast(list[Any], overview["milestones"])
    ]
    text = render.lines(
        f"{render.name(overview['project'])}",
        f"open: {render.counts(cast(dict[str, Any], overview['open_by_state']))}",
        f"unassigned {overview['unassigned_items']} items, {overview['unassigned_steps']} steps · overdue "
        f"{overview['overdue_items']} · blocked {overview['blocked_items']} · take requests waiting "
        f"{len(overview['take_requests_waiting'])} · live sessions {overview['live_sessions']}",
        render.table(milestones),
    )
    context.emit(overview, text)
    return DONE


def project_members(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        grants = client.list_project_grants(resolve.project_id(client, context, options.project), as_of=options.as_of)
    rows = [[render.name(grant["member"]), grant["role"]] for grant in cast(list[Any], grants)]
    context.emit({"items": grants}, render.table(rows) or "No one holds a role here yet.")
    return DONE


def _milestone_row(milestone: Any) -> list[object]:
    return [
        milestone["id"],
        milestone["state"],
        milestone.get("due_date"),
        f"{milestone['items_done']} of {milestone['items_total']} done",
        milestone["name"],
    ]


def milestone_add(context: Context, options: argparse.Namespace) -> int:
    context.require_person("baton milestone add")
    body: dict[str, Any] = {"name": options.name}
    if options.due:
        body["due_date"] = _date(options.due)
    if options.description:
        body["description"] = options.description
    with context.client() as client:
        milestone = client.create_milestone(resolve.project_id(client, context, options.project), cast(Any, body))
    context.emit(milestone, f"Added milestone {milestone['name']} ({milestone['id']}).")
    return DONE


def _milestone(client: BatonClient, context: Context, options: argparse.Namespace) -> str:
    if options.milestone.startswith("mst_"):
        return options.milestone
    return resolve.milestone_id(client, resolve.project_id(client, context, options.project), options.milestone)


def milestone_set(context: Context, options: argparse.Namespace) -> int:
    context.require_person("baton milestone set")
    body: dict[str, Any] = {}
    if options.name:
        body["name"] = options.name
    if options.due:
        body["due_date"] = None if options.due == "none" else _date(options.due)
    if options.description:
        body["description"] = options.description
    if not body:
        raise CommandError("say what to change: --name, --due or --description")
    with context.client() as client:
        milestone = _milestone(client, context, options)
        version = client.get_milestone(milestone)["version"]
        updated = client.update_milestone(milestone, cast(Any, body), version=version)
    context.emit(updated, f"Changed milestone {updated['name']}.")
    return DONE


def milestone_transition(context: Context, options: argparse.Namespace) -> int:
    event = options.milestone_action
    context.require_person(f"baton milestone {event}")
    body: dict[str, Any] = {"event": event}
    if event in ("cancel", "reopen"):
        body["reason"] = need_reason(options.reason, f"{event} of a milestone")
    elif options.reason:
        body["reason"] = options.reason
    with context.client() as client:
        milestone = _milestone(client, context, options)
        body["base_version"] = client.get_milestone(milestone)["version"]
        updated = client.transition_milestone(milestone, cast(Any, body))
    context.emit(updated, f"Milestone {updated['name']} is {updated['state']}.")
    return DONE


def milestone_ls(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.project_id(client, context, options.project)
        milestones = list(
            client.iterate(client.list_milestones, project_id=project, state=options.state, as_of=options.as_of)
        )
    context.emit({"items": milestones}, render.table(_milestone_row(m) for m in milestones) or "No milestones.")
    return DONE


def _date(text: str) -> str:
    try:
        return dt.date.fromisoformat(text).isoformat()
    except ValueError as error:
        raise CommandError(f"{text}: write a date as YYYY-MM-DD") from error


# Handoff notes -----------------------------------------------------------------------------------------------


def note_show(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.project_id(client, context, options.project)
        if options.markdown and not context.as_json:
            context.out.write(client.get_note_markdown(project, as_of=options.as_of))
            return DONE
        note = client.get_note(project, as_of=options.as_of)
    parts = [
        f"## {section.get('title') or section['section'].replace('_', ' ')} (version {section['version']})\n"
        f"{render.dig(section, 'text', 'text') or ''}"
        for section in note["sections"]
    ]
    context.emit(note, "\n\n".join(parts) or "The note is empty.")
    return DONE


def _section_text(options: argparse.Namespace) -> str:
    if options.text is not None:
        return str(options.text)
    if options.file:
        return body_text(options.file)
    raise CommandError('give the section\'s text: --text "…" or --file <path>')


def note_set(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"text": _section_text(options), "reason": options.reason}
    if options.title:
        body["title"] = options.title
    with context.client() as client:
        project = resolve.project_id(client, context, options.project)
        version = options.base_version
        if version is None:
            current = [s for s in client.get_note(project)["sections"] if s["section"] == options.section]
            version = current[0]["version"] if current else None
        section = client.update_note_section(project, options.section, cast(Any, body), version=version)
    context.emit(section, f"Saved the section {section['section']} (version {section['version']}).")
    return DONE


# Initiatives -------------------------------------------------------------------------------------------------


def _initiative(client: BatonClient, given: str) -> str:
    return cast(str, resolve.initiative_id(client, given))


def initiative_ls(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        initiatives = list(client.iterate(client.list_initiatives, status=options.status, as_of=options.as_of))
    rows = [[i["slug"], i["status"], f"{len(i['workstreams'])} projects", i["name"]] for i in initiatives]
    context.emit({"items": initiatives}, render.table(rows) or "No initiatives.")
    return DONE


def initiative_show(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        initiative = client.get_initiative(_initiative(client, options.initiative), as_of=options.as_of)
    streams = [
        [render.name(w.get("project")), w.get("state"), render.name(w.get("owner")), render.dig(w, "next_step", "text")]
        for w in cast(list[Any], initiative["workstreams"])
    ]
    risks = [
        [r.get("id"), r.get("status"), f"{r.get('likelihood')}/{r.get('impact')}", r.get("title")]
        for r in cast(list[Any], initiative["risks"])
    ]
    text = render.lines(
        f"{initiative['slug']}  {initiative['status']}  {initiative['name']}",
        f"goal: {render.dig(initiative, 'goal', 'text')}" if initiative.get("goal") else "",
        "workstreams:\n" + render.table(streams) if streams else "",
        "risks:\n" + render.table(risks) if risks else "",
    )
    context.emit(initiative, text)
    return DONE


def initiative_create(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"slug": options.slug, "name": options.name}
    for flag in ("goal", "scope_in", "scope_out"):
        if getattr(options, flag):
            body[flag] = getattr(options, flag)
    with context.client() as client:
        body["projects"] = [resolve.project_id(client, context, key) for key in options.project]
        initiative = client.create_initiative(cast(Any, body))
    context.emit(initiative, f"Created initiative {initiative['slug']} with {len(options.project)} projects.")
    return DONE


def initiative_set(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"reason": need_reason(options.reason, "a change of an initiative")}
    for flag in ("name", "status", "goal", "scope_in", "scope_out", "current_state"):
        if getattr(options, flag):
            body[flag] = getattr(options, flag)
    with context.client() as client:
        initiative = _initiative(client, options.initiative)
        version = client.get_initiative(initiative)["version"]
        updated = client.update_initiative(initiative, cast(Any, body), version=version)
    context.emit(updated, f"Changed initiative {updated['slug']} (version {updated['version']}).")
    return DONE


def initiative_join(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        initiative = _initiative(client, options.initiative)
        project = resolve.project_id(client, context, options.project)
        if options.initiative_action == "join":
            body: dict[str, Any] = {"project": project, "reason": need_reason(options.reason, "joining an initiative")}
            stream = client.join_initiative(initiative, cast(Any, body))
            context.emit(stream, f"{options.project} joined {options.initiative}.")
        else:
            client.leave_initiative(initiative, project)
            context.emit({"left": True}, f"{options.project} left {options.initiative}.")
    return DONE


def initiative_workstream(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"state": options.state}
    if options.next:
        body["next_step"] = options.next
    if options.reason:
        body["reason"] = options.reason
    with context.client() as client:
        if options.owner:
            body["owner"] = resolve.member_id(client, options.owner)
        initiative = _initiative(client, options.initiative)
        project = resolve.project_id(client, context, options.project)
        current = [
            w for w in client.get_initiative(initiative)["workstreams"] if render.dig(w, "project", "id") == project
        ]
        version = cast(Any, current[0]).get("version") if current else None
        stream = client.put_workstream(initiative, project, cast(Any, body), version=version)
    context.emit(stream, f"Workstream of {options.project} is {options.state}.")
    return DONE


def initiative_section(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"text": _section_text(options), "reason": options.reason}
    if options.title:
        body["title"] = options.title
    with context.client() as client:
        initiative = _initiative(client, options.initiative)
        sections = client.get_initiative(initiative).get("sections") or []
        current = [s for s in cast(list[Any], sections) if s.get("section") == options.section]
        version = current[0].get("version") if current else None
        section = client.update_initiative_section(initiative, options.section, cast(Any, body), version=version)
    context.emit(section, f"Saved the section {section['section']} (version {section['version']}).")
    return DONE


def initiative_contract(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {
        "kind": options.kind,
        "name": options.name,
        "version_label": options.version_label,
    }
    if options.description:
        body["description"] = options.description
    if options.reason:
        body["reason"] = options.reason
    with context.client() as client:
        initiative = _initiative(client, options.initiative)
        body["owner_project"] = resolve.project_id(client, context, options.owner_project)
        if options.contract:
            contract = client.update_initiative_contract(initiative, options.contract, cast(Any, body))
        else:
            contract = client.create_initiative_contract(initiative, cast(Any, body))
    context.emit(contract, f"Recorded the {options.kind} contract {options.name} {options.version_label}.")
    return DONE


def initiative_risk(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"title": options.title, "likelihood": options.likelihood, "impact": options.impact}
    if options.status:
        body["status"] = options.status
    if options.mitigation:
        body["mitigation"] = options.mitigation
    if options.reason:
        body["reason"] = options.reason
    with context.client() as client:
        initiative = _initiative(client, options.initiative)
        if options.risk:
            risk = client.update_risk(initiative, options.risk, cast(Any, body))
        else:
            risk = client.create_risk(initiative, cast(Any, body))
    context.emit(risk, f"Recorded the risk {risk.get('id')}: {options.title}.")
    return DONE


# Sources and corpora -----------------------------------------------------------------------------------------


def _prefix(text: str | None) -> str | None:
    """A part prefix as a wire path: forward slashes, no leading or trailing slash, whatever the platform."""
    if text is None:
        return None
    return "/".join(part for part in text.replace("\\", "/").split("/") if part and part != ".")


def source_bind(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"url": options.address, "kind": options.kind}
    prefix = _prefix(options.prefix)
    if prefix:
        body["path_prefix"] = prefix
    for flag, key in (("provider", "provider"), ("name", "name"), ("base_uri", "base_uri")):
        if getattr(options, flag):
            body[key] = getattr(options, flag)
    with context.client() as client:
        binding = client.bind_source(resolve.project_id(client, context, options.project), cast(Any, body))
    source = binding["source"]
    part = f" (part {binding['path_prefix']})" if binding.get("path_prefix") else ""
    context.emit(binding, f"Bound {source['display_url']}{part} as {binding['id']}.")
    return DONE


def source_unbind(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        client.unbind_source(resolve.project_id(client, context, options.project), options.binding)
    context.emit({"binding": options.binding, "unbound": True}, f"Unbound {options.binding}.")
    return DONE


def source_ls(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        bindings = client.list_bindings(resolve.project_id(client, context, options.project), as_of=options.as_of)
    rows = [
        [b["id"], b["source"]["kind"], b["source"]["display_url"], b.get("path_prefix") or None]
        for b in cast(list[Any], bindings)
    ]
    context.emit({"items": bindings}, render.table(rows) or "No sources: bind one with baton source bind.")
    return DONE


def corpus_add(context: Context, options: argparse.Namespace) -> int:
    if bool(options.uri) == bool(options.result):
        raise CommandError("give the entry as a URI or as --result <res_ id>, one of them")
    retrieved = options.retrieved or dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    body: dict[str, Any] = {"title": options.title, "retrieved_at": retrieved}
    if options.uri:
        body["uri"] = options.uri
    else:
        body["result"] = options.result
    with context.client() as client:
        source = resolve.corpus_source(client, context, options.corpus, options.project)
        entry = client.add_corpus_entry(source, cast(Any, body))
    context.emit(entry, f"Added {entry['id']} to {options.corpus} (corpus version {entry['added_in_version']}).")
    return DONE


def corpus_remove(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        source = resolve.corpus_source(client, context, options.corpus, options.project)
        client.remove_corpus_entry(source, options.entry)
    context.emit({"entry": options.entry, "removed": True}, f"Removed {options.entry} from {options.corpus}.")
    return DONE


def corpus_ls(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        source = resolve.corpus_source(client, context, options.corpus, options.project)
        entries = list(
            client.iterate(
                client.list_corpus_entries, source_id=source, corpus_version=options.version, as_of=options.as_of
            )
        )
    rows = [[e["id"], render.moment(e["retrieved_at"]), e.get("uri") or e.get("result"), e["title"]] for e in entries]
    context.emit({"items": entries}, render.table(rows) or f"{options.corpus} has no entries.")
    return DONE


# Teams, you and your agents ----------------------------------------------------------------------------------


def team_ls(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        teams = list(client.iterate(client.list_teams, as_of=options.as_of))
    rows = [[t["id"], "archived" if t["archived"] else "active", t["name"]] for t in teams]
    context.emit({"items": teams}, render.table(rows) or "No teams.")
    return DONE


def team_show(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        team = resolve.team_id(client, options.team)
        if options.markdown and not context.as_json:
            context.out.write(client.report_team_markdown(team=team, as_of=options.as_of))
            return DONE
        view = client.report_team(team=team, as_of=options.as_of)
    rows: list[list[object]] = []
    for row in view["rows"]:
        load = render.fields(row, "load")
        away = render.dig(row, "availability", "until") if render.dig(row, "availability", "away") else None
        rows.append(
            [
                render.name(row["member"]),
                row["role"],
                f"{load.get('open', 0)} of {load.get('capacity', 0)}",
                f"away until {away}" if away else "available",
                ", ".join(row["capabilities"]) or None,
            ]
        )
    context.emit(view, render.lines(f"Team {render.name(view['team'])}", render.table(rows)))
    return DONE


def team_create(context: Context, options: argparse.Namespace) -> int:
    context.require_person("baton team create")
    with context.client() as lookup:
        leads = [resolve.member_id(lookup, lead) for lead in options.lead]
    body: dict[str, Any] = {"name": options.name}
    if leads:
        body["leads"] = leads
    with context.client(admin=True) as client:
        team = client.create_team(cast(Any, body))
    context.emit(team, f"Created team {team['name']} ({team['id']}).")
    return DONE


def team_set(context: Context, options: argparse.Namespace) -> int:
    context.require_person("baton team set")
    body: dict[str, Any] = {}
    if options.name:
        body["name"] = options.name
    if options.archive:
        body["archived"] = True
    if not body:
        raise CommandError("say what to change: --name or --archive")
    with context.client() as lookup:
        team = resolve.team_id(lookup, options.team)
        version = lookup.get_team(team)["version"]
    with context.client(admin=True) as client:
        updated = client.update_team(team, cast(Any, body), version=version)
    context.emit(updated, f"Team {updated['name']} is {'archived' if updated['archived'] else 'active'}.")
    return DONE


def team_add(context: Context, options: argparse.Namespace) -> int:
    context.require_person("baton team add")
    with context.client() as lookup:
        team = resolve.team_id(lookup, options.team)
        member = resolve.member_id(lookup, options.member)
    with context.client(admin=True) as client:
        added = client.add_team_member(team, member, {"role": "lead" if options.lead else "member"})
    context.emit(added, f"{options.member} is a {'lead' if options.lead else 'member'} of {options.team}.")
    return DONE


def team_remove(context: Context, options: argparse.Namespace) -> int:
    context.require_person("baton team remove")
    body: dict[str, Any] = {"reason": need_reason(options.reason, "removing a team member")}
    with context.client() as lookup:
        team = resolve.team_id(lookup, options.team)
        member = resolve.member_id(lookup, options.member)
        if options.work_to:
            body["work_to"] = resolve.member_id(lookup, options.work_to)
    with context.client(admin=True) as client:
        context.warn(_handover(client.preview_team_member_removal(team, member)))
        client.remove_team_member(team, member, cast(Any, body))
    context.emit({"team": team, "member": member, "removed": True}, f"{options.member} left {options.team}.")
    return DONE


def me_capacity(context: Context, options: argparse.Namespace) -> int:
    context.require_person("baton me capacity")
    body: dict[str, Any] = {"capacity": options.capacity}
    if options.capabilities is not None:
        body["capabilities"] = _list(options.capabilities)
    with context.client() as client:
        me = resolve.me(client)
        version = client.get_member(me)["version"]
        member = client.set_member_work(me, cast(Any, body), version=version)
    capabilities = ", ".join(member.get("capabilities") or []) or "none"
    context.emit(member, f"Capacity {member.get('capacity')}; capabilities {capabilities}.")
    return DONE


def me_away(context: Context, options: argparse.Namespace) -> int:
    action = options.away_action
    if action != "ls":
        context.require_person(f"baton me away {action}")
    with context.client() as client:
        me = resolve.me(client)
        if action == "add":
            body: dict[str, Any] = {"starts_on": _date(options.start), "ends_on": _date(options.end)}
            if options.note:
                body["note"] = options.note
            period = client.add_away_period(me, cast(Any, body))
            context.emit(period, f"Away from {period['starts_on']} to {period['ends_on']} ({period['id']}).")
        elif action == "remove":
            client.remove_away_period(me, options.period)
            context.emit({"period": options.period, "removed": True}, f"Removed {options.period}.")
        else:
            periods = list(client.iterate(client.list_away_periods, member_id=me, as_of=options.as_of))
            rows = [[p["id"], p["starts_on"], p["ends_on"], render.dig(p, "note", "text")] for p in periods]
            context.emit({"items": periods}, render.table(rows) or "No away periods.")
    return DONE


def _list(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def agent_set(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {}
    if options.capabilities is not None:
        body["capabilities"] = _list(options.capabilities)
    if options.surfaces is not None:
        body["surfaces"] = _list(options.surfaces)
    if options.label is not None:
        body["label"] = options.label
    if options.capacity is not None:
        body["capacity"] = options.capacity
    if not body:
        raise CommandError("say what to change: --capabilities, --surfaces, --label or --capacity")
    with context.client() as client:
        agent = options.agent
        if agent is None:
            session = context.environment.get("BATON_SESSION")
            if not session:
                raise CommandError("outside an agent session, name the agent: --agent <agt_ id>")
            agent = render.dig(client.get_session(session), "agent", "id")
            if not agent:
                raise CommandError(f"{session} has no agent: name one with --agent <agt_ id>")
        current = [a for a in client.iterate(client.list_agents) if a["id"] == agent]
        if not current:
            raise CommandError(f"no agent {agent} of yours", 4)
        updated = client.update_agent(agent, cast(Any, body), version=current[0]["version"])
    capabilities = ", ".join(updated.get("capabilities") or []) or "none"
    context.emit(updated, f"Agent {updated['id']} ({updated['host_kind']}): capabilities {capabilities}.")
    return DONE


def org_show(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        organization = client.get_organization(as_of=options.as_of)
    surfaces = cast(dict[str, bool], organization["surfaces"])
    switched = ", ".join(f"{key.replace('_', '-')} {'on' if on else 'off'}" for key, on in surfaces.items())
    context.emit(organization, f"{organization['name']} ({organization['slug']}) · surfaces: {switched}")
    return DONE


def org_surface(context: Context, options: argparse.Namespace) -> int:
    context.require_person("baton org surface")
    key = _SURFACES[options.surface]
    on = options.state == "on"
    reason = need_reason(options.reason, "a change of surfaces")
    with context.client(admin=True) as client:
        organization = client.get_organization()
        surfaces = dict(cast(dict[str, bool], organization["surfaces"]))
        surfaces[key] = on
        body = {"surfaces": surfaces, "reason": reason}
        updated = client.update_organization(cast(Any, body), version=organization["version"])
    context.emit(updated, f"{options.surface} is {'on' if on else 'off'} for {updated['name']}.")
    return DONE


# Registration ------------------------------------------------------------------------------------------------


def register(commands: Commands) -> None:
    project = commands.group(
        "project",
        "projects: create, change, archive, and the overview a lead reads",
        examples=(
            "baton project create acme/market-study --team Research --name 'EU market study'",
            "baton project overview acme/market-study --markdown",
            "baton project set acme/market-study --priority high",
        ),
    )
    ls = project.add("ls", "projects you can see", project_ls, read=True)
    ls.add_argument("--status", choices=["active", "paused", "blocked", "done", "archived"])
    ls.add_argument("--team")
    show = project.add("show", "one project", project_show, read=True)
    show.add_argument("project", nargs="?", metavar="<key>")
    create = project.add("create", "create a project for a team (admins and the team's leads)", project_create)
    create.add_argument("key", help="acme/market-study, or _local/<name> for work with no remote")
    create.add_argument("--team", required=True)
    create.add_argument("--name")
    create.add_argument("--time-zone")
    create.add_argument("--visibility", choices=["organization", "team"])
    change = project.add("set", "change a project's settings", project_set)
    change.add_argument("project", metavar="<key>")
    change.add_argument("--name")
    change.add_argument("--status", choices=["active", "paused", "blocked", "done"])
    change.add_argument("--priority", choices=["high", "normal", "low"])
    change.add_argument("--time-zone")
    change.add_argument("--visibility", choices=["organization", "team"], help="needs --reason")
    change.add_argument("--team", help="move it to another team; needs --work-to and --reason")
    change.add_argument("--work-to", metavar="<member>")
    change.add_argument("--open-to-take", choices=["on", "off"])
    change.add_argument("--default-type", metavar="<item type>")
    change.add_argument("--reason")
    for action in ("archive", "unarchive"):
        parser = project.add(action, f"{action} a project", project_archive)
        parser.add_argument("project", metavar="<key>")
        parser.add_argument("--reason", required=True)
    overview = project.add(
        "overview",
        "a project for its lead: milestones, open work, what waits",
        project_overview,
        read=True,
        markdown=True,
    )
    overview.add_argument("project", nargs="?", metavar="<key>")
    members = project.add("members", "who holds a role on a project", project_members, read=True)
    members.add_argument("project", nargs="?", metavar="<key>")

    milestone = commands.group(
        "milestone",
        "a project's milestones",
        examples=("baton milestone add 'Draft to client' --project acme/market-study --due 2027-01-15",),
    )
    add = milestone.add("add", "add a milestone", milestone_add)
    add.add_argument("name")
    add.add_argument("--project")
    add.add_argument("--due", metavar="YYYY-MM-DD")
    add.add_argument("--description")
    edit = milestone.add("set", "change a milestone", milestone_set)
    edit.add_argument("milestone", metavar="<mst_ id or name>")
    edit.add_argument("--project")
    edit.add_argument("--name")
    edit.add_argument("--due", metavar="YYYY-MM-DD or none")
    edit.add_argument("--description")
    for event in ("close", "cancel", "reopen"):
        parser = milestone.add(event, f"{event} a milestone", milestone_transition)
        parser.add_argument("milestone", metavar="<mst_ id or name>")
        parser.add_argument("--project")
        parser.add_argument("--reason")
    listing = milestone.add("ls", "a project's milestones", milestone_ls, read=True)
    listing.add_argument("--project")
    listing.add_argument("--state", choices=["open", "done", "canceled"])

    note = commands.group(
        "note",
        "a project's handoff note: purpose, current state, decisions and gotchas, links",
        examples=(
            "baton note show --project acme/market-study --markdown",
            "baton note set current_state --text 'Sources gathered; drafting chapter 2' --reason 'end of day'",
        ),
    )
    show_note = note.add("show", "the note, section by section", note_show, read=True, markdown=True)
    show_note.add_argument("--project")
    set_note = note.add("set", "write one section against the version you read", note_set)
    set_note.add_argument("section", help="purpose, current_state, decisions_gotchas, links, or other-<slug>")
    set_note.add_argument("--text")
    set_note.add_argument("--file", help="the section's text from a file, or - for standard input")
    set_note.add_argument("--reason", required=True)
    set_note.add_argument("--title", help="the heading of an other-<slug> section")
    set_note.add_argument("--project")
    set_note.add_argument("--base-version", type=int, help="the version you read (default: the current one)")

    initiative = commands.group(
        "initiative",
        "programmes across projects: goal, scope, workstreams, contracts and risks",
        examples=(
            "baton initiative create eu-expansion --name 'EU expansion' --project acme/market-study "
            "--project acme/pricing",
            "baton initiative workstream eu-expansion --project acme/pricing --state active "
            "--next 'price grid by Friday'",
        ),
    )
    listing = initiative.add("ls", "initiatives you can see", initiative_ls, read=True)
    listing.add_argument("--status", choices=["active", "paused", "done", "archived"])
    one = initiative.add("show", "one initiative", initiative_show, read=True)
    one.add_argument("initiative", metavar="<slug>")
    create_ini = initiative.add("create", "create an initiative", initiative_create)
    create_ini.add_argument("slug")
    create_ini.add_argument("--name", required=True)
    create_ini.add_argument("--project", action="append", required=True, metavar="<key>")
    for flag in ("--goal", "--scope-in", "--scope-out"):
        create_ini.add_argument(flag)
    change_ini = initiative.add("set", "change an initiative (with a reason)", initiative_set)
    change_ini.add_argument("initiative", metavar="<slug>")
    change_ini.add_argument("--name")
    change_ini.add_argument("--status", choices=["active", "paused", "done", "archived"])
    for flag in ("--goal", "--scope-in", "--scope-out", "--current-state"):
        change_ini.add_argument(flag)
    change_ini.add_argument("--reason", required=True)
    for action in ("join", "leave"):
        parser = initiative.add(
            action, f"a project {'joins' if action == 'join' else 'leaves'} an initiative", initiative_join
        )
        parser.add_argument("initiative", metavar="<slug>")
        parser.add_argument("--project", required=True)
        if action == "join":
            parser.add_argument("--reason", required=True)
    stream = initiative.add(
        "workstream", "a member project's workstream: state, owner, next step", initiative_workstream
    )
    stream.add_argument("initiative", metavar="<slug>")
    stream.add_argument("--project", required=True)
    stream.add_argument("--state", required=True, choices=["planned", "active", "blocked", "done"])
    stream.add_argument("--owner", metavar="<member>")
    stream.add_argument("--next")
    stream.add_argument("--reason")
    section = initiative.add("section", "write one section of an initiative's page", initiative_section)
    section.add_argument("initiative", metavar="<slug>")
    section.add_argument("section")
    section.add_argument("--text")
    section.add_argument("--file")
    section.add_argument("--title")
    section.add_argument("--reason", required=True)
    contract = initiative.add("contract", "record or change an API, event or version contract", initiative_contract)
    contract.add_argument("initiative", metavar="<slug>")
    contract.add_argument("--contract", metavar="<id>", help="the contract to change (default: a new one)")
    contract.add_argument("--kind", required=True, choices=["api", "event", "version"])
    contract.add_argument("--name", required=True)
    contract.add_argument("--version-label", required=True)
    contract.add_argument("--owner-project", required=True, metavar="<key>")
    contract.add_argument("--description")
    contract.add_argument("--reason")
    risk = initiative.add("risk", "record or change a risk", initiative_risk)
    risk.add_argument("initiative", metavar="<slug>")
    risk.add_argument("--risk", metavar="<id>", help="the risk to change (default: a new one)")
    risk.add_argument("--title", required=True)
    risk.add_argument("--likelihood", required=True, choices=["low", "medium", "high"])
    risk.add_argument("--impact", required=True, choices=["low", "medium", "high"])
    risk.add_argument("--status", choices=["open", "mitigated", "accepted", "closed"])
    risk.add_argument("--mitigation")
    risk.add_argument("--reason")

    source = commands.group(
        "source",
        "the sources a project works on: document libraries, folders, datasets, corpora, URIs and repositories",
        examples=(
            "baton source bind https://acme.sharepoint.com/sites/research/Shared%20Documents --kind documents",
            "baton source bind urn:baton:corpus:market-sources --kind corpus --name market-sources",
            "baton source ls --project acme/market-study",
        ),
    )
    bind = source.add("bind", "bind a source to a project (maintainers)", source_bind)
    bind.add_argument("address", help="the source's URL or address")
    bind.add_argument("--kind", required=True, choices=["git", "documents", "folder", "dataset", "corpus", "uri"])
    bind.add_argument("--project")
    bind.add_argument("--prefix", help="only this part of the source, such as reports/2026")
    bind.add_argument(
        "--provider",
        choices=[
            "git",
            "sharepoint",
            "onedrive",
            "google_drive",
            "confluence",
            "notion",
            "web",
            "local",
            "s3",
            "gcs",
            "azure_blob",
            "postgresql",
            "bigquery",
            "snowflake",
            "file",
            "other",
        ],
    )
    bind.add_argument("--name", help="folder and corpus sources: their name in the project")
    bind.add_argument("--base-uri", help="a folder that syncs a library: the library's address")
    unbind = source.add("unbind", "unbind a source from a project (maintainers)", source_unbind)
    unbind.add_argument("binding", metavar="<bnd_ id>")
    unbind.add_argument("--project")
    sources = source.add("ls", "a project's sources", source_ls, read=True)
    sources.add_argument("--project")

    corpus = commands.group(
        "corpus",
        "a research corpus: a named, versioned list of the documents a study relies on",
        examples=(
            "baton corpus add market-sources https://example.org/eu-heat-pumps-2026 "
            '--title "EU heat pump subsidies 2026"',
            "baton corpus ls market-sources --version 4",
        ),
    )
    add_entry = corpus.add("add", "add an entry; baton records when you retrieved it and fetches nothing", corpus_add)
    add_entry.add_argument("corpus", metavar="<corpus name or src_ id>")
    add_entry.add_argument("uri", nargs="?")
    add_entry.add_argument("--result", metavar="<res_ id>")
    add_entry.add_argument("--title", required=True)
    add_entry.add_argument("--retrieved", metavar="<time>", help="when you retrieved it (default: now)")
    add_entry.add_argument("--project")
    remove_entry = corpus.add("remove", "remove an entry from the next version", corpus_remove)
    remove_entry.add_argument("corpus", metavar="<corpus name or src_ id>")
    remove_entry.add_argument("entry", metavar="<cpe_ id>")
    remove_entry.add_argument("--project")
    entries = corpus.add("ls", "a corpus's entries, now or at one of its versions", corpus_ls, read=True)
    entries.add_argument("corpus", metavar="<corpus name or src_ id>")
    entries.add_argument("--version", type=int)
    entries.add_argument("--project")

    team = commands.group(
        "team",
        "teams: their people and agents, what they work on now, and membership (admins)",
        examples=("baton team show Research --markdown", "baton team add Research lea@acme.example --lead"),
    )
    team.add("ls", "teams", team_ls, read=True)
    team_view = team.add(
        "show",
        "a team: each person, their agents, availability, load and work now",
        team_show,
        read=True,
        markdown=True,
    )
    team_view.add_argument("team")
    new_team = team.add("create", "create a team (admins, with baton login --admin)", team_create)
    new_team.add_argument("name")
    new_team.add_argument("--lead", action="append", default=[], metavar="<member>")
    change_team = team.add("set", "rename or archive a team (admins)", team_set)
    change_team.add_argument("team")
    change_team.add_argument("--name")
    change_team.add_argument("--archive", action="store_true")
    join = team.add("add", "add a member to a team (admins)", team_add)
    join.add_argument("team")
    join.add_argument("member")
    join.add_argument("--lead", action="store_true")
    leave = team.add("remove", "remove a member from a team, handing their open work on (admins)", team_remove)
    leave.add_argument("team")
    leave.add_argument("member")
    leave.add_argument("--reason", required=True)
    leave.add_argument("--work-to", metavar="<member>")

    me = commands.group(
        "me",
        "your capacity, capabilities and away periods",
        examples=("baton me away add 2026-12-24 2027-01-06 --note 'holidays'",),
    )
    capacity = me.add("capacity", "how many units of work you take at once, and what you can do", me_capacity)
    capacity.add_argument("capacity", type=int)
    capacity.add_argument("--capabilities", metavar="a,b", help="replaces the whole list")
    away = Commands(
        me.add("away", "your away periods").add_subparsers(dest="away_action", metavar="<action>", required=True),
        commands.common,
    )
    add_away = away.add("add", "add an away period", me_away)
    add_away.add_argument("start", metavar="<from YYYY-MM-DD>")
    add_away.add_argument("end", metavar="<to YYYY-MM-DD>")
    add_away.add_argument("--note")
    away.add("ls", "your away periods", me_away, read=True)
    drop = away.add("remove", "remove an away period", me_away)
    drop.add_argument("period", metavar="<awy_ id>")

    agent = commands.group(
        "agent",
        "your agents' capabilities, surfaces and labels",
        examples=("baton agent set --capabilities research,writing",),
    )
    change_agent = agent.add("set", "change the current session's agent, or the one --agent names", agent_set)
    change_agent.add_argument("--agent", metavar="<agt_ id>")
    change_agent.add_argument("--capabilities", metavar="a,b", help="replaces the whole list")
    change_agent.add_argument("--surfaces", metavar="x,y", help="replaces the whole list")
    change_agent.add_argument("--label")
    change_agent.add_argument("--capacity", type=int, help="its person only, outside the agent session")

    org = commands.group(
        "org",
        "the organization's settings",
        examples=("baton org surface claude-connectors on --reason 'The team works from Claude.'",),
    )
    org.add("show", "the organization and its surfaces", org_show, read=True)
    surface = org.add("surface", "switch a surface family on or off (admins, with baton login --admin)", org_surface)
    surface.add_argument("surface", choices=sorted(_SURFACES))
    surface.add_argument("state", choices=["on", "off"])
    surface.add_argument("--reason", required=True, help="why, for the organization's journal: at least 10 characters")
