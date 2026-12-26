"""The everyday ``baton`` commands: who am I, sessions, status, who holds a path, claims, handoffs, work, trace.

Each prints text for people and, with ``--json``, the API's fields (R14.2). Text that other people wrote comes back
from the server already framed; the CLI adds only its own fixed words.
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import replace
from typing import Any, cast

from baton_cli.context import CONFLICT, DONE, FAIL_CLOSED, INVALID, NOT_FOUND, UNREACHABLE, CommandError, Context
from baton_cli.hook.buffer import OutageBuffer
from baton_cli.hook.files import FileLock
from baton_cli.hook.git import Repository
from baton_cli.hook.origin import environment_token, load_logins, mcp_origin, normalize_origin
from baton_cli.hook.outage import OutageWindow
from baton_cli.hook.secrets import read_secret, session_item
from baton_cli.resolve import member_id
from baton_protocol.paths import PathRuleError, parse_pattern, to_wire_path
from baton_sdk import BatonClient, BatonError, BatonProblemError, BatonUnavailableError
from baton_sdk.models import (
    CheckRequest,
    ClaimRequest,
    HandoffCreate,
    ItemTransition,
    SessionEnd,
    WorkItemCreate,
    WorkItemUpdate,
)

_LIVE_OUTCOMES = frozenset({"granted", "renewed", "covered", "upgraded", "advised"})
NO_MCP_HOST = (
    "baton: mcp-headers cannot tell which agent host runs it; baton hooks install --codex writes the helper for Codex"
)
NO_MCP_SERVER = (
    "baton: this Codex helper names no server (--url); run baton hooks install --codex, or baton doctor --repair"
)
"""Codex's helper without ``--url`` would follow the default login to another server after a logout or a login."""
REFUSED_SESSION_TOKEN = frozenset({"session-ended", "token-expired", "token-revoked"})
"""The server's answers to a session token that never works again: the session ended (409), or the token expired or
was revoked (401)."""
NO_MCP_SESSION_FROM_ENVIRONMENT = (
    "baton: mcp-headers prints no token while BATON_TOKEN is set; unset it where the agent host runs"
)
MCP_SESSIONS_LOCK = "mcp-sessions.lock"
HOST_SESSION_WAIT = 10.0
"""How long a header helper run waits for another run's start of a host session: the client's own read timeout."""
PRINTABLE, REFUSED, DIRECT = "printable", "refused", "direct"
"""What the check of a stored session token found (:func:`_check_token`)."""


def whoami(context: Context) -> int:
    with context.client() as client:
        me = client.get_me()
    member, organization, principal = me["member"], me["organization"], me["principal"]
    device = principal.get("device") or {}
    name = member["display_name"] if member else "A service account acting for nobody"
    context.emit(
        me,
        f"{name} in {organization['name']} ({principal['kind']} token"
        f"{', device ' + device.get('name', '') if device else ''}) at {context.origin()}",
    )
    return DONE


def session_start(context: Context, host: str | None = None) -> int:
    """A new direct session; with ``host``, the session of that agent host, which runs no hooks of baton's where it
    runs (a Codex cloud task's setup script starts it). The device's own token starts either: a session token never
    starts a session."""
    with context.client(device=True) as client:
        if host is not None:
            session = context.start_agent_session(client, host)
        else:
            context.forget_direct_session(client.origin)
            session = context.start_direct_session(client)
    context.emit({"session": session}, f"baton session: {session}")
    return DONE


def session_end(context: Context, session: str | None) -> int:
    with context.client() as client:
        target = session or context.session(client)
        body: SessionEnd = {"reason": "cli"}
        client.end_session(target, body)
        context.forget_direct_session(client.origin, target)
    context.emit({"session": target, "ended": True}, f"Ended {target}; its session-bound claims are released.")
    return DONE


def session_list(context: Context) -> int:
    with context.client() as client:
        sessions = list(client.iterate(client.list_sessions, member="me", live=True))
    lines: list[str] = []
    for item in sessions:
        project = item.get("project")
        key = project["key"] if project else "-"
        lines.append(
            f"{item['id']}  {item['host_kind']:<12} {item['state']:<6} {key:<24} "
            f"{item.get('branch') or '-'}  {item['claims_held']} claims"
        )
    context.emit({"items": sessions}, "\n".join(lines) or "No live sessions.")
    return DONE


def status(context: Context) -> int:
    """Where this device stands: login, store, session, outage and buffer, then the server's view when reachable."""
    from baton_cli.credentials import CredentialStore

    default, logins = load_logins(context.data)
    origin = context.origin()
    login = logins.get(origin)
    window = OutageWindow(context.data, origin)
    buffered = len(OutageBuffer(context.data, login.organization_id).pending(now=_now())) if login else 0
    local: dict[str, Any] = {
        "origin": origin,
        "default_origin": default,
        "organization": login.organization_slug if login else None,
        "device": login.device_name if login else None,
        "credential_store": CredentialStore(context.environment).description(),
        "outage": window.state(now=_now()) != "online",
        "buffered_events": buffered,
    }
    lines = [
        f"server       {origin}" + (f"  (organization {local['organization']})" if local["organization"] else ""),
        f"device       {local['device'] or '-'}",
        f"credentials  {local['credential_store']}",
        f"outage       {'yes, working uncoordinated' if local['outage'] else 'no'}; {buffered} events buffered",
    ]
    code = DONE
    try:
        with context.client() as client:
            me = client.get_me()
            claims = list(client.iterate(client.list_claims, holder="me", live=True))
        member = me["member"]
        local["member"] = member["display_name"] if member else "a service account"
        local["claims"] = claims
        lines.append(f"member       {local['member']}")
        lines.append(f"claims       {len(claims)} live")
        lines += [f"  {claim['id']}  {claim['mode']:<9} {claim['resource_key']}" for claim in claims]
    except BatonUnavailableError:
        lines.append("reachable    no: hooks fail open and buffer until baton answers")
        local["reachable"] = False
        code = UNREACHABLE
    context.emit(local, "\n".join(lines))
    return code


def who(context: Context, paths: list[str], *, source: str | None = None) -> int:
    """``baton who <path>`` and ``baton check <paths>``: foreign claims on paths, without claiming (P2)."""
    watched = _watched_folder(context)
    if watched is not None:
        return _who_in_folder(context, watched[0], paths)
    repository = _repository(context)
    keys = [_wire(repository, context.cwd, path) for path in paths]
    try:
        with context.client() as client:
            place = place_of(client, repository, keys[0], source)
            if place is None:
                context.emit(
                    {"coordinated": False}, "This repository is not coordinated by baton (no project binds it)."
                )
                return DONE
            body = cast(CheckRequest, {**place, "paths": keys})
            if repository.branch:
                body["branch"] = repository.branch
            result = client.check_paths(body)
    except BatonUnavailableError:
        return _offline_check(context, repository, keys)
    except BatonProblemError as problem:
        # The hooks take any answer of 500 or more for an outage, and so does the check a script gates edits on.
        if problem.status < 500:
            raise
        return _offline_check(context, repository, keys)
    conflicted = any(item["status"] == "conflict" for item in result["results"])
    lines = [f"{item.get('path') or '-'}: {item['status']}" for item in result["results"]]
    if result.get("text"):
        lines.append(result["text"])
    context.emit(result, "\n".join(lines))
    return CONFLICT if conflicted or result["decision"] == "deny" else DONE


def _offline_check(context: Context, repository: Repository, keys: list[str]) -> int:
    """baton unreachable or failing: the cached policy decides (exit 6 when it fails closed, otherwise 5)."""
    from baton_cli.hook.git_hook import RepositoryState, offline_denial

    policy = RepositoryState(context.data, repository).policy
    denial = offline_denial(policy, [{"path": key, "op": "modify"} for key in keys], project=repository.remote)
    if denial is not None:
        context.emit({"decision": "deny", "text": denial, "offline": True}, denial.replace("commits", "edits"))
        return FAIL_CLOSED
    context.emit({"decision": "allow", "offline": True}, "baton unreachable: working uncoordinated")
    return UNREACHABLE


def claim(
    context: Context, patterns: list[str], *, mode: str, reason: str | None, wait: bool, source: str | None = None
) -> int:
    watched = _watched_folder(context)
    repository = _repository(context) if watched is None else None
    for pattern in patterns:
        try:
            parse_pattern(pattern)
        except PathRuleError as error:
            raise CommandError(f"{pattern}: {error}") from error
    with context.client() as client:
        if repository is None:  # a watched folder: its project and source
            place: dict[str, str] | None = (
                {"project": watched[0].project, "source": watched[0].source} if watched else None
            )
        else:
            place = place_of(client, repository, _folder(repository, context.cwd), source)
        if place is None:
            raise CommandError("this repository is not coordinated by baton: bind it to a project first")
        resource: dict[str, Any] = {"kind": "path", **place, "patterns": patterns}
        if repository is not None and repository.branch:
            resource["branches"] = repository.branch
        body: dict[str, Any] = {"resource": resource, "mode": mode, "session": context.session(client), "wait": wait}
        if reason:
            body["reason"] = reason
        try:
            outcome = client.create_claim(cast(ClaimRequest, body))
        except BatonProblemError as problem:
            if problem.status == 409 and problem.slug != "session-ended":  # an ended session runs again (cli.run)
                context.emit(problem.problem, problem.detail or "baton: the claim conflicts with another holder")
                return CONFLICT
            raise
    held = outcome["claim"]
    if outcome["outcome"] in _LIVE_OUTCOMES:
        context.remember_claim(cast(dict[str, object], held), session=body["session"])
    text = outcome.get("text") or f"{outcome['outcome']}: {held['id']} ({held['mode']}) on {held['resource_key']}"
    context.emit(outcome, text)
    return CONFLICT if outcome["outcome"] == "denied" else DONE


def renew_or_release(context: Context, claim_id: str, *, release: bool, fencing_token: int | None) -> int:
    with context.client() as client:
        token = fencing_token or _fencing_token(context, client, claim_id)
        if release:
            result = client.release_claim(claim_id, {"fencing_token": token})
            context.forget_claim(claim_id)
        else:
            result = client.renew_claim(claim_id, {"fencing_token": token})
            context.remember_claim(cast(dict[str, object], result))
    lease = result.get("lease_end") or {}
    left = f"; {lease['seconds_remaining'] // 60} minutes left" if lease and not release else ""
    context.emit(result, f"{'Released' if release else 'Renewed'} {claim_id} ({result['state']}{left}).")
    return DONE


def handoff(
    context: Context,
    *,
    to: str | None,
    claims: list[str],
    items: list[str],
    state: str | None,
    next_steps: str | None,
) -> int:
    if not to:
        raise CommandError(
            "say who receives it: baton handoff --to <member or next-session>, or answer one with "
            "baton handoff accept|decline <hof_ id>"
        )
    held = context.held()
    tokens: list[dict[str, object]] = []
    for claim_id in claims:
        stored = held.get(claim_id)
        if stored is None or not isinstance(stored.get("fencing_token"), int):
            raise CommandError(f"{claim_id} is not a claim this device holds")
        tokens.append({"claim": claim_id, "fencing_token": stored["fencing_token"]})
    body: dict[str, Any] = {"claims": tokens, "items": items, "context": {}}
    if state:
        body["context"]["current_state"] = state
    if next_steps:
        body["context"]["next_steps"] = next_steps
    with context.client() as client:
        # The contract takes a member by mbr_ id only: an email or "me" is found first.
        body["receiver"] = (
            {"kind": "next_session"} if to == "next-session" else {"kind": "member", "member": member_id(client, to)}
        )
        body["session"] = context.session(client)
        created = client.create_handoff(cast(HandoffCreate, body))
    context.emit(created, f"Proposed handoff {created['id']} ({created['state']}) with {len(tokens)} claims.")
    return DONE


def items_list(
    context: Context,
    *,
    mine: bool,
    project_key: str | None,
    state: str | None,
    bucket: str | None,
    as_of: str | None = None,
) -> int:
    filters: dict[str, Any] = {
        "open": True if state is None else None,
        "state": state,
        "bucket": bucket,
        "as_of": as_of,
    }
    if mine:
        filters["assignee"] = "me"
    with context.client() as client:
        if project_key:
            resolution = client.resolve_project(key=project_key)
            if resolution.get("project") is None:
                raise CommandError(f"no project {project_key}", NOT_FOUND)
            filters["project"] = resolution["project"]["id"]  # type: ignore[index]
        found = list(
            client.iterate(client.list_items, **{key: value for key, value in filters.items() if value is not None})
        )
    lines = [f"{item['id']}  {item['state']:<11} {item['bucket']:<5} {item['title']}" for item in found]
    context.emit({"items": found}, "\n".join(lines) or "No open items.")
    return DONE


def items_show(context: Context, item_id: str, *, as_of: str | None = None) -> int:
    with context.client() as client:
        item = client.get_item(item_id, as_of=as_of)
    context.emit(item, f"{item['id']}  {item['state']}  {item['bucket']}  {item['title']}")
    return DONE


def task_transition(context: Context, item_id: str, event: str, *, reason: str | None) -> int:
    """``baton task start|done``: ``start`` takes the item's lock linked to this branch (R24.1)."""
    body: dict[str, Any] = {"event": event}
    if reason:
        body["reason"] = reason
    with context.client() as client:
        if event == "start":
            repository = context.repository()
            if repository is not None and repository.branch:
                body["branch"] = repository.branch
            body["session"] = context.session(client)
        item = client.transition_item(item_id, cast(ItemTransition, body))
    context.emit(item, f"{item['id']} is {item['state']}.")
    return DONE


def task_edit(
    context: Context,
    item_id: str,
    *,
    title: str | None,
    bucket: str | None,
    priority: str | None,
    reason: str | None,
) -> int:
    """Change an item against the version just read; a change of scope needs a reason (R23.3)."""
    body: dict[str, Any] = {
        key: value
        for key, value in (("title", title), ("bucket", bucket), ("priority", priority), ("reason", reason))
        if value is not None
    }
    if not set(body) - {"reason"}:
        raise CommandError("say what to change: --title, --bucket or --priority")
    with context.client() as client:
        current = client.get_item(item_id)
        item = client.update_item(item_id, cast(WorkItemUpdate, body), version=current["version"])
    context.emit(item, f"Changed {item['id']} (version {item['version']}).")
    return DONE


def items_add(context: Context, title: str, *, kind: str, project_key: str | None, bucket: str | None) -> int:
    watched = None if project_key else _watched_folder(context)
    with context.client() as client:
        if project_key:
            project = _project_by_key(client, project_key)
        elif watched is not None:  # a folder baton watch add mapped: its project (R14.7)
            project = watched[0].project
        else:
            project = _project(client, _repository(context), None)
        if project is None:
            raise CommandError("name the project: --project <key>, or run inside a bound repository")
        body: dict[str, Any] = {"type": kind, "project": project, "title": title}
        if bucket:
            body["bucket"] = bucket
        created = client.create_item(cast(WorkItemCreate, body))
    context.emit(created, f"Added {created['id']}.")
    return DONE


def trace(context: Context, node: str, *, direction: str | None, hops: int | None) -> int:
    if ":" not in node:
        watched = _watched_folder(context)
        key = _in_folder(watched[0], context.cwd, node) if watched else _wire(_repository(context), context.cwd, node)
        node = "path:" + key
    with context.client() as client:
        page = client.walk_trace(node=node, direction=direction, hops=hops)
    lines = [json.dumps(edge, ensure_ascii=False, sort_keys=True) for edge in page.get("edges", [])]
    context.emit(page, "\n".join(lines) or f"No trace links from {node}.")
    return DONE


def mcp_headers(context: Context, host: str | None = None, url: str | None = None) -> int:
    """The header helper of the MCP configurations: a session token for one signed-in server's ``/mcp`` only
    (C-DX-04), always an agent's own session and never the person's direct session (packaging.md, D728).

    The server is the origin of ``url`` (``--url``, Codex's table address: Codex tells the helper nothing about the
    server it calls), else the login origin, as for every command (D741). The host is ``claude-code`` when Claude
    Code's variable is set, else ``host`` (``--host codex``: Codex passes the helper no variable but PATH). Every
    refusal prints ``{}`` and one line on stderr before any token is read. The host runs it within its own timeout,
    as it runs a hook, so the device token's rotation gets a hook's budget.
    """
    from baton_cli.hook.entry import EVENT_BUDGET

    context = replace(context, rotation_budget=EVENT_BUDGET)
    try:
        context, origin = _mcp_server(context, url)
    except CommandError as error:
        return _no_token(context, str(error))
    if environment_token(context.environment):
        # Nothing stores a session token for BATON_TOKEN: a session started here would stay unused for its 12 hours.
        return _no_token(context, NO_MCP_SESSION_FROM_ENVIRONMENT)
    claude_code = context.environment.get("CLAUDE_CODE_MCP_SERVER_URL")
    passed = claude_code or context.environment.get("BATON_MCP_URL")  # BATON_MCP_URL is a URL check, not a host
    if passed and mcp_origin(passed) != origin:
        return _no_token(context, f"baton: mcp-headers prints no token for {passed}: it is not {origin}/mcp")
    host_kind = "claude-code" if claude_code else host
    if host_kind == "codex" and url is None:
        return _no_token(context, NO_MCP_SERVER)
    try:
        token = _hook_session_token(context, origin)
        if token is None and host_kind is None:
            return _no_token(context, NO_MCP_HOST)
        if token is None and host_kind is not None:
            token = _host_session_token(context, origin, host_kind)
    except (BatonError, CommandError) as error:  # CommandError: the store holds no device token to start a session
        return _no_token(context, f"baton: no session token for MCP ({error})")
    if not token:
        return _no_token(context, "baton: no session token is stored here; mcp-headers never prints the device token")
    context.out.write(json.dumps({"Authorization": f"Bearer {token}"}) + "\n")
    return DONE


def _mcp_server(context: Context, url: str | None) -> tuple[Context, str]:
    """The origin the header helper serves, and a context whose every call goes there.

    With ``url``, its origin, which must be a server this device is signed in to and the one ``BATON_URL`` names when
    set; ``BATON_TOKEN`` without ``BATON_URL`` is refused, as the token is the server's that ``BATON_URL`` would name,
    never the one ``--url`` names. The context then selects it as ``BATON_URL`` would, so the session, the device
    token and its rotation are that server's whichever login is the default. Without, the login origin."""
    if url is None:
        return context, context.origin()
    refused = f"baton: mcp-headers prints no token for {url}"
    origin = mcp_origin(url)
    if origin is None:
        raise CommandError(f"{refused}: it is not a baton server's /mcp")
    chosen = context.environment.get("BATON_URL", "").strip()
    if chosen:
        with contextlib.suppress(ValueError):  # not an origin at all, so never this one: named as it is written
            chosen = normalize_origin(chosen)
        if chosen != origin:
            raise CommandError(f"{refused}: BATON_URL names {chosen}")
    elif environment_token(context.environment):
        # BATON_TOKEN belongs to the server BATON_URL names; --url never stands in for it (D745, C-DX-03)
        raise CommandError(f"{refused}: BATON_TOKEN is set without BATON_URL")
    _, logins = load_logins(context.data)
    if origin not in logins:
        raise CommandError(
            f"{refused}: you are not signed in to {origin}; run baton login --url {origin}, or baton hooks install "
            "--codex to point Codex at the server you use"
        )
    return replace(context, environment={**context.environment, "BATON_URL": origin}), origin


def _no_token(context: Context, line: str) -> int:
    """A host reads the helper's output, not its exit code: ``{}`` with the reason on stderr, and exit 0."""
    context.warn(line)
    context.out.write("{}\n")
    return DONE


def _hook_session_token(context: Context, origin: str) -> str | None:
    """The token of the session the hooks started (``BATON_SESSION``) while the device stores it and the helper may
    print it; otherwise the host's own session stands in."""
    session = context.environment.get("BATON_SESSION")
    if not session:
        return None
    token = read_secret(session_item(origin, session), context.environment)
    if not token or _check_token(origin, session, token) != PRINTABLE:
        return None
    return token


def _host_session_token(context: Context, origin: str, host_kind: str) -> str | None:
    """The token of the host's own session for ``origin``: the stored one while the helper may print it, else a new
    session's, started with the device token, which replaces the host's entry in ``mcp-sessions.json``. A token the
    server refused leaves the credential store, which on macOS and Windows would keep it for good; the token of a
    direct session stays, as the person's terminal still uses it.

    Runs at once start one session: each holds the helper's lock from reading the stored session to keeping the new
    one, so the second reads the first's. A run that waited out the client's whole timeout goes on without it."""
    with contextlib.ExitStack() as held:
        with contextlib.suppress(TimeoutError):
            held.enter_context(FileLock(context.data / MCP_SESSIONS_LOCK, timeout=HOST_SESSION_WAIT))
        return _stored_or_new_host_session_token(context, origin, host_kind)


def _stored_or_new_host_session_token(context: Context, origin: str, host_kind: str) -> str | None:
    session = context.host_session(origin, host_kind)
    token = read_secret(session_item(origin, session), context.environment) if session else None
    if session and token:
        check = _check_token(origin, session, token)
        if check == PRINTABLE:
            return token
        if check == REFUSED:
            _remove_refused_token(context, origin, session)
    with context.client(device=True) as client:
        session = context.start_host_session(client, host_kind)
    return read_secret(session_item(origin, session), context.environment)


# Helpers -----------------------------------------------------------------------------------------------------


def _now() -> float:
    import time

    return time.time()


def _repository(context: Context) -> Repository:
    repository = context.repository()
    if repository is None:
        raise CommandError("run this inside a git repository, or a folder baton watch add mapped")
    return repository


def _watched_folder(context: Context) -> tuple[Any, str] | None:
    """The folder ``baton watch add`` mapped that holds the current folder, outside any git repository (R14.7)."""
    if context.repository() is not None:
        return None
    from baton_cli.watch.folders import covering

    return covering(context.data, context.cwd)


def _who_in_folder(context: Context, folder: Any, paths: list[str]) -> int:
    """``baton who`` and ``baton check`` in a watched folder: its source's paths, relative to the folder's root."""
    keys = [_in_folder(folder, context.cwd, path) for path in paths]
    try:
        with context.client() as client:
            body = {"project": folder.project, "source": folder.source, "paths": keys}
            result = client.check_paths(cast(CheckRequest, body))
    except (BatonUnavailableError, BatonProblemError) as error:
        # A folder has no cached policy to fail closed by: unreachable, or failing on its side, it fails open.
        if isinstance(error, BatonProblemError) and error.status < 500:
            raise
        context.emit({"decision": "allow", "offline": True}, "baton unreachable: working uncoordinated")
        return UNREACHABLE
    conflicted = any(item["status"] == "conflict" for item in result["results"])
    lines = [f"{item.get('path') or '-'}: {item['status']}" for item in result["results"]]
    if result.get("text"):
        lines.append(result["text"])
    context.emit(result, "\n".join(lines))
    return CONFLICT if conflicted or result["decision"] == "deny" else DONE


def _in_folder(folder: Any, cwd: str, path: str) -> str:
    """``path`` as a wire path of the watched folder's source, relative to the folder's root."""
    absolute = os.path.realpath(path if os.path.isabs(path) else os.path.join(cwd, path))
    key = to_wire_path(folder.root, absolute, case_insensitive=folder.case_insensitive)
    if key is None:
        raise CommandError(f"{path} is outside the watched folder {folder.root}")
    return key


def _wire(repository: Repository, cwd: str, path: str) -> str:
    absolute = path if os.path.isabs(path) else os.path.join(cwd, path)
    key = to_wire_path(repository.root, absolute, case_insensitive=repository.case_insensitive)
    if key is None:
        key = to_wire_path(
            os.path.realpath(repository.root), os.path.realpath(absolute), case_insensitive=repository.case_insensitive
        )
    if key is None:
        raise CommandError(f"{path} is outside the repository {repository.root}")
    return key


def _folder(repository: Repository, cwd: str) -> str | None:
    """The current folder as a wire path of the repository, or None at its root (or outside it)."""
    folder = to_wire_path(repository.root, cwd, case_insensitive=repository.case_insensitive)
    if folder is None:
        folder = to_wire_path(
            os.path.realpath(repository.root), os.path.realpath(cwd), case_insensitive=repository.case_insensitive
        )
    return folder or None


def place_of(client: BatonClient, repository: Repository, path: str | None, named: str | None) -> dict[str, str] | None:
    """Where paths of this repository live in baton: the project and the source, for a check or a claim.

    A project can hold several sources (a repository, a folder, a document library), so the source goes with the
    project: the one the remote resolves to for ``path`` (a prefix binding answers by path), or the one ``--source``
    names. None when no project binds the repository.
    """
    if named and named.startswith("src_"):
        return {"source": named}
    if repository.remote is None:
        raise CommandError(
            "this repository has no remote named origin, so baton cannot tell its project: name the source with "
            "--source <src_ id>"
        )
    resolution = client.resolve_project(remote=repository.remote, path=path)
    project = resolution.get("project")
    if project is None:
        return None
    if named:
        return {"project": project["id"], "source": _source_named(client, project["id"], named)}
    source = resolution.get("source")
    return {"project": project["id"], **({"source": source["id"]} if source else {})}


def _source_named(client: BatonClient, project: str, address: str) -> str:
    """A source of the project by the address ``baton source ls`` prints (display or normalized, without case)."""
    wanted = address.strip().casefold()
    for binding in client.list_bindings(project):
        found = binding["source"]
        if wanted in (str(found["display_url"]).casefold(), str(found["normalized_url"]).casefold()):
            return found["id"]
    raise CommandError(f"no source {address} in this project: baton source ls lists its sources", NOT_FOUND)


def _project(client: BatonClient, repository: Repository, path: str | None) -> str | None:
    if repository.remote is None:
        raise CommandError("this repository has no remote named origin, so baton cannot tell its project")
    resolution = client.resolve_project(remote=repository.remote, path=path)
    project = resolution.get("project")
    return project["id"] if project else None


def _project_by_key(client: BatonClient, key: str) -> str | None:
    project = client.resolve_project(key=key).get("project")
    return project["id"] if project else None


def _fencing_token(context: Context, client: BatonClient, claim_id: str) -> int:
    stored = context.held().get(claim_id, {}).get("fencing_token")
    if isinstance(stored, int):
        return stored
    current = client.get_claim(claim_id).get("fencing_token")
    if not isinstance(current, int):
        raise CommandError(f"{claim_id} has no fencing token for you: pass --fencing-token", INVALID)
    return current


def _check_token(origin: str, session: str, token: str) -> str:
    """Whether the header helper may print ``token``, the stored token of ``session``, by one getSession call with it.

    ``REFUSED`` when the session ended (409 ``session-ended``, ADR 0037 decision 3) or its token expired or was
    revoked (401 ``token-expired``, ``token-revoked``): macOS and Windows keep a session token past its 12 hours,
    only the Linux kernel keyring drops it. ``DIRECT`` when the answer names the person's direct session (host kind
    ``direct``, C-DX-04). Any other answer, or none, is ``PRINTABLE``: the host's own call then reports what is wrong.
    """
    try:
        with BatonClient(origin, token) as client:
            found = client.get_session(session)
    except BatonProblemError as problem:
        return REFUSED if problem.slug in REFUSED_SESSION_TOKEN else PRINTABLE
    except BatonError:
        return PRINTABLE
    return DIRECT if found.get("host_kind") == "direct" else PRINTABLE


def _remove_refused_token(context: Context, origin: str, session: str) -> None:
    """The host connects only with the helper's line, so a store that will not remove the dead token never stops it."""
    from baton_cli.credentials import CredentialStore

    try:
        CredentialStore(context.environment).delete(session_item(origin, session))
    except Exception as error:  # the store's own errors and keyring's, such as a locked keychain
        context.warn(
            f"baton: the credential store kept a session token the server refused ({error}); it no longer works"
        )
