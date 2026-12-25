"""What people and agents need to know: handoffs waiting for them, the inbox, lessons, session lines, presence, and
the team's reports (R27, R29, R31, R35, R37).

Reports print baton's own Markdown for a handoff note with ``--markdown`` and compact lines otherwise; ``--json``
gives the API's fields.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from baton_cli import render, resolve
from baton_cli.context import DONE, CommandError, Context
from baton_cli.hook.files import read_json, write_json
from baton_cli.inputs import need_reason
from baton_cli.registry import Commands

# Handoffs ----------------------------------------------------------------------------------------------------


def _claims(handoff: Any) -> list[dict[str, Any]]:
    return cast(list[dict[str, Any]], render.items(handoff, "claims"))


def _carried(claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The claims a handoff still carries: those a revocation released before an answer stay named in state
    released with their old token (D356), but they go nowhere."""
    return [claim for claim in claims if claim.get("state") != "released"]


def _handoff_row(handoff: Any) -> list[object]:
    receiver = render.fields(handoff, "receiver")
    claims = _claims(handoff)
    carried = len(_carried(claims))
    released = f", {len(claims) - carried} released" if carried < len(claims) else ""
    return [
        handoff["id"],
        handoff["state"],
        render.holder(handoff.get("sender")),
        "->",
        render.holder(receiver)
        if any(receiver.get(key) for key in ("member", "team", "agent"))
        else str(receiver.get("kind") or "-").replace("_", " "),
        f"{carried} claims{released}, {len(render.items(handoff, 'items'))} items",
    ]


def handoff_ls(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.optional_project(client, context, options.project) if options.project else None
        handoffs = list(
            client.iterate(
                client.list_handoffs,
                direction="sent" if options.sent else "received",
                pending=True if not options.all else None,
                project=project,
                as_of=options.as_of,
            )
        )
    context.emit({"items": handoffs}, render.table(_handoff_row(h) for h in handoffs) or "No handoffs waiting.")
    return DONE


def handoff_show(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        handoff = client.get_handoff(options.handoff, access_reason=options.access_reason, as_of=options.as_of)
    situation = cast(dict[str, Any], handoff.get("context") or {})
    claims = [[c["id"], c["mode"], c["resource_key"], c.get("state") or "-"] for c in _claims(handoff)]
    text = render.lines(
        render.table([_handoff_row(handoff)]),
        f"current state: {render.dig(situation, 'current_state', 'text') or render.dig(situation, 'current_state')}"
        if situation.get("current_state")
        else "",
        f"next steps: {render.dig(situation, 'next_steps', 'text') or render.dig(situation, 'next_steps')}"
        if situation.get("next_steps")
        else "",
        render.table(claims),
    )
    context.emit(handoff, text)
    return DONE


def _remember_accepted(context: Context, claims: list[Any], session: str) -> int:
    """Keep the new tokens of the carried claims: for this device's CLI, and in the receiving session's hook cache."""
    held = [claim for claim in claims if isinstance(claim.get("fencing_token"), int)]
    for claim in held:
        context.remember_claim(claim, session=session)
    from baton_cli.hook.cache import adopt_claims

    folder = context.data / "sessions"
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        data = read_json(path)
        if data is not None and data.get("session") == session:
            adopt_claims(data, held)
            write_json(path, data)
    return len(held)


def _accepted_text(context: Context, handoff: Any, *, named: str | None) -> str:
    """Where the carried claims went: the session baton chose or the one named, and those parked for later. A claim
    a revocation released before the accept went nowhere, so it is neither counted nor kept."""
    claims = _carried(_claims(handoff))
    parked = [claim for claim in claims if claim.get("lease_class") == "parked"]
    session = handoff.get("accepting_session") or named
    moved = [claim for claim in claims if claim not in parked]
    kept = _remember_accepted(context, moved, session or "") if session else 0
    parts: list[str] = []
    if session:
        whose = "" if named else ", your live session in the project"
        parts.append(f"{kept} claims with new tokens in {session}{whose}")
    if parked:
        lapse = render.moment(handoff.get("claims_parked_until"))
        parts.append(
            f"{len(parked)} claims parked until a session of yours in the project adopts them (they lapse at {lapse})"
        )
    return f"Accepted {handoff['id']}: {'; '.join(parts) or 'it carried no claims'}."


def handoff_answer(context: Context, options: argparse.Namespace) -> int:
    action = options.handoff_action
    with context.client() as client:
        if action == "accept":
            body: dict[str, Any] = {}
            if options.park:
                body["park"] = True
            elif options.session:
                body["session"] = options.session
            handoff = client.accept_handoff(options.handoff, cast(Any, body))
            text = _accepted_text(context, handoff, named=options.session)
        elif action == "decline":
            handoff = client.decline_handoff(
                options.handoff, {"reason": need_reason(options.reason, "declining a handoff")}
            )
            text = f"Declined {handoff['id']}; the sender sees your reason."
        elif action == "withdraw":
            note: dict[str, Any] = {"reason": options.reason} if options.reason else {}
            handoff = client.withdraw_handoff(options.handoff, cast(Any, note))
            text = f"Withdrew {handoff['id']}."
        elif action == "acknowledge":
            handoff = client.acknowledge_handoff(options.handoff)
            text = f"Acknowledged {handoff['id']}: the sender knows you saw it."
        else:
            client.dismiss_handoff(options.handoff)
            context.emit({"handoff": options.handoff, "dismissed": True}, f"Dismissed {options.handoff}.")
            return DONE
    context.emit(handoff, text)
    return DONE


def register_handoff(actions: Commands) -> None:
    listing = actions.add("ls", "handoffs waiting for you, or the ones you sent", handoff_ls, read=True)
    listing.add_argument("--sent", action="store_true")
    listing.add_argument("--all", action="store_true", help="answered ones too")
    listing.add_argument("--project")
    show = actions.add("show", "one handoff: what it carries, the state and the next steps", handoff_show, read=True)
    show.add_argument("handoff", metavar="<hof_ id>")
    show.add_argument("--access-reason", help="an admin or auditor reading another member's handoff: why")
    accept = actions.add(
        "accept",
        "accept a handoff: its claims come to a session of yours with new tokens, its items and runs to you",
        handoff_answer,
        examples=(
            "baton handoff accept hof_01jfb0q4z6x8n2m4k6h8g0f2d4",
            "baton handoff accept hof_01jfb0q4z6x8n2m4k6h8g0f2d4 --session ses_01jfb0q4z6x8n2m4k6h8g0f2d4",
        ),
    )
    accept.add_argument("handoff", metavar="<hof_ id>")
    where = accept.add_mutually_exclusive_group()
    where.add_argument(
        "--session",
        metavar="<ses_ id>",
        help="the session that receives the claims (default: baton matches them to your live sessions in the handoff's "
        "project: documents, datasets and questions go first to your latest chat or Cowork session working in their "
        "source, files of a git repository to the coding session you run this in, else your latest coding session; "
        "with no fitting session the claims park; the answer says which)",
    )
    where.add_argument("--park", action="store_true", help="park the claims until one of your sessions adopts them")
    for action, verb in (
        ("decline", "decline a handoff, with a reason the sender sees"),
        ("withdraw", "withdraw a handoff you sent"),
        ("acknowledge", "say you saw a handoff, before you decide"),
        ("dismiss", "dismiss an expired or answered handoff from your list"),
    ):
        parser = actions.add(action, verb, handoff_answer)
        parser.add_argument("handoff", metavar="<hof_ id>")
        if action in ("decline", "withdraw"):
            parser.add_argument("--reason", required=action == "decline")


# Inbox -------------------------------------------------------------------------------------------------------


def inbox_ls(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.optional_project(client, context, options.project) if options.project else None
        entries = list(
            client.iterate(
                client.list_inbox,
                done=None if options.all else False,
                kind=options.kind,
                project=project,
            )
        )
    rows = [[e["id"], e["kind"], render.moment(e["created_at"]), e["summary"]] for e in entries]
    context.emit({"items": entries}, render.table(rows) or "Your inbox is empty.")
    return DONE


def inbox_done(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        client.mark_inbox_done(options.entry)
    context.emit({"id": options.entry, "done": True}, f"Done with {options.entry}.")
    return DONE


def inbox_take(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"for": "person"} if options.for_ == "person" else {}
    with context.client() as client:
        entry = client.take_inbox_item(options.entry, cast(Any, body))
    context.emit(entry, f"Took {entry['ref']} from your team's inbox.")
    return DONE


# Lessons -----------------------------------------------------------------------------------------------------


def _lesson_row(lesson: Any) -> list[object]:
    return [lesson["id"], lesson["status"], lesson["severity"], f"x{lesson['occurrences']}", lesson["title"]]


def lesson_ls(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.optional_project(client, context, options.project) if options.project else None
        lessons = list(
            client.iterate(
                client.list_lessons, project=project, status=options.status, q=options.search, as_of=options.as_of
            )
        )
    context.emit({"items": lessons}, render.table(_lesson_row(lesson) for lesson in lessons) or "No lessons.")
    return DONE


def lesson_show(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        lesson = client.get_lesson(options.lesson, as_of=options.as_of)
    text = render.lines(
        render.table([_lesson_row(lesson)]),
        *(
            f"{label}: {render.dig(lesson, key, 'text') or lesson.get(key)}"
            for label, key in (("happened", "happened"), ("cause", "cause"), ("prevention", "prevention"))
            if lesson.get(key)
        ),
        f"recorded by {lesson.get('author_label') or '-'} · trust {lesson.get('recorded_trust') or '-'}"
        + (" · confirmed" if lesson.get("confirmed_by") else " · not confirmed"),
    )
    context.emit(lesson, text)
    return DONE


def _anchors(options: argparse.Namespace) -> dict[str, list[str]]:
    anchors: dict[str, list[str]] = {}
    for flag, key in (("file", "files"), ("command", "commands"), ("error", "errors"), ("activity", "activities")):
        values = getattr(options, flag)
        if values:
            anchors[key] = values
    return anchors


def lesson_add(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {
        "title": options.title,
        "kind": options.kind,
        "severity": options.severity,
        "prevention": options.prevent,
    }
    for flag, key in (("happened", "happened"), ("cause", "cause"), ("fix", "fix")):
        if getattr(options, flag):
            body[key] = getattr(options, flag)
    anchors = _anchors(options)
    if anchors:
        body["anchors"] = anchors
    with context.client() as client:
        if options.scope == "project":
            body["scope"] = {"kind": "project", "project": resolve.project_id(client, context, options.project)}
        else:
            body["scope"] = {"kind": "global"}
        lesson = client.create_lesson(cast(Any, body))
    context.emit(lesson, f"Recorded {lesson['id']}: {lesson['title']}.")
    return DONE


def lesson_change(context: Context, options: argparse.Namespace) -> int:
    action = options.lesson_action
    with context.client() as client:
        if action == "recur":
            body: dict[str, Any] = {"evidence": options.evidence}
            if context.environment.get("BATON_SESSION"):
                body["session"] = context.environment["BATON_SESSION"]
            lesson = client.recur_lesson(options.lesson, cast(Any, body))
            text = f"{lesson['id']} happened again: {lesson['occurrences']} times now."
        elif action == "supersede":
            lesson = client.supersede_lesson(
                options.lesson, {"by": options.by, "reason": need_reason(options.reason, "superseding a lesson")}
            )
            text = f"{lesson['id']} is superseded by {options.by}."
        elif action == "retire":
            lesson = client.retire_lesson(options.lesson, {"reason": need_reason(options.reason, "retiring a lesson")})
            text = f"Retired {lesson['id']}."
        else:
            merged: dict[str, Any] = {
                "keep": options.lesson,
                "merge": options.others,
                "reason": need_reason(options.reason, "merging lessons"),
            }
            lesson = client.merge_lessons(cast(Any, merged))
            text = f"Merged {', '.join(options.others)} into {lesson['id']}."
    context.emit(lesson, text)
    return DONE


def lesson_recall(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {}
    for flag, key in (("path", "paths"), ("command", "commands"), ("error", "errors")):
        if getattr(options, flag):
            body[key] = getattr(options, flag)
    if options.kind:
        body["kind_of_work"] = options.kind
    with context.client() as client:
        project = resolve.optional_project(client, context, options.project)
        if project:
            body["project"] = project
        result = client.recall_lessons(cast(Any, body))
    rows = [
        [r.get("lesson"), r.get("title"), render.dig(r, "prevention", "text")]
        for r in cast(list[Any], result["lessons"])
    ]
    context.emit(result, render.table(rows) or "No lesson matches.")
    return DONE


# Session lines, presence and reports -------------------------------------------------------------------------


def log_line(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        body: dict[str, Any] = {
            "project": resolve.project_id(client, context, options.project),
            "outcome": options.outcome,
        }
        repository = context.repository()
        if repository is not None and repository.branch:
            body["branch"] = repository.branch
        if options.commit:
            body["commits"] = options.commit
        line = client.write_session_log_line(cast(Any, body))
    context.emit(line, f"Logged: {options.outcome}")
    return DONE


def log_ls(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.optional_project(client, context, options.project) if options.project else None
        member = resolve.member_id(client, options.member) if options.member else None
        lines = list(
            client.iterate(
                client.list_session_log, project=project, member=member, from_=options.since, as_of=options.as_of
            )
        )
    rows = [[render.moment(line["at"]), line.get("branch"), render.dig(line, "outcome", "text")] for line in lines]
    context.emit({"items": lines}, render.table(rows) or "No session lines.")
    return DONE


def presence(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        project = resolve.optional_project(client, context, options.project) if options.project else None
        if options.markdown and not context.as_json:
            context.out.write(client.report_who_markdown(project=project, as_of=options.as_of))
            return DONE
        report = client.report_who(project=project, as_of=options.as_of)
    rows = [
        [
            render.name(render.dig(entry, "session", "member")),
            render.dig(entry, "session", "host_kind"),
            render.dig(entry, "session", "device", "name"),
            render.name(render.dig(entry, "session", "project")),
            render.dig(entry, "session", "branch") or entry.get("step"),
            f"{len(entry.get('claims') or [])} claims",
        ]
        for entry in report["sessions"]
    ]
    context.emit(report, render.table(rows) or "Nobody is working right now.")
    return DONE


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
RELATIVE_SINCE = re.compile(
    rf"^\s*(?:(?P<day>today|yesterday|{'|'.join(WEEKDAYS)})\s+)?(?P<hour>[01]?\d|2[0-3]):(?P<minute>[0-5]\d)\s*$",
    re.IGNORECASE,
)
"""A since as a reader says it: a time, or a day and a time ("17:00", "yesterday 17:00", "Friday 17:00")."""


def since_in_zone(text: str, zone: dt.tzinfo, now: dt.datetime) -> str:
    """``text`` as the RFC 3339 time the standup needs: a time with its zone as it is; a day and a time read in the
    reader's ``zone`` (EC-33), so "yesterday 17:00" on the day the clocks change is 23 or 25 hours back, not 24. A
    weekday is the latest one at that time that is not after ``now``."""
    found = RELATIVE_SINCE.match(text)
    if found is None:
        try:
            moment = dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
        except ValueError:
            moment = None
        if moment is None or moment.tzinfo is None:
            raise CommandError(
                "--since is a time with its zone, such as 2026-12-20T09:00:00Z, or a day and a time in your time zone,"
                ' such as "yesterday 17:00" or "Friday 17:00"'
            )
        return text
    local = now.astimezone(zone)
    at = dt.time(int(found["hour"]), int(found["minute"]))
    day = (found["day"] or "today").lower()
    if day == "today":
        date = local.date()
    elif day == "yesterday":
        date = local.date() - dt.timedelta(days=1)
    else:
        date = local.date() - dt.timedelta(days=(local.weekday() - WEEKDAYS.index(day)) % 7)
        if dt.datetime.combine(date, at, tzinfo=zone) > now:
            date -= dt.timedelta(days=7)
    return dt.datetime.combine(date, at, tzinfo=zone).astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _reader_zone(client: Any, named: str | None) -> str:
    """The zone the reader names with --tz, or else the one of their profile, their organization's, or UTC."""
    if named:
        return named
    me = client.get_me()
    return str(render.dig(me, "member", "time_zone") or render.dig(me, "organization", "time_zone") or "UTC")


def _since(text: str | None, zone: str | None) -> str:
    now = dt.datetime.now(dt.UTC)
    if not text:
        return (now - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        tz = ZoneInfo(zone or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError) as error:  # OSError: a name too long for a file name
        raise CommandError(f"--tz names an IANA time zone, such as Europe/Madrid, not {(zone or '')[:80]}") from error
    return since_in_zone(text, tz, now)


def standup(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        relative = bool(options.since and RELATIVE_SINCE.match(options.since))
        zone = _reader_zone(client, options.tz) if relative else options.tz
        filters: dict[str, Any] = {
            "since": _since(options.since, zone),
            "project": resolve.optional_project(client, context, options.project) if options.project else None,
            "member": resolve.member_id(client, options.member) if options.member else None,
            "team": resolve.team_id(client, options.team) if options.team else None,
            "tz": zone,
            "as_of": options.as_of,
        }
        if options.markdown and not context.as_json:
            context.out.write(client.report_standup_markdown(**filters))
            return DONE
        report = client.report_standup(**filters)
    titles = render.fields(report, "titles")

    def named(ref: str) -> str:
        """An id with the title the report gives it, when it gives one."""
        title = render.dig(titles, ref, "title")
        return f"{ref} {title}" if title else ref

    parts: list[str] = []
    for entry in report["entries"]:
        head = render.name(entry.get("member")) if entry.get("member") else "-"
        facts = [
            f"{label} {', '.join(named(value) for value in values)}"
            for label, values in (
                ("closed", entry["closed"]),
                ("started", entry["started"]),
                ("blocked", entry["blocked"]),
                ("results", entry["results"]),
                ("handoffs", entry["handoffs"]),
            )
            if values
        ]
        parts.append(
            render.lines(
                head,
                *(f"  {fact}" for fact in facts),
                *(f"  {render.dig(line, 'outcome', 'text')}" for line in entry["session_lines"]),
            )
        )
    context.emit(report, "\n".join(parts) or f"Nothing happened since {report['since']}.")
    return DONE


def report(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        filters: dict[str, Any] = {"days": options.days, "as_of": options.as_of}
        if options.initiative:
            filters["initiative"] = resolve.initiative_id(client, options.initiative)
        else:
            filters["project"] = resolve.project_id(client, context, options.project)
        if options.markdown and not context.as_json:
            context.out.write(client.report_project_markdown(**filters))
            return DONE
        found = client.report_project(**filters)
    text = render.lines(
        f"health {found['health']}: {found['health_reason']}",
        f"progress: {render.counts(render.fields(found, 'progress'))}",
    )
    context.emit(found, text)
    return DONE


def overview(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        if options.markdown and not context.as_json:
            context.out.write(client.report_overview_markdown(as_of=options.as_of))
            return DONE
        found = client.report_overview(as_of=options.as_of)
    rows = [
        [
            render.dig(entry, "project", "key"),
            render.dig(entry, "project", "status"),
            render.dig(entry, "project", "priority"),
            f"{entry.get('now_count', 0)} now",
            render.dig(entry, "latest_status", "text", "text"),
        ]
        for entry in found["projects"]
    ]
    context.emit(found, render.table(rows) or "No projects.")
    return DONE


def register(commands: Commands) -> None:
    inbox = commands.add(
        "inbox",
        "what waits for you: handoffs, requests, decisions, mentions, work your team may take",
        inbox_ls,
        examples=("baton inbox", "baton inbox take inb_01jfb0q4z6x8n2m4k6h8g0f2d4"),
    )
    inbox.add_argument("--all", action="store_true", help="done entries too")
    inbox.add_argument("--kind")
    inbox.add_argument("--project")
    entries = Commands(inbox.add_subparsers(dest="inbox_action", metavar="<action>"), commands.common)
    done = entries.add("done", "mark an entry done", inbox_done)
    done.add_argument("entry", metavar="<inb_ id>")
    take = entries.add("take", "take work offered to your team", inbox_take)
    take.add_argument("entry", metavar="<inb_ id>")
    take.add_argument(
        "--for", dest="for_", choices=["me", "person"], help="inside an agent session: for the agent or its person"
    )

    lesson = commands.group(
        "lesson",
        "lessons from earlier mistakes: record them, count repeats, recall them, and keep the list clean",
        examples=(
            'baton lesson add "Check the survey weighting before charting" --kind data --severity medium '
            '--prevent "run the weighting check first" --activity analysis',
            'baton lesson recur L-ii8rb5fz6m8w --evidence "the Q3 chart used raw counts again"',
        ),
    )
    listing = lesson.add("ls", "lessons you can see", lesson_ls, read=True)
    listing.add_argument("--project")
    listing.add_argument("--status", choices=["open", "dormant", "prevented", "retired"])
    listing.add_argument("--search", help="words in the title, cause or prevention")
    show = lesson.add("show", "one lesson", lesson_show, read=True)
    show.add_argument("lesson", metavar="L-…")
    add = lesson.add("add", "record a lesson", lesson_add)
    add.add_argument("title")
    add.add_argument("--kind", required=True, help="research, writing, data, process, bug, … (your words)")
    add.add_argument("--severity", choices=["low", "medium", "high", "critical"], default="medium")
    add.add_argument("--prevent", required=True, help="what prevents it next time")
    add.add_argument("--happened")
    add.add_argument("--cause")
    add.add_argument("--fix")
    add.add_argument("--scope", choices=["project", "global"], default="project")
    add.add_argument("--project")
    for flag in ("--file", "--command", "--error", "--activity"):
        add.add_argument(flag, action="append", default=[], help="an anchor that recalls it (repeat)")
    recur = lesson.add("recur", "a known lesson happened again", lesson_change)
    recur.add_argument("lesson", metavar="L-…")
    recur.add_argument("--evidence", required=True)
    supersede = lesson.add("supersede", "replace a lesson by another", lesson_change)
    supersede.add_argument("lesson", metavar="L-…")
    supersede.add_argument("--by", required=True, metavar="L-…")
    supersede.add_argument("--reason", required=True)
    retire = lesson.add("retire", "retire a lesson that no longer helps", lesson_change)
    retire.add_argument("lesson", metavar="L-…")
    retire.add_argument("--reason", required=True)
    merge = lesson.add("merge", "merge duplicates into the lesson you keep", lesson_change)
    merge.add_argument("lesson", metavar="<L-… to keep>")
    merge.add_argument("others", nargs="+", metavar="<L-… to merge>")
    merge.add_argument("--reason", required=True)
    recall = lesson.add("recall", "the lessons that match paths, commands, errors or a kind of work", lesson_recall)
    recall.add_argument("--path", action="append", default=[])
    recall.add_argument("--command", action="append", default=[])
    recall.add_argument("--error", action="append", default=[])
    recall.add_argument("--kind", metavar="<kind of work>")
    recall.add_argument("--project")

    log = commands.add(
        "log",
        "write a session line by hand: what you did, for the project's log",
        log_line,
        examples=('baton log "Interviewed 3 installers; notes in the study folder" --project acme/market-study',),
    )
    log.add_argument("outcome")
    log.add_argument("--project")
    log.add_argument("--commit", action="append", default=[], help="a commit of this work, when it is code")
    lines = Commands(log.add_subparsers(dest="log_action", metavar="<action>"), commands.common)
    listing_lines = lines.add("ls", "session lines of a project or a member", log_ls, read=True)
    listing_lines.add_argument("--project")
    listing_lines.add_argument("--member")
    listing_lines.add_argument("--since", metavar="<time>")

    now = commands.add(
        "presence", "who works on what now: live sessions, their place and claims", presence, read=True, markdown=True
    )
    now.add_argument("--project")
    daily = commands.add(
        "standup",
        "what happened since a time, per member or project",
        standup,
        read=True,
        markdown=True,
        examples=(
            "baton standup --since 2026-12-20T09:00:00Z --project acme/market-study --markdown",
            'baton standup --since "Friday 17:00" --team Research',
        ),
    )
    daily.add_argument(
        "--since",
        metavar="<time>",
        help='a time with its zone, or a day and a time in your time zone, such as "Friday 17:00";'
        " default: 24 hours ago",
    )
    daily.add_argument("--project")
    daily.add_argument("--member")
    daily.add_argument(
        "--team",
        metavar="<team>",
        help="only the work of the team's people, by name or team_ id; work with no person named is left out",
    )
    daily.add_argument(
        "--tz",
        metavar="<zone>",
        help="the time zone to read --since and show the times in, such as Europe/Madrid; default for a day and a time:"
        " your profile's",
    )
    period = commands.add("report", "a project's or initiative's report over N days", report, read=True, markdown=True)
    scope = period.add_mutually_exclusive_group()
    scope.add_argument("--project")
    scope.add_argument("--initiative", metavar="<slug>")
    period.add_argument("--days", type=int, default=7, choices=range(1, 91), metavar="1-90")
    commands.add(
        "overview",
        "every project you can see: status, priority, Now count and latest status",
        overview,
        read=True,
        markdown=True,
    )
