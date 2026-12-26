# ADR 0008: Hooks as guardrails behind one canonical event; enforcement at git and the server; fail open; trust levels

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus)
- **Research approved:** agent hosts (Technical researcher, Roland) and agent surfaces (AI engineer, Rama-Kandra)

## Context

Hook formats change often (devkit found eight host-specific failures in one Codex upgrade; four products were
renamed or retired in seven months). Every host gives a session id, a working directory, a tool name, a tool input
and a JSON deny with a reason; none gives the git branch. Hooks are guardrails, not an enforcement boundary: Codex
cloud lets a tool run on a hook error, Codex and Copilot timeouts fail open, managed-hooks-only settings drop plugin
hooks, shell commands are never checked before they run, and one hook file can fire under several hosts (VS Code
runs Claude Code hooks inside Copilot sessions). baton must never become the blocker (anti-goal) unless a project
asks to fail closed (R8.10). The hook budget is 300 ms p95 on a local network and 1.5 s of network at most (NFR-3,
NFR-4).

## Decision

1. **Surfaces in v1** (D25): Claude Code (CLI, IDEs, the Code tab of Claude Desktop, Remote Control, web and cloud
   sessions, Slack) and Codex (CLI, IDE, the Codex app, cloud) through **command hooks** that run the `baton` CLI;
   git hooks everywhere; the remote MCP server for every MCP host; SDK helpers for the Claude Agent SDK and the
   OpenAI Agents SDK. Antigravity, Grok Build (formerly Cursor) and Copilot hooks come next as new parsers.
2. **One canonical hook event.** Each host parser turns a payload into one `HookEvent`
   (`session.start`, `turn.start`, `turn.end`, `edit.intent`, `edit.done`, `agent.start`, `agent.stop`,
   `session.end`, `commit.intent`, `commit.done`, `push.intent`) defined in [hooks.md](../../contracts/hooks.md).
   The CLI resolves the repository root, remote and branch itself (`git rev-parse`, cached per session) and sends
   the event to `POST /v1/sessions/{id}/events` (or `POST /v1/sessions` for a start). The **server builds the
   answer** (decision, framed text, notices, lessons), so answer wording and rules change without client releases;
   the per-host renderer only places it in the host's output shape.
3. **Host detection.** The adapter takes the host from the payload and the environment, never from the hook file
   that ran it (`hook_event_name` casing, field names such as `turn_id`, `tool_use_id`, `conversation_id`, and
   variables such as `CLAUDECODE`, `CODEX_HOME`, `VSCODE_PID`). An unknown shape is `host: unknown`: the hook
   allows the action, warns once per session and reports the shape's keys without values (R12.6).
4. **Enforcement.** In an enforce project the hook denies early, but enforcement rests on the **git hooks**
   (pre-commit and pre-push deny foreign exclusive claims) and on the **server** (stale fencing tokens rejected;
   every edit outside a held claim journaled as `edit.inside_foreign_claim`). The board shows each session's hook
   state (`active`, `inactive`, `unknown`): a session created through MCP from a device with no hook events in its
   first two minutes, or reported by `baton doctor` as untrusted, shows the label `hooks inactive`.
5. **Command hooks, not `http` hooks.** Claude Code `http` and `mcp_tool` handlers would skip the local binary, but
   they lose the fail-open buffer and replay; they are not used in v1.
6. **Fail open by default.** The CLI decides the fail policy itself from the project's cached policy: on a network
   failure within 1.5 s (connect 500 ms) it allows (fail open) or denies paths whose kind needs claims (fail closed),
   writes the event to the outage buffer, and skips the network for 30 seconds before a probe. The deny of fail
   closed is an explicit JSON deny, which every host honors; host crash flags (`onFailure: "block"`) are not relied
   on.
7. **Trust level on every journal entry** (`trust`): `system` (baton's own timers and decisions), `device_hook`
   (a host hook on a registered device), `git_hook`, `device_cli` (a person's CLI command), `console`, `mcp_device`
   (MCP with a device or session token), `mcp_connector` (an OAuth connector: a person, no local device),
   `cloud_runner` (a cloud session with a platform-issued runner identity), `cloud_reported` (a cloud session
   without one, D30), `service` (an integrating system), `replayed` (sent from the outage buffer), `imported`
   (devkit history). Every view shows it next to the attribution; `mcp_connector`, `cloud_reported` and `replayed`
   records are source **reported** (R33.5).
8. **Codex trust.** The installed hook command is a stable wrapper (`baton hook codex <event>`) whose text never
   changes across baton versions, so an upgrade does not silently disable it; `baton doctor` checks trust.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Canonical event, server-built answers, command hooks (chosen) | One parser per host; one place for rules and wording; needs a fast CLI | **Chosen** |
| B. Per-host logic in the CLI | No server change per rule, but every rule ships in N adapters and N releases | Rejected |
| C. MCP only (the agent calls `check`) | No hooks to maintain, but nothing is automatic; the agent forgets | Rejected for hook-capable hosts; it is the MCP-only path |
| D. Git hooks only | Universal, but warns only at commit time | Kept as the backstop |
| E. Claude Code `http` hooks | No binary, but no buffer and no fail-open replay | Rejected for v1 |
| F. Hooks as the enforcement boundary | Simple story | Rejected: false; hosts let tools run on hook errors |

## Consequences

- Every host version gets recorded fixtures and a replay test ([hooks.md](../../contracts/hooks.md#fixtures-and-tests));
  a weekly job checks the latest host release.
- An enforced project is as strict as its git hooks, which `--no-verify` bypasses (R13.7); the coverage metric counts
  commits without a session.
- The CLI must start in under 100 ms before any network call: no heavy imports on the hook path.

> **Amended by [ADR 0023](0023-individual-plans-only.md)** (2026-12-21): v1 runs on individual plans only; enterprise-only parts of this record (managed snippets, Claude Tag in Slack, organization connectors, Codex cloud OIDC runner identity) are not built in v1.
>
> **Amended by [ADR 0026](0026-text-that-reaches-agents-and-vendors.md)** (2026-12-21): one `frame()` and one
> `sanitize_inline()` for all text that reaches agents, and lesson provenance (D47); and by
> [ADR 0027](0027-pull-request-check.md) (2026-12-21): a pull request check outside the member's machine (D46).
>
> **Amended by [ADR 0039](0039-baton-watch-companion.md)** (2026-12-21): `baton watch` is an observed integration for folders that are not git, with trust level `device_watch`.
>
> **Amended by [ADR 0050](0050-codex-setup-sdk-sessions-confirmed-approvals-and-run-versions.md)** (2026-12-22): Codex re-trusts a plugin's hooks after every plugin update whatever their
> text, so decision 8's stable wrapper keeps trust only for the user hooks `baton hooks install --codex` writes;
> Codex gets its hooks and its MCP server from that command, not from the plugin (D312).
