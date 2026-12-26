"""Steps the scenarios share, in the contract's words: claims, the journal, hook answers and session handles."""

from __future__ import annotations

import re
import threading
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
from typing import Any

from e2e.harness.api import Api
from e2e.harness.contract import Contract
from e2e.harness.hosts import HookRun
from e2e.harness.journal import ScenarioStart
from e2e.harness.world import Project, Seat

# The briefing names the session handle (contracts/hooks.md, "Answers": "baton session: ses_…").
_HANDLE = re.compile(r"baton session: (ses_[0-9a-hjkmnp-tv-z]{26})")
OPTIONS = ("wait", "request_handoff", "pick_other_work")


def session_handle(runs: Iterable[HookRun]) -> str:
    """The baton session a session-start hook registered, read from the briefing the model received."""
    for run in runs:
        for text in run.model_text:
            found = _HANDLE.search(text)
            if found:
                return found.group(1)
    raise AssertionError("the session-start answer named no baton session handle")


def start_session(seat: Seat, *, host_kind: str = "claude-code", project: Project | None = None) -> str:
    """A session started through the API with heartbeat liveness and no heartbeat process: its lease is not renewed.

    With ``project`` the session works in that project, as a session must to receive a handoff's claims there.
    """
    body: dict[str, Any] = {
        "host_kind": host_kind,
        "host_session_id": f"{seat.device.name}-{uuid.uuid4()}",
        "hooks": "active",
    }
    if project is not None:
        body["project"] = project.id
    answer = seat.api.call("startSession", body=body)
    return str(answer.expect(201).json()["session"]["id"])


# The host's heartbeat period (contracts/openapi.yaml, heartbeatSession: "every 30 s"); stale comes after 90 s.
HEARTBEAT_SECONDS = 30.0


@contextmanager
def kept_alive(seat: Seat, session: str, *, every: float = HEARTBEAT_SECONDS) -> Iterator[None]:
    """Heartbeat ``session`` every ``every`` seconds while the block runs, as a host's heartbeat process does.

    A session started with ``start_session`` has no heartbeat process, so it goes stale after 90 s and its waiting
    claims expire instead of being granted (claims P7, P13). A scenario whose waiter must outlive that keeps it alive
    here. A heartbeat the server refuses fails the scenario when the block ends.
    """
    stop = threading.Event()
    refused: list[str] = []

    def beat() -> None:
        while not stop.wait(every):
            answer = seat.api.call("heartbeatSession", path={"sessionId": session}, body={})
            if answer.status != 200:
                refused.append(f"{answer.status} {answer.problem}")

    beating = threading.Thread(target=beat, name=f"heartbeat {session}", daemon=True)
    beating.start()
    try:
        yield
    finally:
        stop.set()
        beating.join(timeout=every)
    assert not refused, f"the server refused the heartbeats of {session}: {refused}"


def claim(
    api: Api,
    project: Project,
    patterns: list[str],
    *,
    session: str,
    mode: str = "exclusive",
    reason: str | None = None,
    wait: bool = False,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "resource": {"kind": "path", "project": project.id, "patterns": patterns},
        "mode": mode,
        "session": session,
        "wait": wait,
    }
    if reason is not None:
        body["reason"] = reason
    return api.call("createClaim", body=body).expect(200).json()


def release(api: Api, claim_id: str, fencing_token: int) -> dict[str, Any]:
    return (
        api.call("releaseClaim", path={"claimId": claim_id}, body={"fencing_token": fencing_token}).expect(200).json()
    )


def get_claim(api: Api, claim_id: str) -> dict[str, Any]:
    return api.call("getClaim", path={"claimId": claim_id}).expect(200).json()


# The running scenario's start in the shared journal (e2e/scenarios/conftest.py sets it for each scenario).
SCENARIO_START: ContextVar[ScenarioStart | None] = ContextVar("SCENARIO_START", default=None)


def journal(api: Api, **filters: str) -> list[dict[str, Any]]:
    """The running scenario's own journal entries matching the filters of ``listJournalEntries``, following the
    cursor to the end: entries earlier scenarios of the shared world recorded are never among them."""
    start = SCENARIO_START.get()
    entries = _journal_pages(api, {**filters, **(start.query() if start is not None else {})})
    return start.own(entries) if start is not None else entries


def scenario_start(api: Api) -> ScenarioStart:
    """Mark where a scenario's journal begins: the server's clock now (its ``Date`` header, to the second) and the
    entries already recorded within that second."""
    answer = api.call("getMe").expect(200)
    since = parsedate_to_datetime(answer.headers["date"])
    marked = ScenarioStart(since=since, earlier=frozenset())
    return ScenarioStart(
        since=since, earlier=frozenset(str(entry["id"]) for entry in _journal_pages(api, marked.query()))
    )


def _journal_pages(api: Api, query: dict[str, str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        page = api.call("listJournalEntries", query={**query, "cursor": cursor, "limit": 200}).expect(200).json()
        entries.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return entries


def only(entries: list[dict[str, Any]], what: str) -> dict[str, Any]:
    if len(entries) != 1:
        raise AssertionError(f"expected exactly one {what}, found {len(entries)}")
    return entries[0]


def names_the_holder(text: str, *, display_name: str, host: str, device: str) -> bool:
    """A conflict text that names who holds the claim: the person, the agent's host and the device (R6.1)."""
    return display_name in text and host in text and device in text


def hook_event(
    event: str,
    *,
    host_session_id: str,
    seq: int,
    paths: list[str] | None = None,
    host_kind: str = "claude-code",
    outage: bool = False,
) -> dict[str, Any]:
    """A canonical hook event as the CLI sends it, checked against the contract's ``HookEvent`` before use."""
    built: dict[str, Any] = {
        "v": 1,
        "event": event,
        "host": {
            "kind": host_kind,
            "detected_by": "payload",
            "event_name": {"edit.intent": "PreToolUse", "edit.done": "PostToolUse"}.get(event, "SessionStart"),
            "session_id": host_session_id,
        },
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
        "paths": [{"path": path, "op": "modify", "is_dir": False} for path in paths or []],
        "held_tokens": [],
        "client": {"seq": seq, "idempotency_key": f"{host_session_id}:{seq}", "outage": outage},
    }
    if event.startswith("edit."):
        built["tool"] = {"name": "Edit", "kind": "modify"}
    if event == "edit.done":
        built["done"] = {"outcome": "ok", "duration_ms": 12, "content_hashes": {}}
    Contract.load().validate("HookEvent", built)
    return built


def git_event(
    event: str,
    *,
    paths: list[str],
    head: str,
    session_hint: str | None = None,
    held_tokens: list[dict[str, Any]] | None = None,
    commit: dict[str, Any] | None = None,
    push: dict[str, Any] | None = None,
    key: str | None = None,
) -> dict[str, Any]:
    """A ``GitEvent`` as a git hook sends it, checked against the contract before use. ``key`` is the idempotency
    key, which a hook makes anew for each attempt."""
    built: dict[str, Any] = {
        "v": 1,
        "event": event,
        "repo": {"remote": "github.com/acme/payments", "branch": "main", "head": head},
        "session_hint": {"session": session_hint, "host_kind": None, "host_session_id": None},
        "paths": [{"path": path, "op": "modify"} for path in paths],
        "held_tokens": held_tokens or [],
        "commit": commit,
        "batch": {"index": 0, "count": 1},
        "client": {"idempotency_key": key or f"git-{event}-{head}"},
    }
    if push is not None:
        built["push"] = push
    Contract.load().validate("GitEvent", built)
    return built


def replay_batch(install_id_hash: str, *, local_key: str, events: list[dict[str, Any]]) -> dict[str, Any]:
    built = {"install_id_hash": install_id_hash, "sessions": [{"local_key": local_key, "events": events}]}
    Contract.load().validate("ReplayBatch", built)
    return built
