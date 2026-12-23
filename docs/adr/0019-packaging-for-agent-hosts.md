# ADR 0019: v1 host packages: Claude Code and Codex plugins, one skill, the ChatGPT app, SDK helpers; no Desktop extension

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus); DevEx engineer (Kid) consulted
- **Applies:** D25

## Context

v1 covers the whole Claude and ChatGPT ecosystems (D25). Claude Code reads plugins (hooks, MCP servers, skills,
commands) from marketplaces; enterprises with `allowManagedHooksOnly` ignore plugin hooks unless managed. Codex reads
plugins from repository or personal marketplaces, skips untrusted hooks, and keeps hook plugins out of its public
directory. Agent Skills are read from `.claude/skills/` (Claude Code) and `.agents/skills/` (Codex and others).
ChatGPT apps are remote MCP servers with OAuth published to a workspace. forge and agent bridge embed the Claude
Agent SDK; others use the OpenAI Agents SDK.

## Decision

v1 ships, from `integrations/` ([packaging.md](../../contracts/packaging.md) has the manifests):

1. **Claude Code plugin** `baton` in a baton marketplace: `hooks/hooks.json` (SessionStart, UserPromptSubmit,
   PreToolUse and PostToolUse for `Edit|Write|MultiEdit|NotebookEdit`, Stop, SessionEnd, SubagentStart,
   SubagentStop), `.mcp.json` (remote MCP with a `headersHelper` that prints a session or device token), the skill,
   commands (`/baton:status`, `/baton:claim`, `/baton:handoff`, `/baton:who`). Plus a managed-settings snippet.
   It covers the CLI, the IDEs, the Code tab of Claude Desktop and Remote Control; for web and cloud sessions the
   repository commits the same hooks in `.claude/settings.json` with a runner token secret.
2. **Codex plugin** `baton` in a repository or personal marketplace: `hooks.json` with stable wrapper commands,
   `mcp.json` with `http_headers_helper`, the skill, an AGENTS.md snippet; plus a `requirements.toml` managed-hooks
   snippet for enterprises and a setup script for Codex cloud that installs the CLI and the git hooks.
3. **One portable Agent Skill** `baton` (`SKILL.md` plus references) installed into `.claude/skills/baton/` and
   `.agents/skills/baton/`: when to call `baton_check`, how to read a conflict answer, how to hand off.
4. **ChatGPT app definition**: the remote MCP server with OAuth, tool annotations, the MCP App board, published to
   the workspace by an admin.
5. **Claude.ai and Claude Desktop connector**: the same remote MCP server as an organization custom connector with
   OAuth, plus the skill uploaded to the organization.
6. **Python SDK helpers**: `baton_sdk.integrations.claude_agent_sdk` (in-process hook callbacks for PreToolUse,
   PostToolUse, SessionStart and Stop that call the same server endpoints as the CLI hooks) and
   `baton_sdk.integrations.openai_agents` (a tool guardrail and run hooks with the same behavior), as optional
   extras of `firefly-baton-sdk`.
7. **Git hooks** installed by `baton hooks install --git`.
8. **No Claude Desktop extension (`.mcpb`) in v1.** The Code tab already runs Claude Code with the plugin's device
   identity; chat and Cowork do not edit local files, so device identity adds little there; its signing procedure
   is unverified.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| Hooks installed only by `baton hooks install` into settings files | No marketplace, but no updates and no skill or MCP bundling | Kept as a fallback command |
| A `.mcpb` Desktop extension | Device identity in chat, local git state; signing unverified | Later |
| One skill per host | Tailored, but N copies to keep in step | Rejected: one portable skill |

## Consequences

- The DevEx engineer owns `integrations/` and keeps manifest versions in step with the CLI.
- Managed snippets are documentation the organization's admin deploys; baton cannot install them.

> **Amended by [ADR 0023](0023-individual-plans-only.md)** (2026-12-21): v1 runs on individual plans only; enterprise-only parts of this record (managed snippets, Claude Tag in Slack, organization connectors, Codex cloud OIDC runner identity) are not built in v1.
>
> **Amended by [ADR 0039](0039-baton-watch-companion.md)** (2026-12-21): the CLI's `watch` extra and its per-user agents.
>
> **Amended by [ADR 0050](0050-codex-setup-sdk-sessions-confirmed-approvals-and-run-versions.md)** (2026-12-22): decision 2's Codex plugin carries the skill and the AGENTS.md snippet only;
> `baton hooks install --codex` writes the hooks and a `[mcp_servers.baton]` table at the login origin (D312, D301).
> Decision 6's SDK helpers start and end the session with an async context manager instead of session callbacks,
> which the Python Claude Agent SDK lacks, and keep no outage buffer (D287, D288).
