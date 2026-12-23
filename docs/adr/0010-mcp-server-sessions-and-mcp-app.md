# ADR 0010: MCP server on both protocol versions, session handles as arguments, briefing tool and resource, MCP App board

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus); AI engineer (Rama-Kandra) consulted

## Context

MCP 2026-07-28 removes `initialize`, protocol sessions and `Mcp-Session-Id`; servers that need state use explicit
handles passed as tool arguments. Installed Codex 0.177.4 still speaks 2025-11-25; ChatGPT accepts either. pyfly's
portable transport serves both (2025 handshake clients through a shared SQL session store, 2026 clients per request),
JSON only, with no subscriptions or push. Not every host reads resources (Zed, ChatGPT plugins center on tools).
D25 puts the MCP App live board (`io.modelcontextprotocol/ui`) in v1 for Claude and ChatGPT.

## Decision

1. **Transport.** `McpTransport.from_server` over a `pyfly.mcp.McpServer` registry at `/mcp`, SQL session store
   (`pyfly.mcp.sessions.store: sql`), explicit allowed hosts and origins, 64 KiB request bodies. Both 2025-11-25 and
   2026-07-28 clients are served; conformance tests run for both.
2. **baton session handle as an argument (R11.7, R38.5).** Every tool that acts in a session takes `session` (a
   `ses_…` id). It is returned by `baton_session` (R38.5's `session` tool) and by the session-start hook's briefing
   ("baton session: ses_…"). When it is omitted, the server resolves it: the token's own session for a session token;
   else the only live session of the device in the given project and branch; otherwise the tool answers with how to
   start one (`baton_session`), as R38.5 requires. A protocol session (2025) never stands for a baton session.
   Connector and SDK sessions use **call liveness**: each tool call renews their leases, and they turn stale only
   after the lease time without a call, keeping their queued requests; a grant that arrives meanwhile goes to the
   member's inbox and the next tool answer (R38.7, D28).
3. **Tools, resources, prompts** as [mcp.md](../../contracts/mcp.md) and [mcp-tools.json](../../contracts/mcp-tools.json)
   list them: `baton_`-prefixed tools (hosts that merge several servers' tools into one list cannot confuse them),
   each with a title, `readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint: false`, a JSON Schema
   for input and output, and structured content plus a text part under the budgets of the overview. The same
   application services serve REST and MCP, so the content is the same (R11.3).
4. **Briefing as a tool and a resource.** `baton_briefing` returns it; `baton://sessions/{session}/briefing` serves
   it as a resource with `ttlMs: 30000` and `cacheScope: "session"`.
5. **MCP App board (R38.9 to R38.15).** `ui://baton/board` (MIME `text/html;profile=mcp-app`) is linked from
   `baton_status`'s `_meta.ui.resourceUri` (R38.9); the app reads through the app-only tool `baton_board` (with a
   `since` cursor, every 10 seconds while visible and after each action, paused while hidden: D29) and acts through
   `baton_handoff_respond`, `baton_release` and `baton_request_handoff`, all host-mediated tool calls that the host
   confirms ([mcp-app.md](../../contracts/mcp-app.md)). A host that renders no MCP Apps gets the same content as text
   in `baton_status` (R38.12).
6. **Authorization** as [ADR 0009](0009-identity-tokens-and-authentication.md) and [mcp-auth.md](../../contracts/mcp-auth.md);
   baton's own middleware answers 401 with
   `WWW-Authenticate: Bearer resource_metadata="…", scope="baton.read baton.claims …"` (pyfly's bare challenge is
   replaced) and 403 `insufficient_scope` for step-up.
7. **No push in v1.** Live updates reach agents in tool answers (`notices`) and in hook answers; MCP Events
   (`io.modelcontextprotocol/events`, beta) is a later option.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| Only 2026-07-28 | Simpler, but Codex 0.177.4 and older clients fail | Rejected |
| Map the MCP protocol session to the baton session | Implicit, but 2026-07-28 has none and 2025 sessions die with a replica's metadata | Rejected |
| Unprefixed tool names (`status`, `check`, `session`) | Shorter; collide in merged tool lists (OpenAI Agents SDK, Responses API) | Rejected; the requirements' names map one to one with the prefix (`status` is `baton_status`, `session` is `baton_session`) |
| One `tasks` tool with an action argument | Fewer tools, but one tool cannot be both read-only and mutating for annotations and ChatGPT confirmations | Rejected: one tool per operation |
| MCP App as an embedded console route over the REST API | Code reuse, but the iframe has no baton cookie and its CSP forbids other origins | Rejected: tool-mediated data only |

## Consequences

- The MCP adapter (AI engineer) owns tool schemas in step with the OpenAPI components they mirror; a contract test
  compares every tool's output schema with the REST schema it renders.
- pyfly's 401 challenge is wrapped by a baton middleware until pyfly adds `resource_metadata` (issue
  B-ii8irwji134w in the product review).

> **Amended by [ADR 0026](0026-text-that-reaches-agents-and-vendors.md)** (2026-12-21): `baton_release`,
> `baton_handoff` and `baton_handoff_respond` are destructive; text parts follow `frame()` and `sanitize_inline()`;
> session handles resolve only within the caller's principal.
>
> **Amended** (2026-12-22, decisions D388 to D391): decision 5's board reads everything it shows from `baton_board`'s
> `BoardSnapshot`, which gains the project's name, the reader (member, organization, time zone, first time), the
> console's address, the project's hold limits, the reader's waits, who waits on the reader with the open handoff
> request, and the titles of the handoffs' work items ([mcp-app.md](../../contracts/mcp-app.md#the-snapshot)).
> `baton_board` renews no session: an app's timer is not a member using the chat, so decision 2's call liveness
> counts the model's calls and the board's actions, never its reads. The board acts through `baton_handoff` (Hand it
> over) and `baton_answer` (Not yet, on the open handoff request) too, and opening a handoff's context is no call:
> a confirmation prompt for reading was rejected, and so was a read that acknowledges as a side effect, because it
> would contradict `readOnlyHint`.
