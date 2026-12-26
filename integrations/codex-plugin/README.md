# baton plugin for Codex

This plugin gives Codex (the CLI, the IDE extension and the ChatGPT desktop app's local threads) baton's skill,
which teaches Codex to claim a document's section, a dataset, a question or files before changing them, to answer a
conflict, and to hand work over. The hooks that check each patch against live claims, and baton's MCP server, come
from `baton hooks install --codex` on your device, not from the plugin.

## Contents

| Path | What it holds |
| --- | --- |
| `.codex-plugin/plugin.json` | The plugin's name, version, description, and where its skill is |
| `skills/baton/` | A copy of the [portable skill](../skill/README.md), made by the build |
| `agents-snippet.md` | A section to paste into a repository's `AGENTS.md` |

The plugin ships no hooks and no MCP server ([packaging.md](../../contracts/packaging.md)). Codex trusts a
plugin's hook by a hash of the plugin's files too, so every plugin update would stop the hooks until you trusted
them again, and it never expands `${BATON_URL}` in a plugin's MCP address. A hook in your own Codex home is trusted by
its entry alone, and the CLI knows the address you signed in to.

## Install

Before you begin, install the `baton` command with the release's install script
([Install the clients](../../docs/how-to/install-the-clients.md)), then sign this device in with
`baton login --url https://<your baton>`.

1. Add the baton marketplace and install the plugin. From a checkout of this repository:

   ```bash
   codex plugin marketplace add ./integrations/codex-marketplace
   codex plugin add baton@firefly-baton
   ```

   The marketplace pins the plugin to a release tag of this repository.

2. Add baton's hooks and MCP server to your Codex home:

   ```bash
   baton hooks install --codex
   ```

   It writes the eight hooks to `$CODEX_HOME/hooks.json` (`~/.codex` by default) with the absolute path of your
   `baton`, and baton's MCP server to `$CODEX_HOME/config.toml` at the address you signed in to.

3. Trust the hooks: open Codex, run `/hooks`, and trust the eight baton hooks. Codex runs no hook you have not
   trusted.

4. Check the setup with `baton doctor`: `codex mcp` shows the address of baton's MCP server, and `codex trust`
   shows whether Codex trusts the eight hooks. Then start Codex in a folder bound to a baton project: its first answer
   carries the baton briefing.

To make the rules part of a repository's instructions, paste [agents-snippet.md](agents-snippet.md) into its
`AGENTS.md`.

## If something fails

Start with `baton doctor`. `baton doctor --repair` fixes what the CLI can fix on its own (hooks and the MCP server
that name an old path of `baton` or another server) and says what it changed; trusting a hook stays your decision.

| What you see | Why | Fix |
| --- | --- | --- |
| No briefing; `baton doctor` says `codex trust: 8 hooks untrusted` (or `modified`) | Codex skips a hook until you trust it, and asks again when the hook's entry changes | Run `/hooks` in Codex and trust the baton hooks |
| No briefing after you moved or reinstalled `baton`; `baton doctor` says `the launcher moved` | The hooks name the old path of `baton` | Run `baton doctor --repair` (or `baton hooks install --codex`), then trust the hooks in `/hooks` |
| The `baton` MCP server is missing; `baton doctor` says `codex mcp: no [mcp_servers.baton]` or `points to` another address | Step 2 ran before `baton login`, or you signed in to another server since | Run `baton login --url <your baton>` if you have not, then `baton doctor --repair` |
| `baton hooks install --codex` says your `config.toml` defines the baton MCP server outside its own table | An inline table or dotted keys, which baton does not rewrite line by line | Move the server into one `[mcp_servers.baton]` table, then run the command again |

If baton is unreachable, Codex keeps working uncoordinated, and the hooks replay what happened once baton is back.
Shell commands that write files are not checked before they run; when the work is code, the git hooks catch them
at commit (`baton hooks install --git`).

## Update or remove

To update the skill, pull a newer checkout and add the plugin again; your hooks stay trusted, because they are not
the plugin's. For a marketplace added from git, upgrade it first:

```bash
codex plugin marketplace upgrade firefly-baton
codex plugin add baton@firefly-baton
```

To remove baton, run `codex plugin remove` with the same plugin id, and `baton hooks uninstall --codex` for the
hooks and the MCP server. Your records in baton stay.

## Release check

Before each release, a maintainer installs this plugin with their own ChatGPT Plus or Pro account, which includes
Codex, signs the device in, and makes a claim from Codex that shows on the console board
([Release a version](../../docs/operations/release.md#2-check-each-surface-on-a-real-account)). The table holds the
last check:

| Surface | Release | Plan | Date | Result |
| --- | --- | --- | --- | --- |
| The Codex CLI | None yet | – | – | Not checked yet |
| The Codex app | None yet | – | – | Not checked yet |

See also: [cloud tasks in Codex](../codex-cloud/README.md), [the portable skill](../skill/README.md).
