"""What people pass to commands besides names: texts from files, reasons, and durations."""

from __future__ import annotations

import sys
from pathlib import Path

from baton_cli.context import CommandError


def body_text(path: str) -> str:
    """The text of ``path``, or of standard input for ``-``; a Windows path works as it is."""
    if path == "-":
        return sys.stdin.read()
    try:
        return Path(path).expanduser().read_text(encoding="utf-8")
    except OSError as error:
        raise CommandError(f"cannot read {path}: {error.strerror or error}") from error


def need_reason(reason: str | None, what: str) -> str:
    """``reason`` when it says why in at least 10 characters (R23.3); otherwise the command stops and says so."""
    if not reason or len(reason.strip()) < 10:
        raise CommandError(f"{what} needs --reason of at least 10 characters, saying why")
    return reason
