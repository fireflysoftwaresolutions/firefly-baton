"""``baton hook claude-code <event>`` and ``baton hook codex <event>``: one host hook call (contracts/hooks.md).

Each call reads the host's JSON payload from stdin (bytes, at most 4 MiB, UTF-8), parses it into a canonical event,
sends it to baton within the network budget, and prints the host's output shape on stdout, ASCII only. It always
exits 0 and never blocks the host: anything unexpected allows the action (fail open), and only a fail-closed
project denies edits while baton is unreachable.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import cast

from baton_cli.hook import cache as session_cache
from baton_cli.hook import watched
from baton_cli.hook.buffer import BufferedEvent, OutageBuffer
from baton_cli.hook.cache import SessionCache
from baton_cli.hook.debug import debug
from baton_cli.hook.files import data_dir, read_json, write_json
from baton_cli.hook.git import Repository, blob_hashes, ignored_paths, resolve_repository
from baton_cli.hook.origin import Selection, environment_token, load_logins, select_origin
from baton_cli.hook.outage import OutageWindow
from baton_cli.hook.policy import offline_answer
from baton_cli.hook.secrets import device_item, read_secret, session_item
from baton_cli.hook.spawn import baton_command, spawn_detached
from baton_cli.hook.transport import Response, Unreachable, call
from baton_protocol.hooks import Client, HookEvent, Host, Repo
from baton_protocol.hooks.detect import detect_host
from baton_protocol.hooks.parse import HOST_EVENTS, DeclaredHost, Ignored, ParseContext, Unparsable, parse_payload
from baton_protocol.hooks.render import Decision, render

MAX_STDIN = 4 * 1024 * 1024
HOST_ARGUMENTS = ("claude-code", "codex")
START_BUDGET = 3.0
EVENT_BUDGET = 1.5
END_BUDGET: Mapping[str, float] = {"claude-code": 0.9, "codex": 0.7}
AFTER_NETWORK = 0.1
"""Kept out of each budget: the interpreter's own start before ``main`` runs, and the buffering and answer after the
network gives up, so that the hook call as the host times it ends within its budget (NFR-4)."""
CONNECT_BUDGET = 0.5
"""The least a network call gets however slow the start was: a slow start never becomes a false outage."""
UNKNOWN_HOST_TEXT = "baton: unknown host shape; working uncoordinated for this session"
UNPARSABLE_TEXT = "baton: this hook payload could not be read; working uncoordinated for it"
SIGNED_OUT_TEXT = "baton: this device is not signed in; run baton login"
REFUSED_TEXT = "baton: the server refused this device ({slug}); run baton doctor"
CLOUD_TOKEN = "cloud_session_token"  # noqa: S105 - the cache key, not a secret
"""Where a cloud session's token is kept in its cache."""
_TEXT_EVENTS = frozenset({"session.start", "turn.start", "edit.intent", "edit.done"})


def main(arguments: list[str], *, started: float | None = None) -> int:
    """Entry of ``baton hook <host> <event>``; prints one JSON object and returns 0 whatever happens.

    ``started`` is the ``time.monotonic()`` of the process's start, from which every network budget counts.
    """
    output = "{}"
    try:
        raw = sys.stdin.buffer.read(MAX_STDIN + 1)
        output = run(arguments, raw, os.environ, started=started)
    except Exception as error:  # the host must never see a crash: allow and stay quiet
        debug(os.environ, f"hook failed: {type(error).__name__}: {error}")
        output = "{}"
    sys.stdout.write(output + "\n")
    sys.stdout.flush()
    if started is not None:  # what an end-to-end check reads to time the decision (AC-40, OQ-133)
        debug(os.environ, f"answered in {(time.monotonic() - started) * 1000:.1f} ms from the hook's start")
    return 0


def run(
    arguments: list[str],
    raw: bytes,
    environment: Mapping[str, str],
    *,
    now: Callable[[], float] = time.time,
    spawn: Callable[[list[str]], tuple[int, bool] | None] = spawn_detached,
    started: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    if len(arguments) < 1 or arguments[0] not in HOST_ARGUMENTS:
        return "{}"
    declared: DeclaredHost = "claude-code" if arguments[0] == "claude-code" else "codex"
    return HookRun(
        declared, environment, now, spawn, started=clock() if started is None else started, clock=clock
    ).handle(raw)


class HookRun:
    def __init__(
        self,
        declared: DeclaredHost,
        environment: Mapping[str, str],
        now: Callable[[], float],
        spawn: Callable[[list[str]], tuple[int, bool] | None],
        *,
        started: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.declared: DeclaredHost = declared
        self.environment = environment
        self.now = now
        self.spawn = spawn
        self.data = data_dir(environment)
        self.started = started
        self.clock = clock

    def left(self, budget: float) -> float:
        """What remains of ``budget`` for the next network call, counted from the process's start (NFR-4): the
        start-up, the repository facts and any earlier call of this hook come out of it, never on top of it."""
        remaining = budget - (self.clock() - self.started) - AFTER_NETWORK
        return max(remaining, min(budget, CONNECT_BUDGET))

    # The flow ---------------------------------------------------------------------------------------------

    def handle(self, raw: bytes) -> str:
        payload = _decode(raw)
        if payload is None:
            return self._unparsable_without_session("edit.intent")
        host_session = payload.get("session_id")
        detection = detect_host(payload, self.environment)
        host = detection.kind if detection.kind != "unknown" else self.declared
        if not isinstance(host_session, str) or not host_session:
            result = parse_payload(payload, self.environment, self._context(None), declared=self.declared)
            return "{}" if isinstance(result, Ignored) else self._unparsable_without_session("edit.intent")
        cache = SessionCache.open(self.data, host, host_session)
        if payload.get("hook_event_name") in watched.EDIT_EVENTS:
            self._report_watched(cache, payload)
        starting = payload.get("hook_event_name") == "SessionStart"
        if not starting and cache.data.get("coordinated") is False:
            return "{}"
        if not starting and cache.data.get("unknown_reported"):
            return self._pending_only(cache, payload)
        repository = self._repository(cache, payload)
        result = parse_payload(payload, self.environment, self._context(repository), declared=self.declared)
        if isinstance(result, Ignored):
            return "{}"
        if isinstance(result, Unparsable):
            return self._unparsable(cache, result, host_session)
        return self._event(cache, result, repository)

    def _event(self, cache: SessionCache, event: HookEvent, repository: Repository | None) -> str:
        tool_use_id = event.host.tool_use_id
        if event.event == "edit.intent" and tool_use_id:
            earlier = cache.seen(tool_use_id, self.now())
            if earlier is not None:
                return earlier
        selection = select_origin(self.data, self.environment)
        if event.host.kind == "unknown":
            return self._unknown(cache, self._numbered(cache, event, repository), selection)
        event = self._with_repository_facts(cache, event, repository)
        if event.event == "edit.intent" and not event.paths:
            return "{}"
        event = self._numbered(cache, event, repository)
        if selection.origin is None:
            output = self._without_origin(cache, event, selection)
        elif event.event == "session.start":
            output = self._start(cache, event, selection)
        elif event.event == "session.end":
            output = self._end(cache, event, selection)
        else:
            output = self._send(cache, event, selection)
        if event.event == "edit.intent" and tool_use_id:
            cache.update(lambda data: session_cache.remember_output(data, tool_use_id, output, self.now()))
        return output

    # Steps ------------------------------------------------------------------------------------------------

    def _report_watched(self, cache: SessionCache, payload: Mapping[str, object]) -> None:
        """Keep the files of watched folders this tool call names, as evidence for ``baton watch`` (agent_report)."""
        roots = watched.watched_roots(self.data)
        if not roots:
            return
        files = watched.in_watched_folders(watched.edited_files(payload), roots)
        if files:
            cache.update(lambda data: watched.remember_reported(data, files, self.now()))

    def _context(self, repository: Repository | None) -> ParseContext:
        return ParseContext(
            root=repository.root if repository else None,
            repo=Repo(remote=repository.remote, branch=repository.branch, head=repository.head) if repository else None,
            client=Client(seq=1, idempotency_key="unassigned"),
            case_insensitive=repository.case_insensitive if repository else False,
            realpath=os.path.realpath,
            exists=os.path.exists,
        )

    def _repository(self, cache: SessionCache, payload: Mapping[str, object]) -> Repository | None:
        cached = cache.repository(self.now())
        if cached is not False:
            return cast(Repository | None, cached)
        cwd = payload.get("cwd")
        found = resolve_repository(cwd if isinstance(cwd, str) and cwd else os.getcwd())
        cache.update(lambda data: session_cache.remember_repository(data, found, self.now()))
        return found

    def _with_repository_facts(self, cache: SessionCache, event: HookEvent, repository: Repository | None) -> HookEvent:
        """Name a ``session.start``'s directory from the repository's root (``repo.path``), so the server picks the
        project of the path-prefix binding that covers it; drop git-ignored paths (R8.8), asking git only about paths
        it has not answered for in 10 seconds; add git blob hashes to an ``edit.done`` (R39.4)."""
        if repository is not None and event.event == "session.start" and event.repo is not None:
            return replace(event, repo=replace(event.repo, path=repository.prefix))
        if repository is None or event.event not in ("edit.intent", "edit.done") or not event.paths:
            return event
        ignored, unknown = cache.ignore_answers([entry.path for entry in event.paths], self.now())
        if unknown:
            found = ignored_paths(repository.root, unknown)
            ignored |= found
            answers = {key: key in found for key in unknown}
            cache.update(lambda data: session_cache.remember_ignored(data, answers, self.now()))
        paths = tuple(entry for entry in event.paths if entry.path not in ignored)
        event = replace(event, paths=paths)
        if event.done is not None:
            hashed = [entry.path for entry in paths if entry.op not in ("delete", "move_from")]
            event = replace(event, done=replace(event.done, content_hashes=blob_hashes(repository.root, hashed)))
        return event

    def _numbered(self, cache: SessionCache, event: HookEvent, repository: Repository | None) -> HookEvent:
        seq, prefix = cache.update(session_cache.next_sequence)
        held = cache.held_tokens(event.paths, case_insensitive=bool(repository and repository.case_insensitive))
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(self.now())) + f".{int(self.now() % 1 * 1e6):06d}Z"
        return replace(event, held_tokens=held, client=Client(seq=seq, idempotency_key=f"{prefix}:{seq}", time=stamp))

    def _start(self, cache: SessionCache, event: HookEvent, selection: Selection) -> str:
        origin = cast(str, selection.origin)
        cache.update(lambda data: data.update(origin=origin, ended=False))
        token = selection.environment_token or read_secret(device_item(origin), self.environment)
        if not token:
            return self._render(event, "allow", SIGNED_OUT_TEXT)
        if not selection.environment_token:
            from baton_cli.hook.rotation import rotate_if_due

            # The rotation, its wait for another process's rotation included, leaves the session's start the rest of
            # the start budget.
            budget = min(self.left(START_BUDGET), EVENT_BUDGET)
            token = rotate_if_due(
                self.data,
                origin,
                token,
                self.environment,
                now=self.now(),
                budget=budget,
                deadline=self.clock() + budget,
                clock=self.clock,
            )
        response = self._deliver(cache, origin, "POST", "/v1/sessions", token, event, START_BUDGET)
        if response is None:
            return self._offline(cache, event, origin)
        started = response.json()
        if response.status not in (200, 201) or not isinstance(started, dict):
            return self._refused(event, response)
        fields = cast(dict[str, object], started)
        session = _field(fields, "session")
        answer = _field(fields, "answer")
        session_id = session.get("id")
        if not isinstance(session_id, str):
            return self._render(event, "allow", "")
        project = _field(session, "project").get("key")
        adopted = _field(fields, "briefing").get("adopted_claims")
        cache.update(lambda data: self._remember_start(data, session_id, project, answer, adopted))
        self._keep_session_token(cache, event, selection, origin, session_id, _field(fields, "session_token"))
        if answer.get("coordinated") is not False:
            self._start_heartbeat(cache)
        text = _text(answer)
        if selection.warning:
            text = f"{selection.warning}\n{text}" if text else selection.warning
        return self._render(event, "allow", text)

    def _send(self, cache: SessionCache, event: HookEvent, selection: Selection) -> str:
        origin = cast(str, selection.origin)
        session = cache.session
        if session is None:
            return self._offline(cache, event, origin)
        stored = self._stored_token(selection, origin, session, cache)
        token = stored or self._standing_token(selection, origin)
        if not token:
            return self._render(event, "allow", "")
        path = f"/v1/sessions/{session}/events"
        response = self._deliver(cache, origin, "POST", path, token, event, EVENT_BUDGET)
        if response is not None and _session_over(cache, session, response, renewable=stored is not None):
            response = self._restart_and_resend(cache, event, selection)
        if response is None:
            return self._offline(cache, event, origin)
        answer = response.json()
        if response.status != 200 or not isinstance(answer, dict):
            return self._refused(event, response)
        fields = cast(dict[str, object], answer)
        cache.update(lambda data: session_cache.apply_answer(data, fields))
        decision = _decision(fields)
        text = _text(fields)
        if event.event == "edit.intent" and decision == "warn" and text:
            cache.update(lambda data: data.update(pending_text=text))
        if event.event == "edit.done":
            queued = cache.text("pending_text")
            if queued:
                cache.update(lambda data: data.pop("pending_text", None))
                text = f"{queued}\n{text}" if text else queued
        return self._render(event, decision, text)

    def _restart_and_resend(self, cache: SessionCache, event: HookEvent, selection: Selection) -> Response | None:
        """The session ended (stale for 60 minutes, or ended elsewhere) or its token expired: start it again with the
        device token and its own heartbeat, then send the event again (ADR 0037 decision 3). A session still live on
        the server resumes under the same id with a new token and keeps the claims it holds. The cache keeps the
        session until a new one arrives, so a restart that fails leaves the heartbeat beating it and the next event
        tries again."""
        origin = cast(str, selection.origin)
        token = selection.environment_token or read_secret(device_item(origin), self.environment)
        if not token:
            return None
        start = replace(
            event,
            event="session.start",
            host=replace(event.host, event_name="SessionStart", source="resume", tool_use_id=None),
            tool=None,
            paths=(),
            outside_count=0,
            held_tokens=(),
            done=None,
            usage=None,
        )
        start = self._numbered(cache, start, None)
        response = self._deliver(cache, origin, "POST", "/v1/sessions", token, start, EVENT_BUDGET)
        if response is not None and 400 <= response.status < 500:
            return response  # the server refused the start (a revoked or expired device token): a refusal, no outage
        started = response.json() if response is not None else None
        if response is None or response.status not in (200, 201) or not isinstance(started, dict):
            return None
        fields = cast(dict[str, object], started)
        session_id = _field(fields, "session").get("id")
        if not isinstance(session_id, str):
            return None
        answer = _field(fields, "answer")
        cache.update(lambda data: self._remember_start(data, session_id, None, answer))
        cache.update(lambda data: (data.update(ended=False), data.pop("server_ended", None)))
        self._keep_session_token(cache, event, selection, origin, session_id, _field(fields, "session_token"))
        if answer.get("coordinated") is not False:
            self._start_heartbeat(cache)
        event = replace(event, client=replace(event.client, idempotency_key=f"{session_id}:{event.client.seq}"))
        token = self._session_token(selection, origin, session_id, cache) or token
        return self._deliver(cache, origin, "POST", f"/v1/sessions/{session_id}/events", token, event, EVENT_BUDGET)

    def _end(self, cache: SessionCache, event: HookEvent, selection: Selection) -> str:
        origin = cast(str, selection.origin)
        session = cache.session
        pid = cache.data.get("heartbeat_pid")
        cache.update(lambda data: data.update(ended=True, ended_at=self.now()))
        if isinstance(pid, int):
            _stop(pid)
        if session is None:
            self._offline(cache, event, origin)
            return "{}"
        stored = self._stored_token(selection, origin, session, cache)
        token = stored or self._standing_token(selection, origin)
        if not token:
            return "{}"
        answer = self._end_call(origin, session, token, event, self.left(END_BUDGET[self.declared]))
        if stored and answer is not None and answer.status == 401 and problem_slug(answer) == "token-expired":
            # Kept past its 12 hours: the device token ends its device's own session (C-BE-12), within what remains
            # of the end's budget and never past it.
            rest = END_BUDGET[self.declared] - (self.clock() - self.started) - AFTER_NETWORK
            device = read_secret(device_item(origin), self.environment) if rest > 0 else None
            if device:
                self._end_call(origin, session, device, event, rest)
        return "{}"

    def _end_call(self, origin: str, session: str, token: str, event: HookEvent, budget: float) -> Response | None:
        """Fire and forget: the lease expires if the end never arrives (R12.10); None when unreachable."""
        try:
            return call(
                "POST",
                origin,
                f"/v1/sessions/{session}:end",
                token=token,
                environment=self.environment,
                body={"reason": "host_end"},
                idempotency_key=event.client.idempotency_key,
                budget=budget,
                connect=min(0.5, budget),
            )
        except Unreachable:
            return None

    def _unknown(self, cache: SessionCache, event: HookEvent, selection: Selection) -> str:
        """Report an unknown host shape once per session with its key names, then work uncoordinated (R12.6)."""
        cache.update(lambda data: data.update(unknown_reported=True))
        origin = selection.origin
        if origin is not None:
            if event.event == "session.start":
                token = selection.environment_token or read_secret(device_item(origin), self.environment)
                if token:
                    self._deliver(cache, origin, "POST", "/v1/sessions", token, event, START_BUDGET)
            elif cache.session is not None:
                token = self._session_token(selection, origin, cache.session)
                if token:
                    self._deliver(
                        cache, origin, "POST", f"/v1/sessions/{cache.session}/events", token, event, EVENT_BUDGET
                    )
        output = self._render(event, "allow", UNKNOWN_HOST_TEXT)
        if output == "{}":
            cache.update(lambda data: data.update(pending_text=UNKNOWN_HOST_TEXT))
        return output

    def _pending_only(self, cache: SessionCache, payload: Mapping[str, object]) -> str:
        """An uncoordinated session prints nothing, except a warning still waiting to be shown."""
        text = cache.text("pending_text")
        name = payload.get("hook_event_name")
        event = {
            "SessionStart": "session.start",
            "UserPromptSubmit": "turn.start",
            "PreToolUse": "edit.intent",
            "PostToolUse": "edit.done",
        }.get(name if isinstance(name, str) else "")
        if not text or event is None:
            return "{}"
        cache.update(lambda data: data.pop("pending_text", None))
        return render(self.declared, event, "allow", text)  # type: ignore[arg-type]

    def _without_origin(self, cache: SessionCache, event: HookEvent, selection: Selection) -> str:
        """No server to call: not signed in, or BATON_URL names a server without a login (C-DX-03)."""
        if selection.refused:
            warned = cache.data.get("origin_warned") is True
            cache.update(lambda data: data.update(origin_warned=True))
            decision, text = offline_answer(event, cache.policy, project=cache.text("project"), warn=False)
            if not warned and event.event in _TEXT_EVENTS:
                text = f"{selection.warning}\n{text}" if text else cast(str, selection.warning)
            return self._render(event, decision, text)
        if event.event == "session.start":
            _, logins = load_logins(self.data)
            return self._render(event, "allow", selection.warning or ("" if logins else SIGNED_OUT_TEXT))
        return "{}"

    def _offline(self, cache: SessionCache, event: HookEvent, origin: str) -> str:
        """Buffer the event and decide by the cached policy (fail open by default)."""
        organization = self._organization(origin)
        if organization is not None:
            record = BufferedEvent(
                local_key=cache.text("local_key") or cache.session or event.host.session_id,
                server_session=cache.session,
                event=replace(event, client=replace(event.client, outage=True)).to_json(),
                at=self.now(),
            )
            OutageBuffer(self.data, organization).append(record, now=self.now())
        window = OutageWindow(self.data, origin)
        warn = event.event in _TEXT_EVENTS and window.warn_due(now=self.now())
        decision, text = offline_answer(event, cache.policy, project=cache.text("project"), warn=warn)
        return self._render(event, decision, text)

    def _unparsable(self, cache: SessionCache, result: Unparsable, host_session: str) -> str:
        """Allow, warn once per session and report the payload's key names, never its values (C-DX-08)."""
        event = HOST_EVENTS.get(result.event_name or "")
        if cache.data.get("unparsable_warned") is True:
            return "{}"
        cache.update(lambda data: data.update(unparsable_warned=True))
        debug(self.environment, f"unparsable payload: {result.reason}; keys {', '.join(result.keys)}")
        selection = select_origin(self.data, self.environment)
        session = cache.session
        if event is not None and session is not None and selection.origin is not None:
            report = HookEvent(
                event=event,
                host=Host(
                    kind="unknown", detected_by="declared", event_name=result.event_name or "", session_id=host_session
                ),
                client=Client(seq=1, idempotency_key="unassigned"),
                unknown_keys=result.keys,
            )
            report = self._numbered(cache, report, None)
            token = self._session_token(selection, selection.origin, session)
            if token:
                self._deliver(
                    cache, selection.origin, "POST", f"/v1/sessions/{session}/events", token, report, EVENT_BUDGET
                )
        return render(self.declared, event or "edit.intent", "allow", UNPARSABLE_TEXT)

    def _unparsable_without_session(self, event_name: str) -> str:
        marker = self.data / "unparsable-warned.json"
        stored = read_json(marker) or {}
        at = stored.get("at")
        if isinstance(at, int | float) and self.now() - float(at) < 3600:
            return "{}"
        write_json(marker, {"at": self.now()})
        return render(self.declared, event_name, "allow", UNPARSABLE_TEXT)  # type: ignore[arg-type]

    # Network and local state ------------------------------------------------------------------------------

    def _deliver(
        self, cache: SessionCache, origin: str, method: str, path: str, token: str, event: HookEvent, budget: float
    ) -> Response | None:
        """Send one event within what remains of ``budget``, honoring the outage window; None when unreachable."""
        del cache
        window = OutageWindow(self.data, origin)
        state = window.state(now=self.now())
        if state == "skip":
            return None
        if state == "probe":
            try:
                probe = min(self.left(budget), 1.0)
                call("GET", origin, "/v1/meta", token=None, environment=self.environment, budget=probe)
            except Unreachable:
                window.failed(now=self.now())
                return None
            window.recovered()
            self.spawn(baton_command("replay", "--origin", origin))
        try:
            return call(
                method,
                origin,
                path,
                token=token,
                environment=self.environment,
                body=event.to_json(),
                idempotency_key=event.client.idempotency_key,
                budget=self.left(budget),
            )
        except Unreachable as error:
            debug(self.environment, f"{method} {path}: {error.reason}")
            if error.outage:
                window.failed(now=self.now())
            return None

    def _session_token(
        self, selection: Selection, origin: str, session: str, cache: SessionCache | None = None
    ) -> str | None:
        """The session's own token; the device token when the session token is not stored (C-BE-12)."""
        return self._stored_token(selection, origin, session, cache) or self._standing_token(selection, origin)

    def _stored_token(
        self, selection: Selection, origin: str, session: str, cache: SessionCache | None = None
    ) -> str | None:
        """The session token stored at the session's start. Under ``BATON_TOKEN``, which is sent for all, only a cloud
        session's, kept with its cache (``_keep_session_token``)."""
        if selection.environment_token:
            kept = cache.data.get(CLOUD_TOKEN) if cache is not None and cache.session == session else None
            return kept if isinstance(kept, str) and kept else None
        return read_secret(session_item(origin, session), self.environment)

    def _keep_session_token(
        self,
        cache: SessionCache,
        event: HookEvent,
        selection: Selection,
        origin: str,
        session: str,
        issued: Mapping[str, object],
    ) -> None:
        """Keep the token a start returned for the session's other calls: in the credential store; in a cloud, where
        ``BATON_TOKEN`` holds the member's connector token and nothing is stored, with the session's cache, which only
        its owner reads, as the cloud keeps no credential store (contracts/hooks.md "Cloud sessions")."""
        secret = issued.get("token")
        if not isinstance(secret, str):
            return
        if not selection.environment_token:
            self._store_session_token(origin, session, secret)
        elif event.host.cloud:
            cache.update(lambda data: data.update({CLOUD_TOKEN: secret}))

    def _standing_token(self, selection: Selection, origin: str) -> str | None:
        """What stands in for a session token: ``BATON_TOKEN``, or the device token (C-BE-12)."""
        return selection.environment_token or read_secret(device_item(origin), self.environment)

    def _store_session_token(self, origin: str, session: str, secret: str) -> None:
        from baton_cli.credentials import CredentialStore, CredentialStoreError

        try:
            CredentialStore(dict(self.environment)).set(session_item(origin, session), secret, expires_in=12 * 3600)
        except CredentialStoreError as error:
            debug(self.environment, f"session token not stored, the device token stands in: {error}")

    def _remember_start(
        self,
        data: dict[str, object],
        session: str,
        project: object,
        answer: dict[str, object],
        adopted: object = None,
    ) -> None:
        if data.get("session") != session:
            data["held"] = []
        data["session"] = session
        data["started_at"] = data.get("started_at", self.now())
        if isinstance(project, str):
            data["project"] = project
        session_cache.apply_answer(data, answer)
        session_cache.adopt_claims(data, adopted)

    def _start_heartbeat(self, cache: SessionCache) -> None:
        old = cache.data.get("heartbeat_pid")
        if isinstance(old, int) and process_alive(old):
            return
        from baton_cli.hook import host

        # Found now, while the hook's launchers still run: the heartbeat starts after they may have ended.
        found = host.find_host(os.getppid(), host.process_info)
        arguments = ["heartbeat", "--cache", str(cache.path), "--parent", str(found)]
        hook_started = host.own_start()  # Windows: a process given the host's id from now on is not the host
        if hook_started is not None:
            arguments += ["--hook-started", str(hook_started)]
        started = self.spawn(baton_command(*arguments))
        if started is not None:
            pid, broke_away = started
            cache.update(lambda data: data.update(heartbeat_pid=pid, liveness="heartbeat" if broke_away else "calls"))

    def _organization(self, origin: str) -> str | None:
        _, logins = load_logins(self.data)
        login = logins.get(origin)
        if login is not None and login.organization_id:
            return login.organization_id
        return "environment" if environment_token(self.environment) else None

    def _render(self, event: HookEvent, decision: Decision, text: str) -> str:
        return render(self.declared, event.event, decision, text)

    def _refused(self, event: HookEvent, response: Response) -> str:
        """A 4xx answer: allow (the server decides when it can, and this was not a decision); say why once."""
        slug = problem_slug(response)
        debug(self.environment, f"the server answered {response.status} {slug}")
        if response.status in (401, 403) and event.event == "session.start":
            text = SIGNED_OUT_TEXT if response.status == 401 else REFUSED_TEXT.format(slug=slug or response.status)
            return self._render(event, "allow", text)
        return self._render(event, "allow", "")


def _decode(raw: bytes) -> dict[str, object] | None:
    if len(raw) > MAX_STDIN:
        return None
    try:
        payload: object = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return cast(dict[str, object], payload) if isinstance(payload, dict) else None


def _field(fields: Mapping[str, object], key: str) -> dict[str, object]:
    value = fields.get(key)
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _text(answer: Mapping[str, object]) -> str:
    value = answer.get("text")
    return value if isinstance(value, str) else ""


def problem_slug(response: Response) -> str:
    """The problem type's slug of an answer (``…/problems/session-ended`` → ``session-ended``), or ``""``."""
    problem = response.json()
    kind = cast(dict[str, object], problem).get("type") if isinstance(problem, dict) else None
    return kind.rsplit("/", 1)[-1] if isinstance(kind, str) else ""


def _session_over(cache: SessionCache, session: str, response: Response, *, renewable: bool) -> bool:
    """Whether an answer means the session starts again (ADR 0037 decision 3): 409 ``session-ended`` (the ended
    session's own token), 404 (the device token standing in names a session no longer live), 401 ``token-expired``
    of a stored session token (``renewable``: past its 12 hours, which macOS and Windows keep; the start resumes a
    live session), or 401 ``token-revoked`` for a session this device already saw end. Any other 401 is a revoked,
    lost or expired credential, which a start would send again as it is: an expired ``BATON_TOKEN`` or device token."""
    if response.status == 404:
        return True
    slug = problem_slug(response)
    if response.status == 409:
        return slug == "session-ended"
    if response.status == 401 and slug == "token-expired":
        return renewable
    if response.status == 401 and slug == "token-revoked":
        return cache.data.get("ended") is True or cache.data.get("server_ended") == session
    return False


def _decision(answer: Mapping[str, object]) -> Decision:
    value = answer.get("decision")
    if value == "deny":
        return "deny"
    return "warn" if value == "warn" else "allow"


def process_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # type: ignore[attr-defined]  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))  # type: ignore[attr-defined]
        ctypes.windll.kernel32.CloseHandle(handle)  # type: ignore[attr-defined]
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _stop(pid: int) -> None:
    """End the session's heartbeat; on Windows ``os.kill`` with SIGTERM terminates the process."""
    import signal

    if process_alive(pid):
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)
