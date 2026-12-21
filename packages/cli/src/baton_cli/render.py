"""Text for people: aligned tables and short lines. ``--json`` prints the API's fields instead (R14.2).

Names and titles come from the server, which already passed them through ``sanitize_inline()``; the CLI adds only
its own fixed words. Times are printed as the server sends them, cut to the minute, so the output is the same on
every machine whatever its time zone.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, cast


def table(rows: Iterable[Sequence[object]]) -> str:
    """Rows as columns separated by two spaces, each padded to its widest cell except the last."""
    cells = [[_cell(value) for value in row] for row in rows]
    if not cells:
        return ""
    widths = [max(len(row[index]) for row in cells if index < len(row)) for index in range(max(map(len, cells)))]
    lines: list[str] = []
    for row in cells:
        padded = [value.ljust(widths[index]) for index, value in enumerate(row[:-1])] + row[-1:]
        lines.append("  ".join(padded).rstrip())
    return "\n".join(lines)


def _cell(value: object) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def moment(text: object) -> str:
    """``2026-12-21T10:02:03.120Z`` -> ``2026-12-21 10:02``; a date stays a date."""
    if not isinstance(text, str) or not text:
        return "-"
    return text[:16].replace("T", " ")


def name(ref: object) -> str:
    """The display name of a MemberRef, TeamRef, AgentRef or AssigneeRef (its person first, then the agent)."""
    if not isinstance(ref, Mapping):
        return "-"
    fields = cast(Mapping[str, Any], ref)
    kind = fields.get("kind")
    if kind in ("person", "team", "agent", "lane"):
        member, team, agent = fields.get("member"), fields.get("team"), fields.get("agent")
        if kind == "team" and team:
            return f"team {name(team)}"
        if kind == "agent" and agent:
            return f"{name(member)}'s agent {dig(agent, 'label') or dig(agent, 'host_kind') or ''}".rstrip()
        if kind == "lane":
            return f"lane {dig(fields, 'lane', 'label') or dig(fields, 'lane', 'id') or ''}".rstrip()
        return name(member)
    for key in ("display_name", "name", "label", "slug", "id"):
        value = fields.get(key)
        if isinstance(value, str) and value:
            return value
    return "-"


def counts(values: Mapping[str, object]) -> str:
    """``{"ready": 3, "done": 1}`` -> ``ready 3 · done 1`` (zeros left out)."""
    parts = [f"{key.replace('_', ' ')} {value}" for key, value in values.items() if value]
    return " · ".join(parts) or "none"


def dig(value: object, *keys: str) -> Any:
    """``value[k1][k2]…``, or ``None`` as soon as a level is missing or not an object."""
    current: Any = value
    for key in keys:
        if not isinstance(current, Mapping):
            return None
        current = cast(Mapping[str, Any], current).get(key)
    return current


def items(value: object, *keys: str) -> list[Any]:
    """The list at ``value[k1][k2]…``, or an empty list."""
    found = dig(value, *keys)
    return list(cast(list[Any], found)) if isinstance(found, list) else []


def fields(value: object, *keys: str) -> dict[str, Any]:
    """The object at ``value[k1][k2]…``, or an empty one."""
    found = dig(value, *keys)
    return dict(cast(dict[str, Any], found)) if isinstance(found, dict) else {}


def lines(*parts: str) -> str:
    return "\n".join(part for part in parts if part)
