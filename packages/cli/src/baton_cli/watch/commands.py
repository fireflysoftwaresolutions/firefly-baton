"""The ``baton watch`` commands (hooks.md, "baton watch"; R14.1, R47).

Registering them imports nothing heavy: each handler imports what it needs, and only ``baton watch run`` needs
``watchfiles`` (``baton watch install`` checks that it is there, so the agent it registers can start).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, cast

from baton_cli.context import DONE, NOT_FOUND, CommandError, Context
from baton_cli.registry import Commands

GIT_TREE = "{path} is in a git working tree, which the hooks coordinate: run baton hooks install there instead"
NO_FOLDER_SOURCE = (
    "no folder source {given} in this project: baton source ls lists its sources, and a maintainer binds one with "
    "baton source bind urn:baton:folder:<name> --kind folder --name <name>"
)
RUN_DESCRIPTION = """\
watch in the foreground until Ctrl-C; the agent baton watch install registers runs this

The agent's output is in watch/agent.log in baton's data folder on macOS and on Windows, where it runs
without a console; on Linux, journalctl --user -u baton-watch shows it. The agent stops, and the system
does not start it again, when it cannot watch until you act: another baton watch already runs on this
device (baton watch status shows it), or its watchfiles is missing. Stop the other one or install baton
again with the install script, then run baton watch install, which starts the agent again; it also starts
at your next sign-in.

Links are never followed: symbolic links, Windows junctions and WSL links. What a link leads to is not
recorded, and a file or folder that a link takes the place of is recorded as deleted.

A file is recorded as deleted only when it is not there. One that cannot be looked at (no permission,
a read error) keeps its last record, and the log names it once. A folder that cannot be read records
nothing: a drive or a share that is away. Neither does another folder in its place, such as the empty
mount point a drive leaves: the watcher knows the folder by its device and inode, and the log says it
once. If you replaced the folder for good, run baton watch remove, then baton watch add, as the log
line spells out.

BATON_WATCH_NOTIFY_FILE=<absolute path> also writes each desktop notification to that file, one JSON
line each, for a test or a script where nobody sees the desktop: the time, the kind (conflict,
uncoordinated or signed_out), the text and, for a conflict, the source, the file's path, the claim and
how the save was attributed. It never holds a file's content. On macOS and Linux only you can read
the file (mode 0600, also when it existed before). A relative path, a link at that path, or anything
there that is not a regular file (a named pipe, a device) is left alone with a warning in the log."""


def register(top: Commands) -> None:
    watch = top.group(
        "watch",
        "record the edits in shared folders, such as a synced SharePoint, OneDrive or Google Drive folder, "
        "and warn you when a file you save is someone else's claim; it never blocks or changes a file",
        examples=(
            'baton watch add "Marketing share" ~/OneDrive/Marketing --project acme/market-study',
            "baton watch install",
            "baton watch status",
        ),
    )
    add = watch.add(
        "add",
        "watch a folder source of your project in a folder on this device; the folder's place stays on this device",
        _add,
        examples=(
            'baton watch add "Marketing share" ~/OneDrive/Marketing --project acme/market-study',
            'baton watch add src_01jfb0q4z6x8n2m4k6h8g0f2d4 "D:\\Shared\\Market study" --project acme/market-study',
        ),
    )
    add.add_argument("source", help="the folder source: its src_ id, or its name as baton source ls prints it")
    add.add_argument("path", help="the folder on this device that holds it (a synced folder works)")
    add.add_argument("--project", help="the project's key, such as acme/market-study")
    remove = watch.add("remove", "stop watching a folder source on this device", _remove)
    remove.add_argument("source", help="the folder source: its src_ id, or its name as baton watch status prints it")
    watch.add(
        "install",
        "run the watcher at every sign-in, without administrator rights: a LaunchAgent on macOS, a task at your "
        "logon on Windows, a systemd user unit on Linux",
        _install,
    )
    watch.add("uninstall", "stop the watcher and remove what baton watch install registered", _uninstall)
    run = watch.add(
        "run",
        "watch in the foreground until Ctrl-C; the agent baton watch install registers runs this",
        _run,
    )
    run.description = RUN_DESCRIPTION
    run.add_argument("--data-dir", dest="data_dir", help=argparse.SUPPRESS)
    run.add_argument("--agent", action="store_true", help=argparse.SUPPRESS)  # the system's agent runs it
    watch.add(
        "status",
        "each watched folder, how it is watched (native or by a sweep every 5 minutes, and why), the last batch, "
        "the records waiting in the outage buffer, and the agent",
        _status,
    )


# Handlers -------------------------------------------------------------------------------------------------------


def _add(context: Context, options: argparse.Namespace) -> int:
    from baton_cli import resolve
    from baton_cli.hook.git import resolve_repository
    from baton_cli.hook.origin import load_logins
    from baton_cli.watch import folders
    from baton_cli.watch.folders import WatchedFolder

    path = Path(options.path).expanduser()
    if not path.is_absolute():
        path = Path(context.cwd) / path
    if not path.is_dir():
        raise CommandError(f"{path} is no folder on this device")
    if resolve_repository(str(path)) is not None:
        raise CommandError(GIT_TREE.format(path=path))
    origin = context.origin()
    with context.client() as client:
        project = resolve.project_id(client, context, options.project)
        source = _folder_source(client, project, options.source)
    login = load_logins(context.data)[1].get(origin)
    organization = login.organization_id if login and login.organization_id else "environment"
    folder = WatchedFolder(
        source=source["id"],
        root=os.path.realpath(path),
        project=project,
        name=_name(source),
        origin=origin,
        organization=organization,
        case_insensitive=source.get("path_case") == "insensitive",
    )
    folders.save(context.data, folder)
    context.emit(
        {"source": folder.source, "project": folder.project, "name": folder.name, "root": folder.root},
        f"Watching {folder.name} in {folder.root} on this device. baton watch install keeps it watched after each "
        "sign-in; baton watch run watches in this terminal meanwhile.",
    )
    return DONE


def _remove(context: Context, options: argparse.Namespace) -> int:
    from baton_cli.watch import folders
    from baton_cli.watch.index import index_path

    given = options.source
    known = folders.load(context.data)
    source = (
        given if given in known else next((s for s, f in known.items() if f.name.casefold() == given.casefold()), None)
    )
    removed = folders.remove(context.data, source) if source else None
    if removed is None:
        raise CommandError(f"{given} is not watched on this device: baton watch status lists what is", NOT_FOUND)
    index_path(context.data, removed.source).unlink(missing_ok=True)
    context.emit({"source": removed.source, "removed": True}, f"Stopped watching {removed.name} ({removed.root}).")
    return DONE


def _install(context: Context, options: argparse.Namespace) -> int:
    from baton_cli.install import launcher
    from baton_cli.watch import agent
    from baton_cli.watch.runner import require_watchfiles

    del options
    require_watchfiles()
    path = agent.install(
        sys.platform,
        context.environment,
        launcher=agent.launcher_for_agent(launcher()),
        uid=_uid(),
        run=agent.run_system,
    )
    context.emit(
        {"agent": str(path), "installed": True},
        f"baton watch runs now and at each sign-in ({path}). baton watch status shows what it watches.",
    )
    return DONE


def _uninstall(context: Context, options: argparse.Namespace) -> int:
    from baton_cli.watch import agent

    del options
    path = agent.uninstall(sys.platform, context.environment, uid=_uid(), run=agent.run_system)
    text = f"Removed the watcher's agent ({path})." if path else "No watcher agent was installed on this device."
    context.emit({"agent": str(path) if path else None, "removed": path is not None}, text)
    return DONE


def _uid() -> int | None:
    """The user's id, which the launchd and systemd agents run under; Windows has none."""
    return None if sys.platform == "win32" else os.getuid()


def _run(context: Context, options: argparse.Namespace) -> int:
    from baton_cli.watch import runner

    if options.data_dir:
        context.environment["BATON_DATA_DIR"] = options.data_dir
    return runner.run(context, agent=options.agent)


def _status(context: Context, options: argparse.Namespace) -> int:
    from baton_cli.hook.entry import process_alive
    from baton_cli.hook.files import read_json
    from baton_cli.watch import agent, folders
    from baton_cli.watch.wire import STATUS_FILE, WatchBuffer

    del options
    known = folders.load(context.data)
    status = read_json(context.data / STATUS_FILE) or {}
    pid = status.get("pid")
    running = isinstance(pid, int) and process_alive(pid)
    modes = cast(dict[str, Any], status.get("modes") or {}) if running else {}
    batches = cast(dict[str, Any], status.get("last_batch") or {})
    rows: list[dict[str, Any]] = []
    for source, folder in sorted(known.items(), key=lambda item: item[1].name.casefold()):
        mode = cast(dict[str, Any], modes.get(source) or {})
        pending = len(WatchBuffer(context.data, folder.organization).pending(now=_now()))
        rows.append(
            {
                "source": source,
                "name": folder.name,
                "root": folder.root,
                "mode": mode.get("mode"),
                "reason": mode.get("reason"),
                "last_batch": batches.get(folder.origin),
                "buffered": pending,
            }
        )
    definition = agent.installed(sys.platform, context.environment)
    data = {
        "folders": rows,
        "agent": {"installed": definition is not None, "definition": str(definition) if definition else None},
        "running": running,
        "pid": pid if running else None,
    }
    context.emit(data, _status_text(rows, definition, running))
    return DONE


def _status_text(rows: list[dict[str, Any]], definition: Path | None, running: bool) -> str:
    lines: list[str] = []
    if not rows:
        lines.append("No folder is watched on this device: baton watch add <source> <folder> maps one.")
    else:
        for row in rows:
            how = row["mode"] or ("not watched now" if not running else "starting")
            if row["reason"]:
                how += f" ({row['reason']})"
            last = row["last_batch"]
            sent = f"last batch {last['at']}, {last['observations']} records" if last else "nothing sent yet"
            waiting = f", {row['buffered']} waiting for baton" if row["buffered"] else ""
            lines.append(f"{row['name']}  {row['root']}\n  {how}; {sent}{waiting}")
    if definition is None:
        lines.append("The watcher runs only while baton watch run does: baton watch install runs it at each sign-in.")
    else:
        lines.append(f"Agent: {definition} ({'running' if running else 'not running now'}).")
    return "\n".join(lines)


def _folder_source(client: Any, project: str, given: str) -> dict[str, Any]:
    """The project's source named by its ``src_`` id, its address, or a folder's name (``urn:baton:folder:<name>``)."""
    wanted = given.strip().casefold()
    for binding in client.list_bindings(project):
        source = cast(dict[str, Any], binding["source"])
        addresses = [str(source["id"]), str(source["display_url"]), str(source["normalized_url"])]
        names = {address.casefold() for address in addresses}
        names |= {name.split(":", 3)[3] for name in names if name.startswith("urn:baton:") and name.count(":") >= 3}
        if wanted in names:
            if source["kind"] != "folder":
                raise CommandError(f"{given} is a {source['kind']} source: baton watch maps folder sources only")
            return source
    raise CommandError(NO_FOLDER_SOURCE.format(given=given), NOT_FOUND)


def _name(source: dict[str, Any]) -> str:
    address = str(source.get("display_url") or source.get("normalized_url") or source["id"])
    return address.removeprefix("urn:baton:folder:")


def _now() -> float:
    import time

    return time.time()
