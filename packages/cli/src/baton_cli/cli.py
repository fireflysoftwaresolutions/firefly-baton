"""The ``baton`` command line: argument parsing, dispatch, and exit codes (R14.1, R14.2, R14.4)."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable

from baton_cli import commands, login
from baton_cli.context import (
    CONFLICT,
    DONE,
    INTERRUPTED,
    INVALID,
    NOT_FOUND,
    UNREACHABLE,
    UNSERVED_PATH,
    CommandError,
    Context,
    server_failure,
    version,
)
from baton_cli.registry import AS_OF_HELP, Commands
from baton_sdk import BatonError, BatonProblemError, BatonUnavailableError

DESCRIPTION = """\
baton coordinates people and their AI agents on any shared work: research, documents, data and code. Plan who does
what, claim a part of the work before anyone collides, hand work over, and keep a ledger of every result and change.
Hooks for Claude Code, Codex and git call it for you; these commands are for you and your scripts. Every command
takes --json for the API's fields, and every read of a record takes --as-of to read a past moment.

exit codes: 0 done, 2 refused or invalid, 3 conflict, 4 not found, 5 baton unreachable or failed on its side
(fail open; run it again), 6 denied because baton is unreachable or failed (fail closed), 130 stopped with Ctrl-C
"""
EXAMPLES = """\
examples:
  baton plan work P-ii8hy6i0cnzb                     who does what in a market research plan
  baton work mine                                    the work you hold a role on
  baton corpus add market-sources https://example.org/eu-heat-pumps-2026 --title "EU heat pump subsidies 2026"
  baton board --project acme/market-study --by person
  baton standup --since 2026-12-20T09:00:00Z
  baton import devkit ~/Development/.handoff --dry-run
"""
UNREACHABLE_TEXT = "baton is unreachable; nothing changed."


DOCTOR_EPILOG = """\
examples:
  baton doctor
  baton doctor --repair

--repair fixes, then checks again:
  hook entries and git hooks whose baton launcher moved, Codex's [mcp_servers.baton] table (missing, at a server
  you are not signed in to, its helper gone, without --host codex, or without the --url of the table's own server),
  a data directory other users can read, session files of sessions that ended over a day ago, and a direct session
  the server ended. A repair of the helper keeps the server the table names.
--repair never changes what is yours to decide:
  disableAllHooks, a git hook command a repository sets, hooks you never installed, signing in, and the trust of
  Codex's hooks: open Codex and run /hooks to trust them.

exit codes: 0 no check fails, 2 a check fails (after --repair: a choice that is yours, or what it could not fix)
"""
LOGOUT_EPILOG = """\
what it removes, for that server only:
  the device token, revoked on the server first when it answers, the admin token, and the tokens of this device's
  sessions: the hooks' sessions, your direct session and the agent hosts' own sessions (mcp-sessions.json). An MCP
  host set up for that server then gets {} from baton mcp-headers, and the MCP server answers 401, until you run
  baton login again. A host set up for another server you are signed in to keeps working.

what it leaves:
  the sessions themselves: logout ends none on the server, so a session token an agent host already holds works
  until its session ends or the token expires (12 hours). To stop them at once, end them before you sign out:
  baton session ls, then baton session end <ses_ id>.

when the server does not answer:
  the tokens are removed here all the same; revoke the device in the console, as baton logout says.
"""
MCP_HEADERS_EPILOG = """\
the session whose token it prints:
  the session the hooks started (BATON_SESSION) while it lives; otherwise the agent host's own session, kept in
  mcp-sessions.json in baton's data folder and started again when it ended or the server refuses its token (expired
  after 12 hours, or revoked). Never the device token, never your own direct session, and only for the /mcp of a
  server you logged in to.

the host and its server:
  Claude Code sets CLAUDE_CODE_MCP_SERVER_URL for the helper, so its helper is plain baton mcp-headers, for the
  server you logged in to (BATON_URL when set, else the default login).
  Codex passes the helper no variable, so its helper is baton mcp-headers --host codex --url <server>/mcp, which
  baton hooks install --codex writes with the url of the [mcp_servers.baton] table: it serves that server, whichever
  login is the default.

when it prints {} (the MCP server then answers 401):
  "cannot tell which agent host runs it": a Codex table written before --host codex. Run
  baton hooks install --codex, or baton doctor --repair.
  "this Codex helper names no server (--url)": a Codex table written before --url. Run baton hooks install --codex,
  or baton doctor --repair.
  "you are not signed in to <server>": you signed out of the server Codex's table names. Run
  baton login --url <server>, or baton hooks install --codex to point Codex at the server you use.
  "prints no token for <url>": that MCP server is not the one you logged in to, or BATON_URL names another. Run
  baton login --url <server>. Or BATON_TOKEN is set without BATON_URL: set BATON_URL to the server the token is
  for, or unset BATON_TOKEN.
  "no session token for MCP (<error>)": the device token could not start the host's session. Run baton doctor,
  which says why; baton login signs this device in again.
"""


class _Version(argparse.Action):
    """``--version``: ``baton <V>`` from the installed firefly-baton-cli's metadata, read only when it is asked for, so
    no other command pays for the lookup."""

    def __init__(self, option_strings: list[str], dest: str, help: str | None = None) -> None:
        super().__init__(option_strings, dest, nargs=0, default=argparse.SUPPRESS, help=help)

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        sys.stdout.write(f"baton {version()}\n")
        parser.exit()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="baton", description=DESCRIPTION, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", action=_Version, help="print the installed version of baton and exit")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print the API's fields as JSON")
    common.add_argument("--debug", action="store_true", help="debug output on stderr, with tokens redacted")
    common.add_argument(
        "--no-browser",
        action="store_true",
        help="when a change needs your confirmation in the console, print its page without opening the browser",
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>", required=True)

    def command(name: str, help_text: str) -> argparse.ArgumentParser:
        return sub.add_parser(name, help=help_text, description=help_text, parents=[common])

    signin = command("login", "sign this device in with a code you approve in the baton console")
    signin.add_argument("--url", help="the baton server, https://host[:port] (default: BATON_URL, or the last login)")
    signin.add_argument("--name", help="the device name to propose (default: this computer's name)")
    signin.add_argument("--org", help="the organization's slug, when you belong to several")
    signin.add_argument("--admin", action="store_true", help="a one-hour admin token for privileged operations")
    signout = command("logout", "revoke this device's token and remove every local credential of the server")
    signout.add_argument("--url", help="the baton server to sign out of (default: the current one)")
    signout.epilog = LOGOUT_EPILOG
    signout.formatter_class = argparse.RawDescriptionHelpFormatter
    command("whoami", "the member, organization and token this device acts with")
    command("status", "this device's login, credential store, outage and buffer, and your live claims")

    session = command("session", "start, end or list your sessions")
    session_sub = session.add_subparsers(dest="action", required=True, metavar="<action>")
    begin = session_sub.add_parser(
        "start",
        help="start a direct session for CLI use, or with --host the session of an agent host that runs no baton hooks",
        parents=[common],
    )
    begin.add_argument(
        "--host",
        choices=["claude-code", "codex"],
        help=(
            "the agent host whose session this is, where it runs no baton hooks: a Codex cloud task's setup script "
            "runs baton session start --host codex with your connector token in BATON_TOKEN, and the CLI keeps that "
            "cloud session for the task's baton commands and git hooks"
        ),
    )
    end = session_sub.add_parser("end", help="end a session and release its session-bound claims", parents=[common])
    end.add_argument("session", nargs="?", help="the ses_ id (default: this device's direct session)")
    session_sub.add_parser("ls", help="your live sessions", parents=[common])

    source_help = (
        "the source the paths belong to, as a src_ id or its address as baton source ls prints it (default: the "
        "watched folder's source, or the source of the git repository's remote; name it when baton cannot tell)"
    )
    who = command("who", "who holds a path (exit 3 when it is held by another session, yours or someone else's)")
    who.add_argument(
        "path", help="a path in the watched folder or the git repository you are in, relative to the current folder"
    )
    who.add_argument("--source", metavar="<source>", help=source_help)
    check = command("check", "check paths against live claims without claiming (exit 3 on a conflict)")
    check.add_argument("paths", nargs="+", help="paths in the watched folder or the git repository you are in")
    check.add_argument("--source", metavar="<source>", help=source_help)

    claim = command("claim", "claim paths or patterns of the watched folder or the git repository you are in")
    claim.add_argument(
        "patterns",
        nargs="+",
        help="paths or patterns relative to the root of the watched folder or the git repository, such as drafts/**",
    )
    claim.add_argument("--source", metavar="<source>", help=source_help)
    claim.add_argument("--mode", choices=["exclusive", "shared", "intent"], default="exclusive")
    claim.add_argument("--reason", help="why, shown to whoever meets the claim")
    claim.add_argument("--wait", action="store_true", help="queue behind the current holder instead of failing")
    for name, verb in (("renew", "renew a claim you hold"), ("release", "release a claim you hold")):
        action = command(name, verb)
        action.add_argument("claim", help="the clm_ id")
        action.add_argument("--fencing-token", type=int, help="the claim's current fencing token (default: remembered)")

    hand = command("handoff", "hand claims and items to a teammate or your next session, and answer handoffs")
    hand.add_argument("--to", help="a member (mbr_ id or email) or next-session, to propose a handoff")
    hand.add_argument("--claim", action="append", default=[], help="a claim to carry (repeat)")
    hand.add_argument("--item", action="append", default=[], help="a work item to pass on (repeat)")
    hand.add_argument("--state", help="the current state, for the receiver")
    hand.add_argument("--next", dest="next_steps", help="the next steps, for the receiver")

    tasks = command("tasks", "your open work items (the same as task ls --mine)")
    tasks.add_argument("--project", help="a project key such as acme/eu-fee-launch")
    items = command("task", "work items of any type: list, show, add, start, change, hand on and finish them")
    items_sub = items.add_subparsers(dest="action", required=True, metavar="<action>")
    listing = items_sub.add_parser("ls", help="list items", parents=[common])
    listing.add_argument("--mine", action="store_true", help="only items assigned to you")
    listing.add_argument("--project", help="a project key such as acme/eu-fee-launch")
    listing.add_argument(
        "--state", choices=["backlog", "ready", "in_progress", "blocked", "in_review", "done", "canceled"]
    )
    listing.add_argument("--bucket", choices=["now", "next", "later"])
    listing.add_argument("--as-of", dest="as_of", metavar="<position or time>", help=AS_OF_HELP)
    show = items_sub.add_parser("show", help="one item", parents=[common])
    show.add_argument("item", help="the item id, such as DOC-4d2kq8m1x0ab or T-ihu5cyodam75")
    show.add_argument("--as-of", dest="as_of", metavar="<position or time>", help=AS_OF_HELP)
    add = items_sub.add_parser("add", help="add an item", parents=[common])
    add.add_argument("title")
    add.add_argument(
        "--type",
        default="task",
        help="the item type key: research, document, analysis, data, review, decision, deliverable or task; feature, "
        "bug or spike for code; or your own",
    )
    add.add_argument("--project", help="a project key (default: the project of this repository or watched folder)")
    add.add_argument("--bucket", choices=["now", "next", "later"])
    start = items_sub.add_parser(
        "start",
        help="start an item: take its lock, linked to the branch when you work in a git repository",
        parents=[common],
    )
    start.add_argument("item")
    done = items_sub.add_parser("done", help="finish an item", parents=[common])
    done.add_argument("item")
    done.add_argument("--reason", help="what shows it is done")
    change = items_sub.add_parser("edit", help="change an item against its current version", parents=[common])
    change.add_argument("item")
    change.add_argument("--title")
    change.add_argument("--bucket", choices=["now", "next", "later"])
    change.add_argument("--priority", choices=["high", "normal", "low"])
    change.add_argument("--reason", help="why, required for a change of scope (title, bucket)")

    walk = command("trace", "walk the trace graph from a document, a result, an item, a plan, a file or a commit")
    walk.add_argument(
        "node",
        help="a node such as item:RS-ihu5cyodam75, plan:P-ii8hy6i0cnzb or commit:3cff637466e3, or a path in the git "
        "repository you are in",
    )
    walk.add_argument("--direction", choices=["up", "down", "both"])
    walk.add_argument("--hops", type=int, choices=range(1, 6), metavar="1-5")

    doctor = command("doctor", "check the login, credential store, hooks, git hooks, heartbeat and server")
    doctor.formatter_class = argparse.RawDescriptionHelpFormatter
    doctor.epilog = DOCTOR_EPILOG
    doctor.add_argument(
        "--repair",
        action="store_true",
        help="fix what baton can fix on its own (moved hooks, Codex's MCP table, file modes, stale session files), "
        "say what changed, and leave every choice that is yours as it is",
    )
    hooks = command("hooks", "install or remove the Claude Code, Codex and git hooks")
    hooks_sub = hooks.add_subparsers(dest="action", required=True, metavar="<action>")
    for name in ("install", "uninstall"):
        action = hooks_sub.add_parser(name, help=f"{name} hooks", parents=[common])
        action.add_argument("--claude-code", action="store_true", help="Claude Code hooks")
        action.add_argument("--codex", action="store_true", help="Codex hooks")
        action.add_argument("--git", action="store_true", help="git hooks (pre-commit, pre-push, post-commit)")
        action.add_argument(
            "--scope",
            choices=["user", "project"],
            default="user",
            help="host hooks for you on this device (user) or in this repository (project)",
        )
        action.add_argument("--repo", action="store_true", help="git hooks in this repository only, not globally")
    headers = command(
        "mcp-headers", "print the MCP Authorization header for the agent host's own session (used by the MCP config)"
    )
    headers.add_argument(
        "--host",
        choices=["codex"],
        help="the agent host when it tells the helper nothing: codex, which baton hooks install --codex writes",
    )
    headers.add_argument(
        "--url",
        metavar="URL",
        help="the /mcp address of the server the host calls, a server you are signed in to: Codex's table url, "
        "which baton hooks install --codex writes",
    )
    headers.epilog = MCP_HEADERS_EPILOG
    headers.formatter_class = argparse.RawDescriptionHelpFormatter

    beat = sub.add_parser("heartbeat")  # started by the session-start hook; no help entry
    beat.add_argument("--cache", required=True)
    beat.add_argument("--parent", type=int, required=True)
    beat.add_argument("--hook-started", type=int)
    replay = command("replay", "send events buffered during an outage, in order")
    replay.add_argument("--origin", help=argparse.SUPPRESS)

    from baton_cli import (
        ci,
        delegations,
        invitations,
        knowledge,
        ledger,
        migrate,
        portfolio,
        runs,
        service_accounts,
        tokens,
        work,
    )

    top = Commands(sub, common)
    work.register_task(Commands(items_sub, common))
    knowledge.register_handoff(Commands(hand.add_subparsers(dest="handoff_action", metavar="<action>"), common))
    for module in (
        work,
        runs,
        portfolio,
        invitations,
        tokens,
        service_accounts,
        delegations,
        knowledge,
        ledger,
        migrate,
        ci,
    ):
        module.register(top)
    from baton_cli.watch import commands as watch

    watch.register(top)
    return parser


def run(arguments: list[str], context: Context | None = None) -> int:
    parser = _parser()
    try:
        options = parser.parse_args(arguments)
    except SystemExit as exit_:
        return INVALID if exit_.code not in (0, None) else DONE
    ctx = context or Context(dict(os.environ))
    ctx.as_json = bool(getattr(options, "json", False))
    ctx.no_browser = ctx.no_browser or bool(getattr(options, "no_browser", False))
    if getattr(options, "debug", False):
        ctx.environment["BATON_DEBUG"] = "1"
    chosen = getattr(options, "handler", None)
    handler: Callable[[Context], int] = (lambda c: chosen(c, options)) if chosen else _handler(options)
    try:
        code = _in_a_live_direct_session(ctx, handler)
    except CommandError as error:
        ctx.warn(f"baton: {error}")
        return error.code
    except BatonProblemError as problem:
        return _problem(ctx, problem)
    except BatonUnavailableError as error:
        ctx.warn(f"{UNREACHABLE_TEXT} ({error})")
        return UNREACHABLE
    except BatonError as error:
        ctx.warn(f"baton: {error}")
        return INVALID
    except KeyboardInterrupt:
        ctx.warn("baton: stopped.")
        return INTERRUPTED
    if ctx.moment is not None:
        ctx.warn(f"baton: as of journal position {ctx.moment.position}, committed at {ctx.moment.as_of}")
    return code


def _in_a_live_direct_session(ctx: Context, handler: Callable[[Context], int]) -> int:
    """Run ``handler``; when the device's direct session has ended (409 ``session-ended``), or a cloud's kept session
    is over, run it once more, which starts a new one (ADR 0037 decision 3). The server refused before changing
    anything, so nothing runs twice."""
    try:
        return handler(ctx)
    except BatonProblemError as problem:
        if ctx.renew_cloud_session(problem):
            pass
        elif problem.slug != "session-ended" or not ctx.drop_direct_session():
            raise
    return handler(ctx)


def _unserved(problem: BatonProblemError) -> bool:
    """Whether the server has no such operation at all, rather than no such record.

    A 405 says so by its status, whatever its type and detail: no operation of baton answers 405 for a record. A 404
    shares its type with a missing record, so only the server's text tells the two apart.
    """
    if problem.status == 405:
        return True
    return problem.status == 404 and problem.detail == UNSERVED_PATH


def _problem(ctx: Context, problem: BatonProblemError) -> int:
    """Problem details as one line that says what to do; ``--json`` prints the problem itself."""
    ctx.emit(problem.problem, "")
    if problem.status >= 500:
        ctx.warn(server_failure(problem))
        return UNREACHABLE
    if _unserved(problem):
        ctx.warn(
            f"baton: {ctx.origin()} does not serve {problem.method} {problem.path}, which this command needs: the "
            "server is older than this CLI, or that part of baton is not built yet. Nothing changed."
        )
        return INVALID
    ctx.warn(f"baton: {problem.title}" + (f": {problem.detail}" if problem.detail else ""))
    if problem.slug == "validation" and _names_no_source(problem):
        ctx.warn("baton: name the source with --source <src_ id>; baton source ls lists the project's sources")
    how = problem.problem.get("how")
    if problem.slug == "person-required" and how:
        page = f"{ctx.origin()}{how['console_path']}"
        command = how.get("command")
        ctx.warn(
            f"baton: only a person may change this: open {page}"
            + (f", or run `{command}` in your own terminal, outside the agent session" if command else "")
        )
    elif problem.slug == "stale-version":
        ctx.warn("baton: it changed since you read it; read it again and repeat the command")
    elif problem.slug == "recent-sign-in-required":
        ctx.warn("baton: this needs a fresh sign-in: run baton login --admin, then repeat the command")
    if problem.status == 404:
        return NOT_FOUND
    return CONFLICT if problem.status == 409 else INVALID


def _names_no_source(problem: BatonProblemError) -> bool:
    """A path check or claim the server could not place: the project has several sources and none was named."""
    errors = problem.problem.get("errors") or []
    return any(
        str(error.get("pointer", "")).endswith("/source") and error.get("message") == "required" for error in errors
    )


def _handler(options: argparse.Namespace) -> Callable[[Context], int]:
    from baton_cli import doctor, heartbeat, install, replay

    command: str = options.command
    action: str | None = getattr(options, "action", None)
    table: dict[str, Callable[[Context], int]] = {
        "login": lambda c: login.login(
            c, url=options.url, name=options.name, organization=options.org, admin=options.admin
        ),
        "logout": lambda c: login.logout(c, url=options.url),
        "whoami": commands.whoami,
        "status": commands.status,
        "who": lambda c: commands.who(c, [options.path], source=options.source),
        "check": lambda c: commands.who(c, options.paths, source=options.source),
        "claim": lambda c: commands.claim(
            c, options.patterns, mode=options.mode, reason=options.reason, wait=options.wait, source=options.source
        ),
        "renew": lambda c: commands.renew_or_release(
            c, options.claim, release=False, fencing_token=options.fencing_token
        ),
        "release": lambda c: commands.renew_or_release(
            c, options.claim, release=True, fencing_token=options.fencing_token
        ),
        "handoff": lambda c: commands.handoff(
            c,
            to=options.to,
            claims=options.claim,
            items=options.item,
            state=options.state,
            next_steps=options.next_steps,
        ),
        "tasks": lambda c: commands.items_list(c, mine=True, project_key=options.project, state=None, bucket=None),
        "trace": lambda c: commands.trace(c, options.node, direction=options.direction, hops=options.hops),
        "doctor": lambda c: doctor.doctor(c, repair=options.repair),
        "mcp-headers": lambda c: commands.mcp_headers(c, host=options.host, url=options.url),
        "heartbeat": lambda c: heartbeat.main(
            c, cache=options.cache, parent=options.parent, hook_started=options.hook_started
        ),
        "replay": lambda c: replay.main(c, origin=options.origin),
    }
    actions: dict[str, Callable[[Context], int]]
    if command == "session":
        actions = {
            "start": lambda c: commands.session_start(c, host=options.host),
            "end": lambda c: commands.session_end(c, options.session),
            "ls": commands.session_list,
        }
        return actions[action or ""]
    if command == "task":
        actions = {
            "ls": lambda c: commands.items_list(
                c,
                mine=options.mine,
                project_key=options.project,
                state=options.state,
                bucket=options.bucket,
                as_of=options.as_of,
            ),
            "show": lambda c: commands.items_show(c, options.item, as_of=options.as_of),
            "start": lambda c: commands.task_transition(c, options.item, "start", reason=None),
            "done": lambda c: commands.task_transition(c, options.item, "done", reason=options.reason),
            "edit": lambda c: commands.task_edit(
                c,
                options.item,
                title=options.title,
                bucket=options.bucket,
                priority=options.priority,
                reason=options.reason,
            ),
            "add": lambda c: commands.items_add(
                c, options.title, kind=options.type, project_key=options.project, bucket=options.bucket
            ),
        }
        return actions[action or ""]
    if command == "hooks":
        return lambda c: install.hooks(
            c,
            install=action == "install",
            claude_code=options.claude_code,
            codex=options.codex,
            git=options.git,
            scope=options.scope,
            repo=options.repo,
        )
    return table[command]


def main() -> int:
    return run(sys.argv[1:])
