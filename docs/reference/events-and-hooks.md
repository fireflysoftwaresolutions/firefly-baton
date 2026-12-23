# Events and hooks

This page is an overview of baton's journal entries, its live event stream, and the hooks it installs in Claude
Code, Codex, and git, for when you build on baton's events or wonder what a hook does. The contracts with every field
are [`contracts/events.md`](../../contracts/events.md) and [`contracts/hooks.md`](../../contracts/hooks.md).

## Journal entries

Every change is one journal entry, of a type such as `claim.granted`, `handoff.accepted`, `item.assigned`, or
`result.recorded`. An entry holds:

| Field | What it holds |
| --- | --- |
| `chain`, `seq` | The chain (a project, an initiative, or the organization) and the entry's place in it |
| `type`, `type_version` | What happened, and the version of its payload |
| `recorded_at` | The database's time, in UTC with six fractional digits |
| `subject`, `project` | What changed, and in which project |
| `attribution` | The member, agent, device, session, lane, service account, activity, and item behind it, as ids |
| `trust` | How baton learned of it: `system`, `device_hook`, `git_hook`, `device_cli`, `console`, `mcp_device`, `mcp_connector`, `service`, `replayed`, or `imported`; the [trust levels](../../contracts/events.md#trust-levels) say which are observed and which are reported |
| `payload` | Metadata only: ids, paths, addresses, hashes, tool names, outcomes, counts, states; never contents |
| `texts` | References to free text with their salted commitments, so an erasure keeps the chain whole |

The [catalog](../../contracts/events.md#catalog) lists every type, by chain: the organization (members, devices,
tokens, imports), projects and their policy, initiatives, work, execution (runs and steps), coordination (claims and
sessions), the ledger (results and checks), handoffs and the inbox, and knowledge (lessons). See
[The journal](../concepts/journal.md).

## The live stream

`GET /v1/stream` sends events as they happen, as server-sent events, each a CloudEvent of type
`io.firefly.baton.<entry type>`:

- Filter with `project` (repeatable), `types` (prefixes such as `claim.,handoff.`), and `member=me`.
- Reconnect with `Last-Event-ID` to receive every later event of the last 2 hours, in order and none twice.
- Beyond journal entries, the stream sends `presence.digest` every 30 seconds per project, `claim.lease_warning`
  before a claim's maximum hold or a chat claim's lease ends, `inbox.item_added` to its member, and
  `stream.reload` when a reconnect asks for events older than 2 hours.
- Each reader receives only the events of projects they may see; a comment line keeps the connection alive every
  15 seconds.

Agents do not hold the stream: their notices arrive once, in the next hook answer or tool answer.

## Hooks

The hooks turn what a coding agent does into baton events, and baton's answers into what the host shows the agent.
`baton hooks install --claude-code`, `--codex`, and `--git` install them.

| Host event | What baton does |
| --- | --- |
| A session starts | Registers a baton session, sends the briefing as context, and starts the heartbeat (every 30 seconds) |
| Before an edit | Checks the paths against live claims, claims them automatically when the project says so, and allows or denies the edit |
| After an edit | Records the tool's outcome and the files' hashes |
| A prompt, a stop | Records the turn, so presence shows who is active |
| The session ends | Ends the baton session and releases its claims |
| git `pre-commit`, `post-commit`, `pre-push` | Checks the committed and pushed paths against other people's claims, and records the commit |

Every host's event becomes one canonical hook event, so the server knows nothing host-specific. Each hook has a
budget (1.5 seconds of network for an edit check) and, past it, follows the project's fail rule; see
[Resilience](../concepts/resilience.md). Hooks check edits made with the host's edit tools; a shell command that
writes files is caught by the git hooks at commit.

## Webhooks

Outbound webhooks are not in v1.

## See also

[Events contract](../../contracts/events.md) · [Hooks contract](../../contracts/hooks.md) · [REST API](rest-api.md) ·
[ADR 0007: live fan-out](../adr/0007-live-fan-out-listen-notify-sse.md) ·
[ADR 0008: hooks and fail open](../adr/0008-integration-surfaces-and-fail-open.md)
