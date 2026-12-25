"""The canonical hook event every host parser produces (contracts/hooks.md, openapi.yaml ``HookEvent``).

The server accepts nothing host-specific: each parser turns a host payload into one :class:`HookEvent`, and
:meth:`HookEvent.to_json` gives its wire form. :meth:`HookEvent.from_json` reads a wire form back, for example a
line of the outage buffer, and refuses anything the contract does not allow.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, cast, get_args

EventName = Literal[
    "session.start",
    "turn.start",
    "turn.end",
    "edit.intent",
    "edit.done",
    "agent.start",
    "agent.stop",
    "session.end",
]
HostKind = Literal["claude-code", "codex", "unknown"]
DetectedBy = Literal["payload", "environment", "declared"]
ToolKind = Literal["modify", "create", "delete", "move", "notebook", "patch"]
PathOp = Literal["modify", "create", "delete", "move_from", "move_to"]
Outcome = Literal["ok", "error"]

EVENT_NAMES: frozenset[str] = frozenset(get_args(EventName))
HOST_KINDS: frozenset[str] = frozenset(get_args(HostKind))
TOOL_KINDS: frozenset[str] = frozenset(get_args(ToolKind))
PATH_OPS: frozenset[str] = frozenset(get_args(PathOp))

MAX_PATHS = 10_000
"""At most this many paths in one event (contracts/hooks.md, C-DX-08)."""
MAX_UNKNOWN_KEYS = 200
MAX_KEY_LENGTH = 100

JsonObject = dict[str, object]


class InvalidEventError(ValueError):
    """A wire form that the contract does not allow; the message names the field."""


@dataclass(frozen=True, slots=True)
class Host:
    """What the parser learned about the agent host; ids are the host's own."""

    kind: HostKind
    detected_by: DetectedBy
    event_name: str
    session_id: str
    version: str | None = None
    agent_id: str | None = None
    agent_type: str | None = None
    tool_use_id: str | None = None
    turn_id: str | None = None
    source: str | None = None
    permission_mode: str | None = None
    model: str | None = None
    cloud: bool = False
    """True in the vendor's cloud (``CLAUDE_CODE_REMOTE=true``): the session only advises (R38.8, D30)."""

    def to_json(self) -> JsonObject:
        wire: JsonObject = {
            "kind": self.kind,
            "version": self.version,
            "detected_by": self.detected_by,
            "event_name": self.event_name,
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "agent_type": self.agent_type,
            "tool_use_id": self.tool_use_id,
            "turn_id": self.turn_id,
            "source": self.source,
            "permission_mode": self.permission_mode,
            "model": self.model,
        }
        if self.cloud:
            wire["cloud"] = True
        return wire


@dataclass(frozen=True, slots=True)
class Repo:
    """The repository of the session, resolved by the CLI: normalized remote, branch and head commit; on a
    ``session.start``, the session's directory from the repository's root (``path``, a wire path, absent at the
    root), which picks the project among the source's path-prefix bindings."""

    remote: str | None
    branch: str | None
    head: str | None
    path: str | None = None

    def to_json(self) -> JsonObject:
        found: JsonObject = {"remote": self.remote, "branch": self.branch, "head": self.head}
        if self.path is not None:
            found["path"] = self.path
        return found


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    kind: ToolKind

    def to_json(self) -> JsonObject:
        return {"name": self.name, "kind": self.kind}


@dataclass(frozen=True, slots=True)
class PathEntry:
    """One wire path (repository-relative, ``/``, NFC) and what the tool does to it."""

    path: str
    op: PathOp
    is_dir: bool = False

    def to_json(self) -> JsonObject:
        return {"path": self.path, "op": self.op, "is_dir": self.is_dir}


@dataclass(frozen=True, slots=True)
class HeldToken:
    claim: str
    fencing_token: int

    def to_json(self) -> JsonObject:
        return {"claim": self.claim, "fencing_token": self.fencing_token}


@dataclass(frozen=True, slots=True)
class Move:
    """A move a tool made; ``from`` and ``to`` on the wire."""

    source: str
    target: str

    def to_json(self) -> JsonObject:
        return {"from": self.source, "to": self.target}


@dataclass(frozen=True, slots=True)
class Done:
    """What an ``edit.done`` reports: outcome, duration and git blob hashes; never tool input or output."""

    outcome: Outcome
    duration_ms: int | None = None
    content_hashes: Mapping[str, str] = field(default_factory=dict[str, str])
    moves: tuple[Move, ...] = ()

    def to_json(self) -> JsonObject:
        wire: JsonObject = {"outcome": self.outcome}
        if self.duration_ms is not None:
            wire["duration_ms"] = self.duration_ms
        wire["content_hashes"] = dict(self.content_hashes)
        wire["moves"] = [move.to_json() for move in self.moves]
        return wire


@dataclass(frozen=True, slots=True)
class Usage:
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None

    def to_json(self) -> JsonObject:
        return {"model": self.model, "input_tokens": self.input_tokens, "output_tokens": self.output_tokens}


@dataclass(frozen=True, slots=True)
class Client:
    """Assigned by the CLI before the network call; the outage buffer keeps it."""

    seq: int
    idempotency_key: str
    time: str | None = None
    outage: bool = False

    def to_json(self) -> JsonObject:
        wire: JsonObject = {"seq": self.seq}
        if self.time is not None:
            wire["time"] = self.time
        wire["idempotency_key"] = self.idempotency_key
        if self.outage:
            wire["outage"] = True
        return wire


@dataclass(frozen=True, slots=True)
class HookEvent:
    """One canonical hook event."""

    event: EventName
    host: Host
    client: Client
    repo: Repo | None = None
    tool: Tool | None = None
    paths: tuple[PathEntry, ...] = ()
    outside_count: int = 0
    held_tokens: tuple[HeldToken, ...] = ()
    done: Done | None = None
    usage: Usage | None = None
    unknown_keys: tuple[str, ...] = ()
    v: int = 1

    def to_json(self) -> JsonObject:
        wire: JsonObject = {
            "v": self.v,
            "event": self.event,
            "host": self.host.to_json(),
            "repo": None if self.repo is None else self.repo.to_json(),
            "tool": None if self.tool is None else self.tool.to_json(),
            "paths": [entry.to_json() for entry in self.paths],
        }
        if self.outside_count:
            wire["outside_count"] = self.outside_count
        wire["held_tokens"] = [token.to_json() for token in self.held_tokens]
        wire["done"] = None if self.done is None else self.done.to_json()
        wire["usage"] = None if self.usage is None else self.usage.to_json()
        if self.unknown_keys:
            wire["unknown_keys"] = list(self.unknown_keys)
        wire["client"] = self.client.to_json()
        return wire

    @classmethod
    def from_json(cls, data: object) -> HookEvent:
        """Read a wire form, refusing unknown fields, unknown enum values and wrong types."""
        wire = _object(data, "event")
        _only(wire, _EVENT_FIELDS, "")
        if wire.get("v") != 1:
            raise InvalidEventError("v: only version 1 is known")
        repo = wire.get("repo")
        tool = wire.get("tool")
        done = wire.get("done")
        usage = wire.get("usage")
        paths = _list(wire.get("paths", []), "paths", MAX_PATHS)
        held = _list(wire.get("held_tokens", []), "held_tokens", MAX_PATHS)
        unknown = _list(wire.get("unknown_keys", []), "unknown_keys", MAX_UNKNOWN_KEYS)
        return cls(
            event=cast(EventName, _choice(wire.get("event"), EVENT_NAMES, "event")),
            host=_host(wire.get("host")),
            client=_client(wire.get("client")),
            repo=None if repo is None else _repo(repo),
            tool=None if tool is None else _tool(tool),
            paths=tuple(_path_entry(item, f"paths[{index}]") for index, item in enumerate(paths)),
            outside_count=_integer(wire.get("outside_count", 0), "outside_count", minimum=0),
            held_tokens=tuple(_held(item, f"held_tokens[{index}]") for index, item in enumerate(held)),
            done=None if done is None else _done(done),
            usage=None if usage is None else _usage(usage),
            unknown_keys=tuple(
                _string(item, f"unknown_keys[{index}]", maximum=MAX_KEY_LENGTH) for index, item in enumerate(unknown)
            ),
        )


_EVENT_FIELDS = frozenset(
    {"v", "event", "host", "repo", "tool", "paths", "outside_count", "held_tokens", "done", "usage", "unknown_keys"}
    | {"client"}
)
_HOST_FIELDS = frozenset(
    {"kind", "version", "detected_by", "event_name", "session_id", "agent_id", "agent_type", "tool_use_id"}
    | {"turn_id", "source", "permission_mode", "model", "cloud"}
)
_DETECTED_BY = frozenset(get_args(DetectedBy))
_OUTCOMES = frozenset(get_args(Outcome))


def _object(value: object, where: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise InvalidEventError(f"{where}: expected an object")
    return cast(Mapping[str, object], value)


def _only(wire: Mapping[str, object], allowed: frozenset[str], prefix: str) -> None:
    for key in wire:
        if key not in allowed:
            raise InvalidEventError(f"{prefix}{key}: not a field of the contract")


def _list(value: object, where: str, maximum: int) -> Sequence[object]:
    if not isinstance(value, list):
        raise InvalidEventError(f"{where}: expected a list")
    items = cast(list[object], value)
    if len(items) > maximum:
        raise InvalidEventError(f"{where}: at most {maximum} entries")
    return items


def _string(value: object, where: str, *, minimum: int = 0, maximum: int | None = None) -> str:
    if not isinstance(value, str):
        raise InvalidEventError(f"{where}: expected a string")
    if len(value) < minimum or (maximum is not None and len(value) > maximum):
        raise InvalidEventError(f"{where}: length out of range")
    return value


def _optional_string(value: object, where: str) -> str | None:
    return None if value is None else _string(value, where)


def _integer(value: object, where: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidEventError(f"{where}: expected an integer")
    if minimum is not None and value < minimum:
        raise InvalidEventError(f"{where}: at least {minimum}")
    return value


def _optional_integer(value: object, where: str) -> int | None:
    return None if value is None else _integer(value, where, minimum=0)


def _choice(value: object, allowed: frozenset[str], where: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise InvalidEventError(f"{where}: one of {', '.join(sorted(allowed))}")
    return value


def _host(value: object) -> Host:
    wire = _object(value, "host")
    _only(wire, _HOST_FIELDS, "host.")
    return Host(
        kind=cast(HostKind, _choice(wire.get("kind"), HOST_KINDS, "host.kind")),
        detected_by=cast(DetectedBy, _choice(wire.get("detected_by"), _DETECTED_BY, "host.detected_by")),
        event_name=_string(wire.get("event_name"), "host.event_name"),
        session_id=_string(wire.get("session_id"), "host.session_id", minimum=1, maximum=200),
        version=_optional_string(wire.get("version"), "host.version"),
        agent_id=_optional_string(wire.get("agent_id"), "host.agent_id"),
        agent_type=_optional_string(wire.get("agent_type"), "host.agent_type"),
        tool_use_id=_optional_string(wire.get("tool_use_id"), "host.tool_use_id"),
        turn_id=_optional_string(wire.get("turn_id"), "host.turn_id"),
        source=_optional_string(wire.get("source"), "host.source"),
        permission_mode=_optional_string(wire.get("permission_mode"), "host.permission_mode"),
        model=_optional_string(wire.get("model"), "host.model"),
        cloud=_cloud(wire.get("cloud", False)),
    )


def _cloud(value: object) -> bool:
    if not isinstance(value, bool):
        raise InvalidEventError("host.cloud must be a boolean")
    return value


def _repo(value: object) -> Repo:
    wire = _object(value, "repo")
    _only(wire, frozenset({"remote", "branch", "head", "path"}), "repo.")
    return Repo(
        remote=_optional_string(wire.get("remote"), "repo.remote"),
        branch=_optional_string(wire.get("branch"), "repo.branch"),
        head=_optional_string(wire.get("head"), "repo.head"),
        path=_optional_string(wire.get("path"), "repo.path"),
    )


def _tool(value: object) -> Tool:
    wire = _object(value, "tool")
    _only(wire, frozenset({"name", "kind"}), "tool.")
    return Tool(
        name=_string(wire.get("name"), "tool.name"),
        kind=cast(ToolKind, _choice(wire.get("kind"), TOOL_KINDS, "tool.kind")),
    )


def _path_entry(value: object, where: str) -> PathEntry:
    wire = _object(value, where)
    _only(wire, frozenset({"path", "op", "is_dir"}), f"{where}.")
    is_dir = wire.get("is_dir", False)
    if not isinstance(is_dir, bool):
        raise InvalidEventError(f"{where}.is_dir: expected a boolean")
    return PathEntry(
        path=_string(wire.get("path"), f"{where}.path", minimum=1, maximum=4096),
        op=cast(PathOp, _choice(wire.get("op"), PATH_OPS, f"{where}.op")),
        is_dir=is_dir,
    )


def _held(value: object, where: str) -> HeldToken:
    wire = _object(value, where)
    _only(wire, frozenset({"claim", "fencing_token"}), f"{where}.")
    return HeldToken(
        claim=_string(wire.get("claim"), f"{where}.claim", minimum=1),
        fencing_token=_integer(wire.get("fencing_token"), f"{where}.fencing_token", minimum=1),
    )


def _done(value: object) -> Done:
    wire = _object(value, "done")
    _only(wire, frozenset({"outcome", "duration_ms", "content_hashes", "moves"}), "done.")
    hashes = _object(wire.get("content_hashes", {}), "done.content_hashes")
    moves = _list(wire.get("moves", []), "done.moves", MAX_PATHS)
    return Done(
        outcome=cast(Outcome, _choice(wire.get("outcome"), _OUTCOMES, "done.outcome")),
        duration_ms=_optional_integer(wire.get("duration_ms"), "done.duration_ms"),
        content_hashes={key: _string(item, f"done.content_hashes.{key}") for key, item in hashes.items()},
        moves=tuple(_move(item, f"done.moves[{index}]") for index, item in enumerate(moves)),
    )


def _move(value: object, where: str) -> Move:
    wire = _object(value, where)
    _only(wire, frozenset({"from", "to"}), f"{where}.")
    return Move(
        source=_string(wire.get("from"), f"{where}.from", minimum=1),
        target=_string(wire.get("to"), f"{where}.to", minimum=1),
    )


def _usage(value: object) -> Usage:
    wire = _object(value, "usage")
    _only(wire, frozenset({"model", "input_tokens", "output_tokens"}), "usage.")
    return Usage(
        model=_optional_string(wire.get("model"), "usage.model"),
        input_tokens=_optional_integer(wire.get("input_tokens"), "usage.input_tokens"),
        output_tokens=_optional_integer(wire.get("output_tokens"), "usage.output_tokens"),
    )


def _client(value: object) -> Client:
    wire = _object(value, "client")
    _only(wire, frozenset({"seq", "time", "idempotency_key", "outage"}), "client.")
    outage = wire.get("outage", False)
    if not isinstance(outage, bool):
        raise InvalidEventError("client.outage: expected a boolean")
    return Client(
        seq=_integer(wire.get("seq"), "client.seq", minimum=1),
        idempotency_key=_string(wire.get("idempotency_key"), "client.idempotency_key", minimum=1, maximum=200),
        time=_optional_string(wire.get("time"), "client.time"),
        outage=outage,
    )
