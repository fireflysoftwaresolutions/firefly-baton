"""Text for people: aligned tables and short lines. ``--json`` prints the API's fields instead (R14.2).

Names and titles come from the server, which already passed them through ``sanitize_inline()``; the CLI adds only
its own fixed words. Times are printed as the server sends them, cut to the minute, so the output is the same on
every machine whatever its time zone.
"""

from __future__ import annotations

import datetime as dt
import re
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


NOBODY = "Nobody yet"
"""Who holds work nobody holds, as the console's board names its lane and a card's footer."""

_ENDS_IN_TEAM = re.compile(r"\bteam$", re.IGNORECASE)


def name(ref: object) -> str:
    """The display name of a MemberRef, ProjectRef or service account. Who holds or did work (an AssigneeRef, an
    assignee, an Attribution) reads through :func:`holder`, and a team through :func:`team`."""
    if not isinstance(ref, Mapping):
        return "-"
    fields = cast(Mapping[str, Any], ref)
    for key in ("display_name", "name", "label", "slug", "id"):
        value = fields.get(key)
        if isinstance(value, str) and value:
            return value
    return "-"


def team(ref: object, *, in_text: bool = False) -> str:
    """A team as the console names it: "Payments team", never "Platform team team"; in a sentence (``in_text``) "the
    Payments team"."""
    words = name(ref)
    words = words if _ENDS_IN_TEAM.search(words) else f"{words} team"
    return f"the {words}" if in_text else words


def _pseudonym(stored: str) -> str:
    """An erased member as the console names one: the stored "former member 7" reads "Former member 7"."""
    return stored[:1].upper() + stored[1:]


def holder(ref: object, *, in_text: bool = False) -> str:
    """Who holds or did the work, in the console's words (DESIGN.md, People, agents and teams; R46.5, R46.6): "Ben
    Okafor"; the person first for an agent, by its label or else its product, "Ben Okafor · Claude Code", and where it
    ran when the record says, "Ben Okafor · Claude Code on ben-xps"; a lane after that line, "Ben Okafor · Claude Code
    on ben-xps (lane review)"; "Payments team"; "Nobody yet". The person herself, with no agent, reads as her name
    alone (D943). In a sentence (``in_text``) a team reads "the Payments team" and nobody "nobody yet".

    It reads every shape that names one: an AssigneeRef, an item's or a step's assignee, a handoff's receiver, and an
    Attribution (who did something, with its device and lane), which can name a service account instead of a person.
    A handoff to an agent names the person only inside the agent. A step names its lane by id only, so its line names
    the person and the agent alone. On a Windows code page without "·" the CLI's output stream writes "?" in its
    place (``baton_cli.main``)."""
    who: Mapping[str, Any] = cast(Mapping[str, Any], ref) if isinstance(ref, Mapping) else {}
    if who.get("kind") == "team":
        return team(who.get("team"), in_text=in_text)
    if isinstance(who.get("service_account"), Mapping):  # an Attribution by an integrating system, as the console
        account, acting_for = name(who["service_account"]), who.get("on_behalf_of") or who.get("member")
        return f"{account}, for {name(acting_for)}" if acting_for else account  # "Fees, for Ben Ortiz"
    member, agent = who.get("member"), who.get("agent")
    member = member or dig(agent, "member")
    words = [_pseudonym(name(member)) if dig(member, "former") else name(member)] if member else []
    if agent and dig(agent, "host_kind") != DIRECT:
        words.append(agent_where(agent, who.get("device") or dig(agent, "device")))
    if not words:
        return NOBODY.lower() if in_text else NOBODY
    lane = dig(who, "lane", "label")
    return " · ".join(words) + (f" (lane {lane})" if lane else "")


DIRECT = "direct"
"""The host kind of the person herself, in the console or a terminal: never named as an agent (D726)."""
PRODUCTS = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "claude-agent-sdk": "Claude Agent SDK",
    "openai-agents-sdk": "OpenAI Agents SDK",
    "mcp:claude-ai": "Claude",
    "mcp:claude-desktop": "Claude Desktop",
    "mcp:chatgpt": "ChatGPT",
    "mcp:claude-code": "Claude Code",
    "mcp:codex": "Codex",
    "mcp:vscode": "VS Code",
}
"""The product an agent runs in, by its host kind, as the console names it (D963)."""
CHAT_APPS = {"mcp:claude-ai": "Claude in claude.ai", "mcp:claude-desktop": "Claude Desktop", "mcp:chatgpt": "ChatGPT"}
"""A chat agent's app, where it runs for its person (D284)."""


def agent_where(agent: object, device: object) -> str:
    """An agent as the console's attribution line names it: by its label, else its product; with where it ran, "Claude
    Code on ben-xps" on a device, "… on the web" in the cloud; a chat agent by its label when that says more than its
    product, else by its app, "Claude Cowork", "Claude in claude.ai"."""
    host = str(dig(agent, "host_kind") or "")
    product = PRODUCTS.get(host, host or "an agent")
    label = dig(agent, "label")
    named = str(label) if label else product
    kind, where = dig(device, "kind"), dig(device, "name")
    if kind == "connector":
        return str(label) if label and label != product else CHAT_APPS.get(host, named)
    if kind == "cloud":
        return f"{named} on the web"
    if kind == "local" and where:
        return f"{named} on {where}"
    return named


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


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
"""The months as a sentence names them, whatever the computer's locale."""


def day(value: object) -> str:
    """A date as people read it in a sentence: ``2027-01-05`` is "Jan 5". A value that is no date stays as it is."""
    try:
        found = dt.date.fromisoformat(str(value))
    except ValueError:
        return str(value)
    return f"{MONTHS[found.month - 1]} {found.day}"
