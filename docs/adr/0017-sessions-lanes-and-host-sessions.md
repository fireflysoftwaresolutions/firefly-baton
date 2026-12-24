# ADR 0017: Sessions, lanes and host session ids; what a session is in each surface

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus)
- **Settles:** OQ-12

## Context

A session is one run of one agent (or a person in the console or CLI) on one device (glossary). Hosts resume, clear,
compact and fork conversations (Claude Code `source`), run sub-agents that fire the same hooks as their parent
(devkit crew lanes, Claude Code sub-agents with `agent_id`), and some surfaces have no device (claude.ai, ChatGPT) or
no hooks. Every record carries a session (R1.2).

## Decision

1. **Identity of a host session:** `(device, host_kind, host_session_id)`. The session-start event of a known live
   triple resumes the same baton session (UC-2 2b); an ended one starts a new session whose briefing lists the
   claims the old one lost (UC-2 2c). Claude Code `source: resume | clear | compact` resumes; `fork` starts a new
   session linked to the old one (`forked_from`); Codex `resume` resumes.
2. **Sub-agents are lanes (OQ-12).** A hook payload with an `agent_id` (Claude Code), a SubagentStart or
   SubagentStop event, or a devkit crew lane report creates or ends a **lane** of the parent session with its label
   (`agent_type`, the crew member). Lanes share the session's claims; lanes of one session never conflict; edits
   and results record the lane. devkit's own file scopes stay devkit's.
3. **Surfaces.**

   | Surface | Session created by | Device | Agent |
   | --- | --- | --- | --- |
   | Claude Code, Codex with the plugin | Session-start hook | The member's registered device | `claude-code`, `codex` |
   | Same host, hooks inactive | `baton_session` | Registered device (device token through the header helper) | Same, marked hooks inactive |
   | claude.ai, Claude Desktop chat and Cowork, ChatGPT | `baton_session` | The member's `connector` device for that host (R38.6) | `mcp:claude-ai`, `mcp:claude-desktop`, `mcp:chatgpt` |
   | Claude Code self-hosted environments, Codex cloud on Enterprise | Session-start hook after the runner token exchange | The environment's `cloud` device | `claude-code`, `codex` |
   | Claude Code on the web without a runner identity | `baton_session` through the member's connector | The member's `connector` device, labeled cloud | `claude-code`, advise only (D30) |
   | Claude Agent SDK, OpenAI Agents SDK (forge, agent bridge) | SDK helper with a delegated token | The runner device of the service account | `claude-agent-sdk`, `openai-agents-sdk` |
   | Console | Sign-in | `web console` (no device record) | `direct` |
   | CLI outside an agent (`baton claim` in a terminal) | First command of the day on the device | The device | `direct` |

4. **Direct sessions.** A person's console sign-in and their direct CLI use each open a session with agent `direct`
   (one console session per sign-in, one CLI session per device that ends after the stale timeout), so every record
   carries a session and AC-2 holds.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| Sub-agents as sessions | Each visible on its own, but they would conflict with their parent's claims | Rejected (OQ-12) |
| Session per conversation turn | Fine-grained, but claims would end every turn | Rejected |
| No session for console actions | Simpler, but R1.2 asks for a session on every record | Rejected |

## Consequences

- The board shows lanes under their session; accounting sums agent time per session, not per lane.

> **Amended by [ADR 0023](0023-individual-plans-only.md)** (2026-12-21): v1 runs on individual plans only; enterprise-only parts of this record (managed snippets, Claude Tag in Slack, organization connectors, Codex cloud OIDC runner identity) are not built in v1.
>
> **Amended by [ADR 0025](0025-others-history-and-personal-data-in-shared-records.md)** (2026-12-21): other
> members' sessions are listed while live and for 24 hours after they end; their history needs an admin or auditor
> with a reason, journaled (D51).
>
> **Amended by [ADR 0029](0029-parked-claims-after-an-accepted-handoff.md)** (2026-12-21): a coding session's start
> (and its return from stale) adopts the claims parked for its member in its project, inside the start transaction,
> with new tokens; `HandoffAccept.session` may name any live session of the accepting member in the project (D63,
> D65, D66).
>
> **Amended by [ADR 0037](0037-resilience-and-recovery.md)** (2026-12-21): a session that has not ended resumes on its next call; a stopped step resumes from its checkpoint.
>
> **Amended** (2026-12-24, D726; spec P-iid3qjbauje6): decision 4's `direct` record is the person working herself,
> never an agent. listAgents never answers it, updateAgent answers 404 for it, no role write takes it as a holder
> (422 `validation`), distribution never proposes it, and a team's page counts no agent for it. getPresence and
> reportWho list a direct session only while it holds a claim or runs a step. The record itself stays, so every
> session keeps its attribution (R1.2).
