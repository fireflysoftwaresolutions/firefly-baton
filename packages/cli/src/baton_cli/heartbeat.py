"""``baton heartbeat``: the detached process that keeps a host session's leases alive (UC-6, ADR 0022 point 11).

Started by the session-start hook. Every 30 seconds, counted from the start of each beat, it renews the session (``POST
…/heartbeat``, 5-second budget, retried at the next interval), says whether hooks ran since the last beat, and sends the
outage buffer when there is one. It stops when the host process ends (a crash or a closed window: the leases then
expire), when the session ends, or when the server no longer knows the session or the token. A session token past its 12
hours, which macOS and Windows keep, beats again with the device token, which may renew its device's own sessions
(C-BE-12), until the hook stores the session's new token.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from baton_cli.context import Context
from baton_cli.hook.entry import CLOUD_TOKEN, problem_slug
from baton_cli.hook.files import read_json
from baton_cli.hook.host import HostWatch, find_host, process_info
from baton_cli.hook.origin import environment_token
from baton_cli.hook.secrets import device_item, read_secret, session_item
from baton_cli.hook.transport import Response, Unreachable, call

INTERVAL = 30.0
BUDGET = 5.0


def main(context: Context, *, cache: str, parent: int, hook_started: int | None = None) -> int:
    cache_file = Path(cache)
    host = find_host(parent, process_info)
    cache_file.with_suffix(".pid").write_text(f"{os.getpid()}\n", encoding="utf-8")
    try:
        return run(
            cache_file,
            host,
            context.environment,
            replay=lambda origin: replay_if_buffered(context, origin),
            hook_started=hook_started,
        )
    finally:
        cache_file.with_suffix(".pid").unlink(missing_ok=True)


def run(
    cache_file: Path,
    host: int,
    environment: dict[str, str],
    *,
    alive: Callable[[int], bool] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    replay: Callable[[str], None] | None = None,
    beats: int | None = None,
    hook_started: int | None = None,
) -> int:
    """Beat until the host or the session ends; ``beats`` bounds the loop in tests. ``hook_started`` is the start of
    the hook that found the host, as Windows counts it: a process that started later is not the host."""
    watch = HostWatch(host, hook_started=hook_started) if alive is None else None
    is_alive: Callable[[int], bool] = alive or (lambda _pid: watch is not None and watch.alive())
    seen = -1
    count = 0
    expired: set[str] = set()
    while beats is None or count < beats:
        count += 1
        started = time.monotonic()
        data = read_json(cache_file) or {}
        session, origin = data.get("session"), data.get("origin")
        if data.get("ended") or not isinstance(session, str) or not isinstance(origin, str) or not is_alive(host):
            return 0
        kept = data.get(CLOUD_TOKEN)  # a cloud session's own token, kept with its cache under BATON_TOKEN
        token = kept if isinstance(kept, str) and kept else environment_token(environment)
        stored = None if token else read_secret(session_item(origin, session), environment)
        if not token:
            token = stored if stored and stored not in expired else read_secret(device_item(origin), environment)
        if not token:
            return 0
        seq = data.get("seq") if isinstance(data.get("seq"), int) else 0
        repo = cast(dict[str, Any], data.get("repo") or {})
        body: dict[str, object] = {"activity": seq != seen and seen >= 0}
        if isinstance(repo.get("branch"), str):
            body["branch"] = repo["branch"]
        seen = cast(int, seq)
        answer = _beat(origin, session, token, body, environment)
        if answer is not None and token == stored and answer.status == 401 and problem_slug(answer) == "token-expired":
            expired.add(token)  # kept past its 12 hours: the device token renews the device's own session (C-BE-12)
            device = read_secret(device_item(origin), environment)
            if device:
                answer = _beat(origin, session, device, body, environment)
        if answer is not None and answer.status == 409 and problem_slug(answer) == "session-ended":
            _record_server_end(cache_file, session)  # the next hook starts a new session (ADR 0037 decision 3)
            return 0
        if answer is not None and answer.status in (401, 403, 404):
            return 0  # the session ended on the server, or the token was revoked
        if answer is not None and answer.status in (200, 204) and replay is not None:
            replay(origin)
        sleep(max(0.0, INTERVAL - (time.monotonic() - started)))  # the beat and the replay count in the 30 s
    return 0


def _beat(
    origin: str, session: str, token: str, body: dict[str, object], environment: dict[str, str]
) -> Response | None:
    """One renewal of ``session``; None when baton is unreachable (retried at the next interval)."""
    try:
        return call(
            "POST",
            origin,
            f"/v1/sessions/{session}/heartbeat",
            token=token,
            environment=environment,
            body=body,
            budget=BUDGET,
            connect=1.0,
        )
    except Unreachable:
        return None


def _record_server_end(cache_file: Path, session: str) -> None:
    """Keep in the session cache that the server ended ``session``, under the cache's lock."""
    from baton_cli.hook.cache import SessionCache

    cache = SessionCache(cache_file, read_json(cache_file) or {})
    cache.update(lambda data: data.update(server_ended=session) if data.get("session") == session else None)


def replay_if_buffered(context: Context, origin: str) -> None:
    """Send the outage buffer when it holds events; quietly, since nobody reads a detached process's output."""
    import io

    from baton_cli.hook.buffer import OutageBuffer
    from baton_cli.hook.origin import load_logins
    from baton_cli.replay import main as replay

    login = load_logins(context.data)[1].get(origin)
    organization = login.organization_id if login else ("environment" if environment_token(context.environment) else "")
    if organization and OutageBuffer(context.data, organization).pending(now=time.time()):
        quiet = Context(context.environment, out=io.StringIO(), err=io.StringIO())
        replay(quiet, origin=origin)
