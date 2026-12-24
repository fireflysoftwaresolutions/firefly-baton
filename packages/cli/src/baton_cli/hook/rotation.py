"""The device token rotates on use at most once a day, one rotation at a time per device (ADR 0009 decision 3).

The server revokes the whole token family when two rotations of one token race (C-BE-11): a second rotation under
another ``Idempotency-Key`` reads as a stolen token, logs the device out and ends its sessions. Hooks run in parallel
(two agents starting, parallel tool calls), so the CLI keeps one rotation at a time per origin with the lock file
``rotation/<origin>.lock`` in the data directory. It is the one lock held across a network call, bounded by that
call's budget: whoever waits for it then finds the rotation the holder recorded and uses the token it stored. A hook,
and the header helper a host runs like one, waits for it only until its own deadline and then goes on with the token
it has, which stays valid. The ``Idempotency-Key`` comes from the token being rotated, so a retry after a crash
replays that rotation (the server answers it again) instead of starting a second one.

A rotation waits for the network like any other call: while the outage window skips it or waits for its probe,
nothing rotates, and a rotation baton does not answer opens the window (hooks.md, "Timeouts and budgets").

``rotation/<origin>.json`` keeps when the token last rotated, never the token. A device with no record (signed in
before this) starts its day at its first use here; ``baton login`` starts it with the new token.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from baton_cli.hook.debug import debug
from baton_cli.hook.files import FileLock, read_json, write_json
from baton_cli.hook.outage import OutageWindow
from baton_cli.hook.secrets import device_item, read_secret
from baton_cli.hook.transport import Unreachable, call

ROTATE_AFTER_SECONDS = 24 * 3600.0
WAIT_SECONDS = 6.0
"""How long a second process waits for the rotation lock: longer than any rotation call's budget."""
_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def _paths(data: Path, origin: str) -> tuple[Path, Path]:
    name = _SAFE.sub("_", origin)
    return data / "rotation" / f"{name}.json", data / "rotation" / f".{name}.lock"


def record(data: Path, origin: str, *, now: float) -> None:
    """Note that the device token of ``origin`` is new as of ``now`` (a login, a rotation)."""
    write_json(_paths(data, origin)[0], {"rotated_at": now})


def _last(data: Path, origin: str) -> float | None:
    value = (read_json(_paths(data, origin)[0]) or {}).get("rotated_at")
    return float(value) if isinstance(value, int | float) else None


def rotate_if_due(
    data: Path,
    origin: str,
    token: str,
    environment: Mapping[str, str],
    *,
    now: float,
    budget: float,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """The device token to send: ``token``, or its successor when a day has passed since the last rotation.

    ``budget`` bounds the rotation call. ``deadline``, a ``clock()`` time, bounds the whole rotation, the wait for
    another process's rotation included; without it the wait lasts up to :data:`WAIT_SECONDS`, as a command can wait.
    Any failure, and a deadline that passes, keeps ``token`` or the token another process stored, which stay valid;
    the next use tries again.
    """
    last = _last(data, origin)
    if last is None:
        record(data, origin, now=now)
        return token
    if now - last < ROTATE_AFTER_SECONDS:
        return token
    window = OutageWindow(data, origin)
    if window.state(now=now) != "online":
        return token
    _, lock = _paths(data, origin)
    try:
        with FileLock(lock, timeout=_remaining(WAIT_SECONDS, deadline, clock)):
            stored = read_secret(device_item(origin), environment) or token
            again = _last(data, origin)
            if again is not None and now - again < ROTATE_AFTER_SECONDS:
                return stored  # another process rotated while this one waited
            left = _remaining(budget, deadline, clock)
            if left <= 0 or window.state(now=now) != "online":
                return stored  # the wait used the time up, or the rotation it waited for found baton unreachable
            return _rotate(data, origin, stored, environment, now=now, budget=left, window=window)
    except TimeoutError:
        return read_secret(device_item(origin), environment) or token


def _remaining(limit: float, deadline: float | None, clock: Callable[[], float]) -> float:
    return limit if deadline is None else max(min(limit, deadline - clock()), 0.0)


def _rotate(
    data: Path,
    origin: str,
    token: str,
    environment: Mapping[str, str],
    *,
    now: float,
    budget: float,
    window: OutageWindow,
) -> str:
    key = "rotate-" + hashlib.sha256(token.encode()).hexdigest()[:32]
    try:
        answer = call(
            "POST",
            origin,
            "/v1/tokens/current:rotate",
            token=token,
            environment=environment,
            idempotency_key=key,
            budget=budget,
        )
    except Unreachable as error:
        debug(environment, f"the device token was not rotated: {error.reason}")
        if error.outage:
            window.failed(now=now)
        return token
    body = answer.json()
    successor = cast(dict[str, object], body).get("token") if answer.status == 200 and isinstance(body, dict) else None
    if not isinstance(successor, str) or not successor:
        debug(environment, f"the device token was not rotated: the server answered {answer.status}")
        return token
    from baton_cli.credentials import CredentialStore, CredentialStoreError

    try:
        CredentialStore(dict(environment)).set(device_item(origin), successor, expires_in=None)
    except CredentialStoreError as error:
        # The old token stops in 10 minutes; baton doctor then says to sign in again.
        debug(environment, f"the rotated device token could not be stored: {error}")
        return successor
    record(data, origin, now=now)
    return successor
