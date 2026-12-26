"""Person confirmations (D169, ADR 0047): a person-only write made with the device token waits for its person.

An agent with a shell can run the CLI with the device token, so baton answers such a write 403
``person-confirmation-required`` with a pending confirmation. The CLI prints the console page, opens it in the
browser on a terminal (``--no-browser`` only prints it), and reads the confirmation's state every
``poll_interval_seconds`` until it is no longer pending or it expires. On ``approved`` the transport sends the same
request again with ``X-Baton-Confirmation``; anything else changes nothing and exits 2, and Ctrl-C declines it and
exits 130.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import time
from collections.abc import Callable
from typing import Any

from baton_cli.context import INVALID, CommandError, Context
from baton_sdk.models import Problem
from baton_sdk.transport import BatonError, Transport, segment

DECLINED = "Declined in the console; nothing changed."
NOT_IN_TIME = "Not confirmed in time; nothing changed."
STOPPED = "Stopped: the confirmation is declined; nothing changed."
INTERRUPTED = 130


def _moment(text: str) -> dt.datetime:
    moment = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=dt.UTC)


def waiter(context: Context) -> Callable[[Transport, Problem], str]:
    """The ``confirm`` callable of the device token's client: the ``pcf_`` id once the person approves."""

    def wait(transport: Transport, problem: Problem) -> str:
        confirmation: dict[str, Any] = dict(problem.get("confirmation") or {})
        identifier = confirmation.get("id")
        if not isinstance(identifier, str):
            raise CommandError("baton asked for a person confirmation without naming one; nothing changed.")
        page = f"{transport.origin}{confirmation.get('console_path', '')}"
        deadline = _moment(str(confirmation.get("expires_at")))
        context.warn(f"Confirm in the console: {page} (expires {deadline.astimezone():%H:%M})")
        if not context.no_browser and context.err.isatty():
            _open(context, page)
        interval = float(confirmation.get("poll_interval_seconds") or 2)
        sleep = context.sleep or time.sleep
        state = "pending"
        try:
            while state == "pending" and dt.datetime.now(dt.UTC) < deadline:
                sleep(interval)
                view: dict[str, Any] = transport.request("GET", f"/v1/auth/confirmations/{segment(identifier)}").json()
                state = str(view.get("state"))
        except KeyboardInterrupt:
            with contextlib.suppress(BatonError):
                transport.request("POST", f"/v1/auth/confirmations/{segment(identifier)}:decline")
            raise CommandError(STOPPED, INTERRUPTED) from None
        if state == "approved":
            return identifier
        raise CommandError(DECLINED if state == "declined" else NOT_IN_TIME, INVALID)

    return wait


def _open(context: Context, page: str) -> None:
    if context.opener is not None:
        context.opener(page)
        return
    import webbrowser

    webbrowser.open(page)
