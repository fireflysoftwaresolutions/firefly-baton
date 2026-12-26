"""``baton replay``: send the outage buffer in order once baton answers again (R8.11, R8.12, hooks.md "Replay").

Batches of at most 500 events and 50 sessions, oldest first, grouped by local session key; a session the server never
saw goes with its buffered start event. The server records each event once by ``(session, client.seq)``, so a
replay that runs twice adds nothing; it never grants or extends a claim, and reports edits that fell inside a claim
granted to someone else meanwhile. The heartbeat and the first successful hook after an outage start it.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from baton_cli.context import INVALID, UNREACHABLE, CommandError, Context
from baton_cli.credentials import installation_id
from baton_cli.hook.buffer import BufferedEvent, OutageBuffer
from baton_cli.hook.files import FileLock, read_json, write_json
from baton_cli.hook.origin import environment_token, load_logins
from baton_sdk import BatonClient, BatonProblemError, BatonUnavailableError
from baton_sdk.models import ReplayBatch, ReplayResult

MAX_EVENTS = 500
MAX_SESSIONS = 50


def main(context: Context, *, origin: str | None) -> int:
    target = origin or context.origin()
    _, logins = load_logins(context.data)
    login = logins.get(target)
    organization = (
        login.organization_id if login else ("environment" if environment_token(context.environment) else None)
    )
    if organization is None:
        raise CommandError(f"no login for {target}", INVALID)
    buffer = OutageBuffer(context.data, organization)
    try:
        with FileLock(buffer.folder / ".replay.lock", timeout=0.5), context.client(origin=target) as client:
            totals = replay(client, buffer, context.data, context.environment)
    except TimeoutError:
        return 0  # another replay is running
    except BatonUnavailableError:
        context.warn("baton unreachable: the buffer stays for the next try")
        return UNREACHABLE
    except BatonProblemError as problem:
        context.warn(f"baton refused the replay ({problem.slug}): {problem.detail or problem.title}")
        return INVALID
    context.emit(
        totals,
        f"Replayed {totals['accepted']} events ({totals['duplicates']} already recorded), "
        f"{len(totals['conflicts_after_outage'])} conflicts found after the outage.",
    )
    return 0


def replay(client: BatonClient, buffer: OutageBuffer, data: Path, environment: Mapping[str, str]) -> dict[str, Any]:
    totals: dict[str, Any] = {"accepted": 0, "duplicates": 0, "conflicts_after_outage": [], "not_applied": []}
    install_hash = hashlib.sha256(installation_id(dict(environment)).encode()).hexdigest()
    while True:
        records = buffer.pending(now=time.time())
        if not records:
            return totals
        batch, taken = build_batch(records, install_hash, buffer.gap())
        result: ReplayResult = client.replay(batch)
        buffer.acknowledge(taken)
        buffer.clear_gap()
        _adopt_sessions(data, result)
        totals["accepted"] += result["accepted"]
        totals["duplicates"] += result["duplicates"]
        totals["conflicts_after_outage"] += result["conflicts_after_outage"]
        totals["not_applied"] += result["not_applied"]


def build_batch(records: list[BufferedEvent], install_hash: str, gap: dict[str, int] | None) -> tuple[ReplayBatch, int]:
    """The next batch from the oldest records, and how many records it holds."""
    sessions: dict[str, dict[str, Any]] = {}
    taken = 0
    for record in records:
        if taken >= MAX_EVENTS or (record.local_key not in sessions and len(sessions) >= MAX_SESSIONS):
            break
        entry = sessions.setdefault(
            record.local_key,
            {"local_key": record.local_key, "server_session": record.server_session, "start": None, "events": []},
        )
        if record.event.get("event") == "session.start" and entry["server_session"] is None and entry["start"] is None:
            entry["start"] = record.event
        else:
            entry["events"].append(record.event)
        taken += 1
    batch: dict[str, Any] = {"install_id_hash": install_hash, "sessions": list(sessions.values())}
    if gap:
        batch["gap"] = gap
    return cast(ReplayBatch, batch), taken


def _adopt_sessions(data: Path, result: ReplayResult) -> None:
    """Give each session cache that worked under a local key the server's session id."""
    mapping = {item["local_key"]: item["session"] for item in result.get("sessions", [])}
    if not mapping:
        return
    for path in (data / "sessions").glob("*.json"):
        with FileLock(path.with_suffix(".lock")):
            cached = read_json(path) or {}
            local = cached.get("local_key")
            if isinstance(local, str) and local in mapping and not cached.get("session"):
                write_json(path, {**cached, "session": mapping[local]})
