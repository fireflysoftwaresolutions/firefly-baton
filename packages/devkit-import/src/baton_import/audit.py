"""devkit's hash-chained audit trail, verified with devkit's own algorithm before anything is imported (R32.6).

A v2 record's ``hash`` is the SHA-256 of its canonical JSON (every key but ``hash``, sorted, compact, UTF-8 with
lone surrogates kept as they are); its ``prev`` is the hash of the v2 record before it in the same month, with the
lines between them (v1 records, lines no reader can read) sealed in: ``sha256(last_hash + those bytes)``. One
machine's month is one chain across its files: ``audit/<user>@<machine>/YYYY-MM.jsonl`` (the one-file copy an
earlier devkit published), then ``YYYY-MM/YYYY-MM-DD.jsonl`` per day, where a day too large to publish is a
``YYYY-MM-DD.held.json`` naming the head the next day goes on from. Publishing cleaned some records (``cleaned``:
their hash covers the line their machine keeps): their hash cannot be checked here, and neither can the link of a
record whose sealed lines hold a stand-in, or of one that lines outside the chain separate from a held day. Such a
link travels as ``unchecked`` with the lines sealed into it, so the server sees the reason itself (D339).

Each record carries what the server needs to check it again (C-MG-01): the record itself, the hash it must link
to and the bytes sealed in between. Only the records before a unit's first break are imported; the break is
reported with its file and line.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

V2 = 2
MAX_DEPTH = 64
_MONTH = re.compile(r"\d{4}-\d{2}")
_DAY_PART = re.compile(r"(\d{4}-\d{2}-\d{2})(\.jsonl|\.held\.json)")


def canonical(record: dict[str, Any]) -> bytes:
    body = {key: value for key, value in record.items() if key != "hash"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "surrogatepass")


def digest(record: dict[str, Any]) -> str:
    return hashlib.sha256(canonical(record)).hexdigest()


def seal(last_hash: str, tail: bytes) -> str:
    return hashlib.sha256(last_hash.encode() + tail).hexdigest() if tail else last_hash


def _depth(value: Any) -> int:
    deepest, todo = 0, [(value, 1)]
    while todo:
        item, depth = todo.pop()
        children: list[Any] | None = (
            list(item.values()) if isinstance(item, dict) else item if isinstance(item, list) else None
        )
        if children is None:
            continue
        deepest = max(deepest, depth)
        if deepest > MAX_DEPTH:
            return deepest
        todo.extend((child, depth + 1) for child in children)
    return deepest


def parse_line(line: bytes) -> Any:
    """The value of a stored line, or None when devkit's reader would not read it (not JSON, nested too deep)."""
    try:
        value = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return None if _depth(value) > MAX_DEPTH else value


def _stand_in(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and value.get("v") == 1
        and value.get("cleaned") is True
        and str(value.get("id") or "").startswith("V1")
    )


@dataclass(frozen=True, slots=True)
class Link:
    """How the record's ``prev`` is checked: ``seal`` (``prev == seal(after, tail)``), ``held`` (``prev`` equals
    the link a held day's record names) or ``unchecked`` (devkit cannot check it either: the reason, and the lines
    sealed into it that show it, with ``after_held`` when they follow a held day)."""

    kind: str
    after: str = ""
    tail: bytes = b""
    held: str = ""
    note: str = ""
    after_held: bool = False  # ``after`` is the head a held day names, not a record this import sends

    def expected(self) -> str | None:
        if self.kind == "seal":
            return seal(self.after, self.tail)
        return self.held if self.kind == "held" else None

    def wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind}
        if self.kind == "seal":
            out["after"] = self.after
            if self.after_held:
                out["after_held"] = True
            if self.tail:
                out["tail_b64"] = base64.b64encode(self.tail).decode("ascii")
        elif self.kind == "held":
            out["held"] = self.held
        else:
            out["note"] = self.note
            out["tail_b64"] = base64.b64encode(self.tail).decode("ascii")
            if self.after_held:
                out["after_held"] = True
        return out


@dataclass(frozen=True, slots=True)
class ChainRecord:
    chain: str  # "<user>@<machine>/<YYYY-MM>"
    position: int  # 1-based among the chain's verified v2 records
    file: str  # repository-relative path
    line: int
    record: dict[str, Any]
    link: Link
    hash_checked: bool


@dataclass(frozen=True, slots=True)
class ChainBreak:
    file: str
    first_bad_line: int
    kind: str
    problem: str


@dataclass
class ChainState:
    last: str = ""
    tail: bytes = b""
    link: str | None = None
    carry: bytes = b""
    blind: bool = False
    more: bool = False
    resumed: bool = False


@dataclass
class Unit:
    """One machine's month: its verified records in chain order, and its first break, if any."""

    chain: str
    records: list[ChainRecord] = field(default_factory=list[ChainRecord])
    first_break: ChainBreak | None = None
    v1_lines: int = 0


def _verify_file(unit: Unit, path: Path, rel: str, state: ChainState) -> None:
    try:
        data = state.carry + path.read_bytes()
    except OSError as error:
        unit.first_break = unit.first_break or ChainBreak(rel, 0, "unreadable", str(error))
        return
    lines = data.splitlines(keepends=True)
    carry = b""
    if state.more and lines and not lines[-1].endswith((b"\n", b"\r")):
        carry = lines.pop()
    for number, raw in enumerate(lines, 1):
        body = raw.rstrip(b"\r\n")
        value = parse_line(body) if body.strip() else None
        if isinstance(value, dict) and value.get("v") == V2:
            record: dict[str, Any] = value
            if state.blind:
                link = Link(
                    "unchecked", tail=state.tail, note="a line sealed before it was cleaned before it was published"
                )
            elif state.link is None:
                link = Link("seal", after=state.last, tail=state.tail, after_held=state.resumed)
            elif state.tail:
                link = Link(
                    "unchecked", tail=state.tail, after_held=True, note="lines outside the chain follow a held day"
                )
            else:
                link = Link("held", held=state.link)
            want = link.expected()
            state.last, state.tail, state.link, state.blind = str(record.get("hash") or ""), b"", None, False
            state.resumed = False
            if unit.first_break is not None:
                continue
            cleaned = record.get("cleaned") is True and record.get("hash") != digest(record)
            if record.get("hash") != digest(record) and not cleaned:
                unit.first_break = ChainBreak(rel, number, "edited", "the record does not match its hash")
                continue
            if want is not None and record.get("prev") != want:
                unit.first_break = ChainBreak(rel, number, "unlinked", "the record does not link to the one before it")
                continue
            unit.records.append(ChainRecord(unit.chain, len(unit.records) + 1, rel, number, record, link, not cleaned))
            continue
        if isinstance(value, dict):
            unit.v1_lines += 1
        state.blind = state.blind or _stand_in(value)
        state.tail += raw
    state.carry = carry


def _parts(machine_dir: Path, month: str) -> list[tuple[str, Path]]:
    whole, folder = machine_dir / f"{month}.jsonl", machine_dir / month
    parts: list[tuple[str, Path]] = [("file", whole)] if whole.is_file() else []
    days: dict[str, tuple[str, Path]] = {}
    for path in folder.iterdir() if folder.is_dir() else ():
        match = _DAY_PART.fullmatch(path.name)
        if match and match.group(1).startswith(month + "-") and path.is_file():
            if match.group(2) == ".held.json":
                days[match.group(1)] = ("held", path)
            else:
                days.setdefault(match.group(1), ("file", path))
    return parts + [days[day] for day in sorted(days)]


def verify_machine_month(root: Path, machine_dir: Path, month: str) -> Unit:
    unit = Unit(f"{machine_dir.name}/{month}")
    state = ChainState()
    parts = _parts(machine_dir, month)
    for index, (kind, path) in enumerate(parts):
        rel = path.relative_to(root).as_posix()
        if kind == "file":
            state.more = index + 1 < len(parts) and parts[index + 1][0] == "file"
            _verify_file(unit, path, rel, state)
            continue
        info = _held(path)
        if info is None:
            unit.first_break = unit.first_break or ChainBreak(rel, 0, "unreadable", "a held day cannot be read")
            state = ChainState()
            continue
        ended = bool(info.get("tail_bytes"))
        state = ChainState(
            last=str(info.get("head") or ""), link=str(info.get("link") or "") if ended else None, resumed=True
        )
    return unit


def _held(path: Path) -> dict[str, Any] | None:
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(info, dict) and isinstance(info.get("bytes"), int) and isinstance(info.get("sha256"), str):
        return info
    return None


def units(root: Path) -> Iterator[Unit]:
    """Every machine's every month under ``audit/``, in path order."""
    audit = root / "audit"
    if not audit.is_dir():
        return
    for machine_dir in sorted(p for p in audit.iterdir() if p.is_dir()):
        months = {
            p.name[:7]
            for p in machine_dir.iterdir()
            if p.is_file() and _MONTH.fullmatch(p.name[:7]) and p.name.endswith(".jsonl")
        }
        months |= {p.name for p in machine_dir.iterdir() if p.is_dir() and _MONTH.fullmatch(p.name)}
        for month in sorted(months):
            yield verify_machine_month(root, machine_dir, month)


def identity_of(record: dict[str, Any]) -> str:
    actor = record.get("actor")
    if isinstance(actor, dict) and actor.get("user") and actor.get("host"):
        return f"{actor['user']}@{actor['host']}"
    return ""
