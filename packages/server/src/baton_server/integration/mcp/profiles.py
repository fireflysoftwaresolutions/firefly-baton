"""Which tools ``tools/list`` gives a host (D173): a core set on chat hosts, every tool on agent hosts.

A chat host (claude.ai and Claude Desktop through the Claude connector, ChatGPT through its app) puts every listed
tool's name, description and input schema in front of the model on every turn, where a person asks about the work:
what needs them, who works on what, the boards, their inbox, a handoff, a claim, taking work or answering a take
request, a step's approval, a new plan, findings and their citations, and search. The core set is the tools of those
jobs; the rest (sessions' activities, results and their checks, runs and playbooks, the registry, lessons, reading
and revising plans, and who does what across a plan) is work an agent does in a coding or agent host, which gets
every tool.

- **Chat host:** the client calls itself claude.ai, Claude Desktop or ChatGPT (``clientInfo.name``, as
  ``baton_session`` reads it), or the credential is an OAuth grant to a chat connector, whatever the client says.
- **Every tool:** any other client, and a chat host connected to the full tool set's resource, ``/mcp/all`` (D209):
  a path with its own protected resource metadata, since a resource should not carry a query (RFC 8707).
- **Reachable:** a profile only shortens the list. ``tools/call`` runs every served tool for any host, with the same
  scopes and checks, so a host that calls a tool by name, and every agent host, reaches all of them.

The profile is chosen per request from what the request carries; nothing is stored.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum

from baton_server.integration.mcp.catalog import ToolSpec
from baton_server.integration.mcp.tools.sessions import host_of
from baton_server.shared.kernel.principal import Principal, Surface

CHAT_HOSTS = frozenset({"claude-ai", "chatgpt"})
CHAT_SURFACES = frozenset({Surface.CLAUDE_CONNECTORS, Surface.CHATGPT_APP})

CHAT_CORE: tuple[str, ...] = (
    # status and who
    "baton_session",
    "baton_status",
    "baton_who",
    # what happened since a time: the standup a person reads before talking to their team
    "baton_standup",
    # the boards: the live board of sessions (the MCP App) and the work board
    "baton_board",
    "baton_work_board",
    # the inbox, its answers and a step's approval
    "baton_inbox",
    "baton_answer",
    "baton_step_approve",
    # handoffs
    "baton_handoff",
    "baton_handoff_respond",
    "baton_request_handoff",
    # claim and release
    "baton_claim",
    "baton_release",
    # take and answer a take request
    "baton_take",
    "baton_take_answer",
    # a new plan, so a person who works only in chat saves the plan an empty Plans page asks for (D241)
    "baton_plan_new",
    # findings and citations
    "baton_finding_record",
    "baton_citation_check",
    # search, and OpenAI's shapes for ChatGPT deep research and Claude Research
    "baton_search",
    "search",
    "fetch",
)


class ToolProfile(StrEnum):
    CHAT = "chat"
    ALL = "all"


def profile_of(client: str | None, principal: Principal | None, *, full: bool) -> ToolProfile:
    """The profile of one request: every tool on the full tool set's resource (``full``), else chat for a chat
    host's client or a chat connector's credential, else every tool."""
    if full:
        return ToolProfile.ALL
    if principal is not None and principal.surface in CHAT_SURFACES:
        return ToolProfile.CHAT
    return ToolProfile.CHAT if client and host_of(client) in CHAT_HOSTS else ToolProfile.ALL


def profiled(tools: Sequence[ToolSpec], profile: ToolProfile) -> list[ToolSpec]:
    """The tools ``tools/list`` gives for ``profile``, in the contract's order."""
    if profile is ToolProfile.ALL:
        return list(tools)
    core = frozenset(CHAT_CORE)
    return [tool for tool in tools if tool.name in core]
