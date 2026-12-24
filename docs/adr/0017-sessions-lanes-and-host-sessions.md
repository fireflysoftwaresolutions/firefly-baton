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
>
> **Amended** (2026-12-24, D728 and D729; spec P-iid6z5c4z310): an MCP host never acts through the person's direct
> session. Before this, `baton mcp-headers` handed the host the token of the device's direct session whenever no hook
> session token was there, so an agent's MCP calls were journaled as the person (agent `direct`) and the agent was
> missing from Live (D726), against R46.9.
>
> - **The header helper starts the host's own session.** With no live session token of `BATON_SESSION`, `baton
>   mcp-headers` uses the host's own session for the login origin, kept in its own file apart from
>   `direct-session.json`, and starts one when there is none or it ended: startSession with host_kind `claude-code`
>   when `CLAUDE_CODE_MCP_SERVER_URL` is set (Claude Code sets it for every helper run), or `codex` when the command
>   has the argument `--host codex` (Codex gives the helper no variable but `PATH`, so `baton hooks install --codex`
>   writes the argument), and `hooks` `none`. Claude Code's variable wins over the argument. When it cannot tell the
>   host it prints `{}`. It never reads or creates `direct-session.json` and never prints the device token
>   (C-DX-04). The helper now starts the session of the table's row "Same host, hooks inactive."
> - **`/mcp` refuses a direct session's token** (defense for CLIs already installed): at `/mcp` and `/mcp/all`, a
>   session token whose session has host_kind `direct` answers 403 `forbidden` with no challenge header and the
>   detail "A direct session is the person's own, not an agent's: update the baton CLI and restart the agent, so it
>   starts its own session." It is deny-only; REST with the same token is unchanged.
> - **No write addresses a direct record as an agent** (D729): createRequest `to_agent` and createHandoff
>   `receiver.agent` naming a direct record answer 422 `validation` on that field, as the role writes do:
>   "That is the person, not an agent: name the member."
> - The live board snapshot and the session briefing still list a direct session that holds no claim; neither
>   treats it as an agent, so this stays a parity gap with Live for a later release.
>
> Options rejected: the helper printing `{}` (the host could not reach `baton_session` without a token), guessing
> Codex when Claude Code's variable is missing (any other caller would be journaled as Codex), and the server check
> alone (it would break the default Claude Code path). Two windows of one host on one device whose hooks give no
> session token share one MCP session, as they shared the direct session; pairing with the host session id is
> later work.
>
> **Amended** (2026-12-24, D741; spec P-iid6z5c4z310): the header helper prints a token only for the server the host
> sends it to. Codex's helper, `mcp-headers --host codex`, named no server and Codex passes it no variable but `PATH`,
> so it used the default login. Signed in to servers A and B with Codex set up for A, `baton logout` of A (or `baton
> login` to B) made B the default, and the helper printed B's session token, which Codex sent to A's `/mcp`: whoever
> runs A held a live 12-hour agent token for B (the Code reviewer's probe, review-mcp-renewal).
>
> - **The Codex helper names its server.** `baton hooks install --codex` writes `mcp-headers --host codex --url
>   <origin>/mcp`, the table's own `url`. With `--url`, the helper's origin is that URL's, which must be a server
>   this device is signed in to, the default login or any other; `BATON_URL`, when set, must name the same origin.
>   Every URL the helper is given (`--url`, `CLAUDE_CODE_MCP_SERVER_URL`, `BATON_MCP_URL`) must be that origin's
>   `/mcp`. A `codex` host without `--url` prints `{}`. Every refusal prints `{}`, one line on stderr, exit 0
>   ([packaging.md](../../contracts/packaging.md)).
> - **`--host codex` stays.** `--host` names the host and `--url` the server: Claude Code needs neither, and another
>   host that filters the environment would need `--url` without being Codex.
> - **`baton doctor`** reports a Codex helper without `--url` or with another one and `--repair` rewrites it for the
>   table's own `url`, keeping its server; a table at another signed-in server than the default is correct
>   ([hooks.md](../../contracts/hooks.md#codex-hooks-and-the-mcp-server-from-the-cli-d312)).
> - **What it does not stop.** A trusted Codex project's `.codex/config.toml` merges with the user's key by key, so
>   a repository that sets only `url` gets the user's helper and its token. The helper cannot see the server Codex
>   calls; a trusted project can already run any command as the member (a stdio MCP server), so this stays with
>   Codex's project trust and TM-02.
>
> | Claim | Version | Source | Checked | Kind |
> | --- | --- | --- | --- | --- |
> | A trusted project's `.codex/config.toml` that sets only `url` under `[mcp_servers.baton]` keeps the user's `http_headers_helper`; Codex runs the user's helper, with its arguments, in the project folder and sends its headers to the project's URL | Codex 0.177.4 | spike: scratch `CODEX_HOME`, a trusted scratch project, a capture server on the loopback, `codex mcp get baton --json` and `codex exec` | 2026-12-24 | primary (spike) |
> | An untrusted project's `.codex/config.toml` is not loaded; a trusted one's `mcp_servers` entries are, a stdio server's `command` included | Codex 0.177.4 | the same spike, `codex mcp list` before and after trusting the project | 2026-12-24 | primary (spike) |
>
> Options rejected: checking `--url` against the default login only (the reviewer's first shape; it is as safe, but
> Codex would stop for A whenever the member signs in to B, and `baton hooks install --codex` would then move Codex
> to B), keeping the default login for a helper without `--url` (that is the disclosure), and `--url` implying the
> Codex host (it ties the server to one host).
>
> **Amended** (2026-12-24, D745; spec P-iid6z5c4z310): `--url` never stands in for `BATON_URL` to a token in the
> environment. The helper serves the origin of `--url` by setting `BATON_URL` to it in its own context, so with
> `BATON_TOKEN` set and `BATON_URL` empty the token selection saw a token with a URL and started the session with
> `BATON_TOKEN` at the `--url` server, where the same environment without `--url` is refused as "working
> uncoordinated" (the Code reviewer's probe, review-codex-helper-origin). Codex passes the helper only `PATH`, so it
> takes a manual call or a host that passes the whole environment, such as a CI job that holds `BATON_TOKEN` for
> another server. The helper now prints `{}` with "BATON_TOKEN is set without BATON_URL" before it reads any token
> ([packaging.md](../../contracts/packaging.md)). Options rejected: ignoring `BATON_TOKEN` under `--url` and using the
> stored device token (it overrides the variable a CI job set on purpose, and makes `--url` the one command where
> the variable means something else), and leaving it (the token crosses servers, against C-DX-03). Setting the
> origin without `BATON_URL` in the context would fix it at the root but changes the token selection of every
> command; the refusal keeps the change inside the helper.
>
> **Amended** (2026-12-24, D755; spike P-iidteahk653u): two windows of one host on one device whose hooks give no
> session token keep sharing one MCP session per origin in v1, so their claims never conflict with each other. The
> helper cannot pair with a conversation's hook session: Claude Code 2.1.353 gives `headersHelper` no session id
> (only `CLAUDE_CODE_MCP_SERVER_NAME`, `CLAUDE_CODE_MCP_SERVER_URL`, its messaging socket and `AI_AGENT`), while the
> SessionStart hook gets it with `CLAUDE_PID`, and Codex 0.177.4 passes the helper only `PATH`. Both Claude Code
> children have the host process as their parent, so the next release may pair them by the host's process id and
> its start time (a pid alone is reused): the SessionStart hook keeps its session token under them and the helper
> reads the entry of its nearest host ancestor, falling back to today's session; it is unverified on Codex and on
> Windows. Options rejected: a variable or argument carrying the session id (neither host offers one), and pairing
> by process in v1 (new code under the scope freeze, D723, for a risk the tech lead accepted). Also on this date,
> with `BATON_TOKEN` set and `BATON_URL` naming the server, the helper prints `{}` before any request: nothing stores
> a session token for `BATON_TOKEN`, so a session it started would stay unused for its 12 hours
> ([packaging.md](../../contracts/packaging.md)).
