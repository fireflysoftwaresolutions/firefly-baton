"""What an export says about the processing (GDPR article 15(1) and (2), G-6): the ``processing`` section of the
contract's ``MemberDataExport``, built from docs/compliance/processing-notice.md, the organization's published
notice fields and its retention in force when the export is generated, and the agent surfaces the member used.

The categories are the notice's "What baton records" table, in its order: first the keys of the export's ``data``,
then the categories baton records that the copy does not hold (``OUTSIDE_THE_COPY``), listed so the member knows they
exist.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any, Final

from pyfly.domain import ValueObject

CATEGORIES: Final = (
    "identity",
    "devices",
    "device_requests",
    "person_confirmations",
    "agents",
    "tokens",
    "sessions",
    "coordination",
    "accounting",
    "texts",
    "inbox",
    "imported",
    "sign_in_records",
    "data_requests",
    "named_in_work",
)
"""The keys of the export's ``data``, in this order."""

OUTSIDE_THE_COPY: Final = ("technical_logs", "on_your_device")
"""Categories baton records that the copy does not hold: the logs of the server and its proxy, and what the CLI keeps
on the member's own device."""

AS_A_MEMBER: Final = "While you are a member; after you leave, until erasure replaces them with a pseudonym"
LEGAL_HOLD: Final = "a legal hold stops removal"

_NAMES: Final[Mapping[str, str]] = {
    "identity": "Identity",
    "devices": "Devices",
    "device_requests": "Device sign-in requests",
    "person_confirmations": "Person confirmations",
    "agents": "Agents",
    "tokens": "Tokens and console sessions",
    "sessions": "Sessions and presence",
    "coordination": "Coordination and the journal",
    "accounting": "Accounting",
    "texts": "Text you write",
    "inbox": "Inbox",
    "imported": "Imported history",
    "sign_in_records": "Sign-in records",
    "data_requests": "Data protection requests",
    "named_in_work": "Work that names you",
    "technical_logs": "Technical logs",
    "on_your_device": "On your own device",
}

_SOURCES: Final[Mapping[str, str]] = {
    "identity": "The identity provider at sign-in; the admin who invites you; you (name and time zone)",
    "devices": "baton login and the device approval page; the connector sign-in",
    "device_requests": "The device login flow",
    "person_confirmations": "A write from the baton CLI that needs you; your answer in the console",
    "agents": "Created on your first session with that host",
    "tokens": "Issued by baton",
    "sessions": "Your agent hosts' hooks, the CLI, the console, the connectors",
    "coordination": "Hooks, git hooks, the CLI, MCP tools, the API",
    "accounting": "Computed from your sessions' events",
    "texts": "You and your agents; your agents' text counts as yours",
    "inbox": "baton; for a reason, the person who gave it",
    "imported": "The import of a devkit handoff repository, which an admin approves",
    "sign_in_records": "The console's sign-in, your organization's provider, its admins",
    "data_requests": "You, or an admin who asks for you; the admin who approves or refuses an erasure",
    "named_in_work": "Whoever names you on the work: people, their agents, and plan settings",
    "technical_logs": "The server and its proxy",
    "on_your_device": "The baton CLI",
}

_SECURITY: Final = "Legitimate interest in security (article 6(1)(f)); GDPR article 32 requires it"
PURPOSES: Final = (
    (
        "Coordinate work so people and agents do not collide: claims, presence, conflicts, queues, handoffs",
        "Legitimate interest in safe collaboration (GDPR article 6(1)(f))",
    ),
    (
        "Keep a tamper-evident record of who changed what, with which agent, and what it produced",
        "Legitimate interest in accountability and the integrity of work records (article 6(1)(f))",
    ),
    ("Secure the service: sign-in, tokens, revocation, abuse detection", _SECURITY),
    (
        "Sign in through the organization's own provider, keep teams in step with its groups, and stop access for "
        "people who left",
        _SECURITY,
    ),
    (
        "Manage work: items, plans, notes, lessons, the inbox, the briefing your agents receive",
        "Legitimate interest in organizing the work (article 6(1)(f))",
    ),
    (
        "Show you your own time and estimates, and show teams totals over at least 3 people for planning",
        "Legitimate interest in planning the work (article 6(1)(f)); per-person figures are shown only to you",
    ),
    (
        "Move the existing devkit history onto baton",
        "Legitimate interest in keeping the records complete (article 6(1)(f))",
    ),
    ("Answer your data protection requests", "Legal obligation (article 6(1)(c))"),
)
"""The notice's "Why baton records it" table, purpose and basis, in its words; its notes for counsel stay there."""

_OWN_AGENTS: Final = "Your own AI agents and their vendors"
_RECIPIENTS: Final = (
    (
        "Members of your organization",
        "Your name, presence, sessions, claims, handoffs, journal entries and text in the projects they can see; "
        "never your per-person time",
        "Coordination",
    ),
    (
        "Admins and auditors of your organization",
        "The above for every project, plus devices, tokens, data requests and the journal export",
        "Administration, audit, security",
    ),
    (_OWN_AGENTS, "See What reaches Anthropic and OpenAI", "You chose to use the agent"),
    (
        "Other members' AI agents and their vendors",
        "Your display name, your device name, paths you claimed, and your framed text in their briefing and "
        "conflict answers",
        "Their agents coordinate with you",
    ),
    (
        "A colleague's AI agent and its vendor, when that agent calls a surface your organization switched off "
        "(admins only)",
        "The organization's name and, if your organization names admins and you are one of the first 3 active "
        "admins by display name, your display name",
        "Your colleague learns whom to ask to switch the surface on",
    ),
    (
        "The organization's service providers (hosting, backup storage, identity provider host)",
        "Everything stored, as processors under a data processing agreement",
        "Running the service",
    ),
    (
        "The organization's identity provider, as its processor",
        "The sign-in request and the email you typed as a hint",
        "Signing you in",
    ),
    (
        "Keycloak, only where chat connectors are on",
        "Your member id, never your email or name",
        "Signing your chat connectors in",
    ),
    ("No one else", "baton sends no data to Firefly Software Solutions and has no analytics or advertising", "\u2014"),
)
"""The notice's "Who receives it" table, row by row in its words; a link reads as its words."""

RIGHTS: Final = (
    "Access and a copy (article 15)",
    "Rectification (article 16)",
    "Erasure (article 17)",
    "Restriction (article 18), by request to the privacy contact",
    "Portability (article 20)",
    "Objection (article 21), by request to the privacy contact",
    "Complaint to a supervisory authority",
)

AUTOMATED_DECISIONS: Final = (
    "baton makes no decision with legal or similarly significant effect about people: claims are granted and "
    "expire by fixed rules that a person can override."
)

_VENDORS: Final = (("anthropic", "Anthropic (Claude)"), ("openai", "OpenAI (ChatGPT, Codex)"))
_VENDOR_OF_HOST: Final[Mapping[str, str]] = {
    "claude-code": "anthropic",
    "claude-agent-sdk": "anthropic",
    "mcp:claude-ai": "anthropic",
    "mcp:claude-desktop": "anthropic",
    "codex": "openai",
    "openai-agents-sdk": "openai",
    "mcp:chatgpt": "openai",
}


@dataclass(frozen=True, slots=True)
class ProcessingFacts(ValueObject):
    """The organization's settings in force when the export is generated, and the agent host kinds the member used
    (``agents.host_kind``)."""

    notice: Mapping[str, str] | None
    retention_months: int
    host_kinds: frozenset[str]


def retention_words(months: int) -> str:
    """The journal's retention as the export states it: ``13 months``, ``10 years``."""
    if months % 12 == 0:
        years = months // 12
        return f"{years} year" if years == 1 else f"{years} years"
    return f"{months} month" if months == 1 else f"{months} months"


def _retention(category: str, months: int) -> str:
    """How long baton keeps the category's records, as the notice's "How long baton keeps it" table says, with the
    journal's period in force where the table says "same as the journal"."""
    journal = retention_words(months)
    return {
        "identity": AS_A_MEMBER,
        "devices": AS_A_MEMBER,
        "agents": AS_A_MEMBER,
        "tokens": "Tokens: while you are a member; after you leave, until erasure replaces them with a pseudonym. "
        "Console sessions: 30 days after they expire",
        "device_requests": "1 day after the request expires",
        "person_confirmations": "1 day after the confirmation expires (it expires 5 minutes after it was asked), with "
        "its summary; the journal's record that it was asked, approved, declined or used follows the journal "
        f"({journal})",
        "sessions": f"{journal}; {LEGAL_HOLD}",
        "coordination": f"Journal entries: {journal}; {LEGAL_HOLD}. Ended claims: 30 days (their history stays in the "
        "journal)",
        "accounting": f"{journal}; {LEGAL_HOLD}",
        "inbox": f"{journal}, counted from when the item was created, open or done; {LEGAL_HOLD}. A notice that still "
        "waits for someone (lessons to confirm, a placeholder to merge) stays until it closes",
        "texts": "As long as the record it belongs to; deleted on erasure (its hash stays)",
        "imported": f"{journal}, counted from the import date; {LEGAL_HOLD}",
        "sign_in_records": f"Login attempts: 10 minutes. Links that move your sign-in: usable for 7 days, then kept as "
        f"the journal ({journal}); {LEGAL_HOLD}. Provider tests: 24 hours. Refused and break-glass sign-ins: as the "
        f"journal ({journal})",
        "data_requests": f"Finished requests: {journal}, counted from when they ended (a refused or failed one from "
        f"when it was asked for); {LEGAL_HOLD}. Your copy: until you download it, at most 24 hours after it is ready",
        "named_in_work": "As long as the record that names you",
        "technical_logs": "Reverse proxy access logs with IP addresses: 14 days. Service logs and traces (member ids "
        "only): as the organization's published notice says",
        "on_your_device": "Installation id and tokens: until you log out. Session cache: until a day after each "
        "session ends. Outage buffer: 7 days, 10,000 events or 20 MB, whichever comes first",
    }[category]


def vendor_surfaces(host_kinds: Collection[str]) -> dict[str, list[str]]:
    """Each model vendor a surface the member used reaches, with those surfaces' host kinds, sorted."""
    reached: dict[str, list[str]] = {}
    for host in sorted(set(host_kinds)):
        vendor = _VENDOR_OF_HOST.get(host)
        if vendor is not None:
            reached.setdefault(vendor, []).append(host)
    return reached


def processing_section(facts: ProcessingFacts) -> dict[str, Any]:
    """The ``processing`` object of ``MemberDataExport``: the recipients are the notice's table, with each vendor the
    member's surfaces reached right after the row of the member's own agents."""
    reached = vendor_surfaces(facts.host_kinds)
    recipients: list[dict[str, str]] = []
    for who, what, why in _RECIPIENTS:
        recipients.append({"recipient": who, "data": what, "why": why})
        if who == _OWN_AGENTS:
            recipients.extend(
                {
                    "recipient": name,
                    "data": "What baton tells your agents, through " + ", ".join(reached[vendor]),
                    "why": "You chose to use the agent; the vendor's terms for your own account apply",
                }
                for vendor, name in _VENDORS
                if vendor in reached
            )
    return {
        "notice": dict(facts.notice) if facts.notice else None,
        "purposes": [{"purpose": purpose, "legal_basis": basis} for purpose, basis in PURPOSES],
        "categories": [
            {
                "category": category,
                "name": _NAMES[category],
                "source": _SOURCES[category],
                "retention": _retention(category, facts.retention_months),
            }
            for category in (*CATEGORIES, *OUTSIDE_THE_COPY)
        ],
        "recipients": recipients,
        "rights": list(RIGHTS),
        "automated_decisions": AUTOMATED_DECISIONS,
    }
