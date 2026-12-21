"""The canonical hook event, host detection, one parser and one renderer per agent host (contracts/hooks.md).

Standard library and ``baton_protocol`` only: the hook start path imports this package.
"""

from baton_protocol.hooks.event import (
    EVENT_NAMES,
    MAX_PATHS,
    Client,
    DetectedBy,
    Done,
    EventName,
    HeldToken,
    HookEvent,
    Host,
    HostKind,
    InvalidEventError,
    Move,
    Outcome,
    PathEntry,
    PathOp,
    Repo,
    Tool,
    ToolKind,
    Usage,
)

__all__ = [
    "EVENT_NAMES",
    "MAX_PATHS",
    "Client",
    "DetectedBy",
    "Done",
    "EventName",
    "HeldToken",
    "HookEvent",
    "Host",
    "HostKind",
    "InvalidEventError",
    "Move",
    "Outcome",
    "PathEntry",
    "PathOp",
    "Repo",
    "Tool",
    "ToolKind",
    "Usage",
]
