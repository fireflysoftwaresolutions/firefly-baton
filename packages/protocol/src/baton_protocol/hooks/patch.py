"""Paths named by the headers of a Codex ``apply_patch`` command (contracts/hooks.md, Codex host mapping).

A header is a whole line that starts with ``*** Add File:``, ``*** Update File:``, ``*** Delete File:`` or
``*** Move to:``. Content lines start with ``+``, ``-``, a space or ``@@``, so header text inside them never counts.
The paths come back as the host wrote them (absolute, or relative to the session's working directory); the parser
turns them into wire paths.
"""

from __future__ import annotations

from baton_protocol.hooks.event import PathOp

_HEADERS: tuple[tuple[str, PathOp], ...] = (
    ("*** Add File:", "create"),
    ("*** Update File:", "modify"),
    ("*** Delete File:", "delete"),
)
_MOVE = "*** Move to:"


def patch_paths(patch: str) -> list[tuple[str, PathOp]]:
    """Return ``(host path, op)`` for every header, in order; an update followed by a move gives both sides."""
    found: list[tuple[str, PathOp]] = []
    for line in patch.splitlines():
        if line.startswith(_MOVE):
            target = line[len(_MOVE) :].strip()
            if not target:
                continue
            if found and found[-1][1] == "modify":
                found[-1] = (found[-1][0], "move_from")
            found.append((target, "move_to"))
            continue
        for prefix, op in _HEADERS:
            if line.startswith(prefix):
                path = line[len(prefix) :].strip()
                if path:
                    found.append((path, op))
                break
    return found
