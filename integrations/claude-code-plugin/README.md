# baton plugin for Claude Code

This plugin connects Claude Code to baton. Its hooks start a baton session, brief Claude, and check each edit
against live claims before it happens; its MCP server gives Claude every baton tool; its skill teaches Claude to
claim a document's section, a dataset, a question or files before changing them, and to hand work over.

## Contents

| Path | What it holds |
| --- | --- |
| `.claude-plugin/plugin.json` | The plugin's name, version, and description |
| `hooks/hooks.json` | The eight hooks of [packaging.md](../../contracts/packaging.md#claude-code-hookshooksjson), in exec form, each running the bare `baton` |
| `.mcp.json` | baton's MCP server at `${BATON_URL}/mcp`, with `baton mcp-headers` as the header helper |
| `skills/baton/` | A copy of the [portable skill](../skill/README.md), made by the build |
| `commands/` | `/baton:status`, `/baton:handoff` and `/baton:doctor` |

## Install

Before you begin, install the `baton` command and sign this device in, as
[Connect Claude Code](../../docs/connect-claude.md#connect-claude-code) says (steps 1 and 2).

1. Tell Claude Code where your baton is: add it to the `env` of your user settings, `~/.claude/settings.json`,
   so the plugin's MCP server finds it:

   ```json
   { "env": { "BATON_URL": "https://baton.example.org" } }
   ```

2. Add the baton marketplace and install the plugin. From a checkout of this repository:

   ```bash
   claude plugin marketplace add ./integrations/claude-code-marketplace
   claude plugin install baton@firefly-baton
   ```

   Without a checkout, add the marketplace file of a release instead, such as
   `https://raw.githubusercontent.com/fireflysoftwaresolutions/firefly-baton/v26.12.0/integrations/claude-code-marketplace/.claude-plugin/marketplace.json`.
   The marketplace pins the plugin to that release's tag, so the plugin updates only when you update the marketplace.

3. Start Claude Code in a folder bound to a baton project and check the setup:

   ```bash
   baton doctor
   claude mcp list
   ```

   `claude mcp list` shows the plugin's `baton` server as connected, and Claude's first answer carries the baton
   briefing.

Do not also run `baton hooks install --claude-code` on this device: the hooks would run twice.

## If something fails

| What you see | Why | Fix |
| --- | --- | --- |
| No briefing, and `baton doctor` reports no session | The hooks did not run, or `baton` is not on the `PATH` Claude Code sees | Run `baton doctor`. If `baton` is missing, install it again, then restart Claude Code |
| The `baton` MCP server fails to start | `BATON_URL` is not set where Claude Code reads it | Set it in `~/.claude/settings.json` as in step 1, then restart Claude Code |
| The MCP server connects but every call answers 401 | `baton mcp-headers` found no session token for that server | Run `baton login --url <your baton>` for the same address as `BATON_URL` |
| On Windows, `baton doctor` recommends `baton hooks install` | The plugin's hooks run the bare `baton`, which Windows may resolve from the current folder | Run `claude plugin disable baton@firefly-baton`, then set up the hooks and the MCP server as [Connect Claude Code](../../docs/connect-claude.md#connect-claude-code) says: `baton hooks install` writes the hooks with the launcher's absolute path |

If baton is unreachable, Claude keeps working uncoordinated, and the hooks replay what happened once baton is back.
Shell commands that write files are not checked before they run; when the work is code, the git hooks catch them
at commit (`baton hooks install --git`).

## Update or remove

To update the plugin, update the marketplace first, then the plugin, and restart Claude Code:

```bash
claude plugin marketplace update firefly-baton
claude plugin update baton@firefly-baton
```

To remove it, run `claude plugin uninstall` with the same plugin id. Your records in baton stay.

## Release check

Before each release, a maintainer installs this plugin with their own account on an individual Claude plan, signs
the device in, makes a claim from Claude Code that shows on the console board, and opens the MCP App board where the
host renders it ([Release a version](../../docs/operations/release.md#2-check-each-surface-on-a-real-account)). The
table holds the last check:

| Surface | Release | Plan | Date | Result |
| --- | --- | --- | --- | --- |
| Claude Code in the terminal | None yet | – | – | Not checked yet |
| Claude Code in the Code tab of Claude Desktop | None yet | – | – | Not checked yet |

See also: [cloud sessions of Claude Code](../claude-code-cloud/README.md), [the portable skill](../skill/README.md).
