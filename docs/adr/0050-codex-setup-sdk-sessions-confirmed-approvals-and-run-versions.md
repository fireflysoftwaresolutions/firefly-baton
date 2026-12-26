# ADR 0050: Codex set up by the CLI, SDK sessions as context managers, confirmed approvals from the device CLI, a run's own version

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). Asked by the DevEx engineer
  (Kid, M1707), the AI engineer (Rama-Kandra, M1690), the red team (M1756) and the Database engineer (Dozer, M1778,
  through the tech lead); the Security engineer (The Keymaker) adds the confirmable operations
- **Applies:** D287, D288, D301, D306, D311, D312, D313
- **Amends:** [ADR 0008](0008-integration-surfaces-and-fail-open.md) (decision 8),
  [ADR 0019](0019-packaging-for-agent-hosts.md) (decisions 2 and 6),
  [ADR 0035](0035-determinism-and-state-verification.md) (decision 7),
  [ADR 0047](0047-places-person-confirmations-and-chain-breaks.md) (decision 4)

## Context

The first builds found four places where a record assumed something that does not hold:

1. **Codex (M1707).** Codex 0.177.4 never expands `${BATON_URL}` in a plugin's `mcp.json`, so the plugin's MCP server
   cannot start ("relative URL without a base"). And it trusts a plugin hook by two hashes, the entry's and the
   plugin files', so a version-only update moves a trusted hook to `modified`, and Codex skips it until the member
   trusts it again. ADR 0008 decision 8 kept the command text stable so an upgrade would not silently disable the
   hooks; for plugin hooks that is not enough.
2. **The Python SDK (M1690).** The Claude Agent SDK for Python (0.2.200) has no session start or end callbacks, so
   ADR 0019 decision 6's "hook callbacks for SessionStart" cannot be built. The AI engineer starts and ends the
   session with an async context manager (D287) and keeps no outage buffer (D288).
3. **Approvals (M1756, red team F1, High).** `approvePlan`, `approveResult`, `rejectResult` and `approveStep` are
   person-only, but the rules tested `agent_id`, so a device token passed them. The fix makes a device token answer
   `person-required` there; ADR 0047 decision 4 says such writes from the device CLI take a person confirmation, and
   the contract did not give them the header. `deleteProjectGrant` is a grant change, which D306 makes person-only,
   and has no confirmation path either.
4. **Run versions (M1778).** A step's change bumps both the step's and the run's `version` but journals only the
   step's `after`, so `baton verify state` finds the runs family in disagreement after any step change.

**Forces.**

- **Requirements:** a Codex member gets the hooks and the MCP server working, and keeps them working across baton
  updates (ADR 0008 decision 8, R12); the SDK helpers call the same endpoints as the CLI hooks (D25); a write a token
  an agent holds could not make never passes with a device token unconfirmed (D169); every verified change journals
  its state (ADR 0035 decision 7).
- **What must not change:** `baton mcp-headers` prints a session token for the login origin only (C-DX-03, C-DX-04);
  hook entries the CLI writes use the absolute launcher path (C-DX-01); one canonical hook event (ADR 0008
  decision 2); the journal's entry shapes; `If-Match` on step writes uses the step's version (ADR 0014).
- **Quality attributes:** nothing a member must redo after each update; the setup works without environment
  variables, which Codex filters out of the helper's environment; verification is exact.
- **Constraints:** Codex 0.177.4 as installed, the Python Claude Agent SDK 0.2.200, the contract tests that keep
  `CONFIRMABLE_OPERATIONS` equal to the operations with `X-Baton-Confirmation`.

## Decision

### 1. Codex gets its hooks and its MCP server from `baton hooks install --codex` (D312, D301)

- The Codex plugin ships the skill and the AGENTS.md snippet in the legacy `.codex-plugin/plugin.json` layout
  (D301: the Agent Plugins format's `mcp.json` accepts only `url` and `headers` and drops `Authorization`). It ships
  no `hooks.json` and no `mcp.json`.
- `baton hooks install --codex` writes the eight hook entries into `$CODEX_HOME/hooks.json` (absolute launcher path
  and `hook codex <event>`; Codex trusts a user hook by its entry alone, so trust holds across baton updates) and one
  `[mcp_servers.baton]` table into `$CODEX_HOME/config.toml` with `url = "<login origin>/mcp"` and the header
  helper. It changes nothing else in `config.toml`, and `baton hooks uninstall --codex` removes both. Without a
  login it writes the hooks and says to log in and run it again.
- `baton mcp-headers` reads only its own state (the login origin and the credential store), because Codex gives the
  helper a filtered environment.
- `baton doctor` checks the entries' trust, the table, and that its `url` is the login origin's `/mcp`.

[hooks.md](../../contracts/hooks.md#codex-hooks-and-the-mcp-server-from-the-cli-d312) and
[packaging.md](../../contracts/packaging.md#codex-the-plugin-and-baton-hooks-install---codex) hold the contract.

### 2. Python SDK sessions open and close with `async with` and buffer nothing (D287, D288)

`baton_sdk.integrations.claude_agent_sdk` and `openai_agents` each give an async context manager: entry calls
`startSession` (`host_kind` `claude-agent-sdk` or `openai-agents-sdk`, hooks active), exit calls `endSession`,
also when the agent's code raises. Inside it the Claude Agent SDK's tool hooks send `edit.intent` and `edit.done`
through `postSessionEvent`, parsed by `baton_protocol`'s Claude Code parser; the OpenAI Agents SDK gets a
`ToolInputGuardrail` and `RunHooks`. The helpers keep no outage buffer: they run in the operator's process, where the
CLI's per-device buffer does not exist, so on a network failure they answer as the hooks do (ADR 0008 decision 6)
and replay nothing. This replaces the session start callback of ADR 0019 decision 6.

### 3. Approvals and grant removal take a person confirmation from the device CLI (D311)

`approvePlan`, `approveStep`, `approveResult`, `rejectResult` and `deleteProjectGrant` are never through a token an
agent holds (403 `person-required`), and from the device token they take `X-Baton-Confirmation` and answer 403
`person-confirmation-required` without a valid one, as ADR 0047 decision 4 says. A chat approver keeps
`baton_step_approve`, which the host confirms (ADR 0043). `putProjectGrant` and `revokeProjectGrant`, which already
take the header, now list `person-confirmation-required` too. The operations with the header number 36 (31 before).

### 4. A run's version counts the run's own changes (D313)

In every verified family, a subject's `version` moves only in a transaction that journals that subject's `after`.
A run and its steps are separate subjects: the run's `version` counts changes of its own fields (state, owner,
session; playbook and item are fixed at the start), and a step's change (added, changed, assigned, transitioned,
approved, held, released) moves only that step's `version`. A write that changes both journals both, as a step's
block that blocks its run does (`step.transitioned` and `run.state_changed`). `getRun`'s `ETag` is the run's own
version, so a step's change leaves it as it is; readers tell a newer read by `Baton-Journal-Position`, and step
writes keep `If-Match` on the step's version.

## Options considered

| Question | Option | Trade-off | Verdict |
| --- | --- | --- | --- |
| Codex setup (D312) | A. `baton hooks install --codex` writes user hooks and `[mcp_servers.baton]`; the plugin keeps the skill | Hooks keep their trust across updates and the MCP address is right; two steps instead of one (add the plugin, run the command) | **Chosen** |
| | B. The plugin keeps `hooks.json` and drops `mcp.json`; the member re-trusts in `/hooks` after each update | One step to install, but every update silently stops baton's hooks until the member notices, the failure ADR 0008 decision 8 meant to prevent | Rejected |
| | C. Keep both files and the README's manual `config.toml` entry (D302) | No contract change, but a broken MCP entry on every start until the member edits a file by hand, and B's re-trust | Rejected; replaces D302 |
| SDK sessions (D287) | A. An async context manager starts and ends the session | Works in both SDKs, and the exit runs on errors too | **Chosen** |
| | B. Hook callbacks for session start and end, as ADR 0019 said | The SDK has none in Python | Not possible |
| SDK outage buffer (D288) | A. None: fail as the hooks do, replay nothing | No disk state in an operator's process; an outage leaves a gap in the journal | **Chosen** |
| | B. An in-memory buffer replayed on recovery | Fewer gaps, but lost with the process and a second replay client to keep | Rejected for v1 |
| Grant removal from the device CLI (D311) | A. `person-required` for agent tokens and a confirmation for the device token | The same path as the other two grant changes | **Chosen** |
| | B. Console only; the CLI uses `revokeProjectGrant` | One operation fewer to confirm, but a CLI user meets a refusal for the plain case | Rejected |
| Run versions (D313) | A. A run's version counts only its own fields | Matches the entries journaled today; no extra entries; each version means one subject's changes | **Chosen** |
| | B. Every run version bump journals the run's `after` too | Keeps the run's ETag moving with its steps, but adds a run entry to every step change, for an ETag no write checks | Rejected |

## Threats

| Entry point | Threat (STRIDE) | Mitigation the contract carries |
| --- | --- | --- |
| `baton hooks install --codex` writing `config.toml` | Tampering: the CLI damages a member's own Codex settings, or a repository steers it | User scope only; only the `[mcp_servers.baton]` table changes, and the command says which values it replaced; the address is the login origin, never an environment variable or a repository file |
| The Codex header helper | Information disclosure: a token sent to another server | Unchanged: `baton mcp-headers` prints a session token for the login origin's `/mcp` only (C-DX-03, C-DX-04) and reads no variable |
| Approvals and grant removal with a device token | Elevation: an agent on the member's device approves a plan, result or step, or removes a grant, with the device token | 403 `person-required` for every token an agent holds; the device token needs a person confirmation of that exact request, approved in a console session (ADR 0047 decision 4) |
| SDK sessions without a buffer | Repudiation: actions during an outage leave no record | Accepted for v1 and stated in packaging.md; the git hooks and the server's own checks still apply (ADR 0008 decision 4) |

## Research

| Claim | Version | Source | Checked | Kind |
| --- | --- | --- | --- | --- |
| A plugin `mcp.json` URL `${BATON_URL}/mcp` stays literal and fails with "relative URL without a base"; Codex's MCP config path has no variable substitution | Codex 0.177.4 | The DevEx engineer's spike through `codex app-server` in a scratch `CODEX_HOME`; `codex-mcp/src/plugin_config.rs`, `config/src/mcp_types.rs` at tag `rust-v0.177.4` (M1707) | 2026-12-22 | primary (spike) |
| A plugin hook's trust is `trusted_hash` (the entry) and `trusted_content_hash` (the plugin's files); a version-only bump changed the second and set `trustStatus` `modified`; a user `hooks.json` entry has only the first | Codex 0.177.4 | same | 2026-12-22 | primary (spike) |
| A user `[mcp_servers.baton]` table replaces the plugin's server of that name, and the helper's `Authorization` header reached the server | Codex 0.177.4 | same | 2026-12-22 | primary (spike) |
| Codex runs `http_headers_helper` with a filtered environment: `PATH` reaches it, an exported variable did not | Codex 0.177.4 | same | 2026-12-22 | primary (spike) |
| The Python Claude Agent SDK has no session start or end callbacks | claude-agent-sdk 0.2.200 | The AI engineer's reading of the installed package (M1690) | 2026-12-22 | primary (reported) |
| The installed Codex is 0.177.4 | Codex 0.177.4 | `codex --version` on this machine | 2026-12-22 | primary (installed) |

Could not verify:

- The Claude Agent SDK claim myself: the workspace's environment does not install the optional extra; the AI
  engineer's tests against 0.2.200 prove it.
- Whether `http_headers_helper` takes an absolute launcher path with spaces on Windows as written: the DevEx
  engineer's Windows fixture settles it, with the launcher spike of hooks.md.

## Consequences

- A Codex member adds the plugin for the skill and runs `baton hooks install --codex` once per device after
  `baton login`; baton updates no longer ask them to trust the hooks again.
- The DevEx engineer removes `hooks.json` and `mcp.json` from the Codex plugin, writes the `config.toml` table in
  `baton hooks install --codex`, and updates the plugin README and `baton doctor`.
- SDK-driven agents leave a gap in the journal during an outage; operators who need none run the CLI's hooks.
- The Security engineer adds five operations to `CONFIRMABLE_OPERATIONS` and their summary phrases; the contract
  test counts 36.
- The Senior engineer stops bumping the run's version on step changes; the Database engineer's verifier folds runs
  and steps as separate subjects.
- To revisit: plugin hooks once Codex keeps a plugin hook's trust across versions, and an SDK buffer if operators ask.

> **Amended by [ADR 0017](0017-sessions-lanes-and-host-sessions.md)** (2026-12-24, D728, D741, D745): the header
> helper no longer serves the login origin only and no longer reads only its own state, so the Context's list of
> what must not change, the Decision's `baton mcp-headers` line and the Threats row of the Codex header helper hold as
> that record's amendments say. `baton hooks install --codex` writes `mcp-headers --host codex --url <origin>/mcp`, and the helper
> serves the origin of `--url`, any server this device is signed in to (D741); it reads `CLAUDE_CODE_MCP_SERVER_URL`,
> `BATON_MCP_URL`, `BATON_URL`, `BATON_SESSION` and `BATON_TOKEN` where the host passes them, prints `{}` while
> `BATON_TOKEN` is set (D745), and starts the host's own session instead of handing out the direct session (D728).
> The threat stays the same and its mitigation is stronger: a session token goes only to the `/mcp` of the server it
> belongs to, every refusal prints `{}`, and the device token is never printed (C-DX-03, C-DX-04,
> [packaging.md](../../contracts/packaging.md)).

## Plan of work

| Owner | Work | Contract |
| --- | --- | --- |
| DevEx engineer (Kid) | Drop `hooks.json` and `mcp.json` from `integrations/codex-plugin/`; `baton hooks install --codex` writes, and `baton hooks uninstall --codex` removes, the `[mcp_servers.baton]` table; `baton doctor` checks it; the plugin README's steps | hooks.md, packaging.md |
| AI engineer (Rama-Kandra) | The SDK helpers as built (D287, D288), with the context manager's exit on errors tested | packaging.md |
| Security engineer (The Keymaker) | `CONFIRMABLE_OPERATIONS` and `PHRASES` for `approvePlan`, `approveStep`, `approveResult`, `rejectResult` and `deleteProjectGrant`; the person-only rule on `deleteProjectGrant` | openapi.yaml, ADR 0047 |
| Frontend engineer (Trinity) | Regenerate the console API types | openapi.yaml |
| Senior engineer (Neo) | `execution`: a step's change moves only the step's version | events.md, openapi.yaml |
| Database engineer (Dozer) | The verifier's fold of runs and steps under D313 | events.md |
