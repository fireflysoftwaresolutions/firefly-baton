# `firefly-baton-cli`

`firefly-baton-cli` installs the `baton` command. It signs a device in, answers the hooks of Claude Code and Codex,
installs the git hooks that check claims before a commit or a push, keeps each agent session alive in the
background, and buffers events while the server cannot be reached, so baton never blocks your work.

[Install](#install) · [Sign in](#sign-in) · [Install the hooks](#install-the-hooks) ·
[Everyday commands](#everyday-commands) · [Exit codes](#exit-codes) · [What happens offline](#what-happens-offline) ·
[Where it keeps things](#where-it-keeps-things) · [Fix problems](#fix-problems)

## Install

You need Python 3.11 or later from [uv](https://docs.astral.sh/uv/) or python.org (not the Microsoft Store
Python), on macOS 14 or later, Windows 11, or Linux with glibc 2.31 or later.

```bash
uv tool install firefly-baton-cli
baton --help
```

## Sign in

```bash
baton login --url https://baton.example.org
```

`baton login` shows a short code and the approval page. Open the page, sign in, check that the request shows this
device, and approve it. The command waits for the approval and stores the device token in your operating system's
credential store. Add `--name` to propose another device name and `--org` when you belong to more than one
organization.

`baton login --admin` asks for a fresh approval and stores a one-hour administrator token for privileged operations; your
device token stays as it is. `baton logout` revokes the device token on the server and removes every credential of
that server from this device.

## Install the hooks

The Claude Code and Codex plugins install the host hooks for you. Without the plugins, or on Windows, run:

```bash
baton hooks install                    # Claude Code, Codex and git, for you on this device
baton hooks install --claude-code --scope project    # Claude Code hooks in this repository only
baton hooks install --git --repo       # git hooks in this repository only
```

| What | User scope (default) | Project scope |
| --- | --- | --- |
| Claude Code | `~/.claude/settings.json` (`CLAUDE_CONFIG_DIR`) | `.claude/settings.json` |
| Codex | `~/.codex/hooks.json` (`CODEX_HOME`) | `.codex/hooks.json` |
| git | the global git configuration, once per device | `--repo`: this repository's configuration |

Each entry runs the absolute path of the installed `baton`, so a `baton.cmd` or `baton.exe` in a repository can
never run in its place. Installing again changes nothing and says `already installed`; your own hooks in those files
stay untouched. Codex runs a new or changed hook only after you trust it: open Codex and run `/hooks`.

Git 2.54 or later gets config-defined hooks, which run next to husky, the pre-commit framework or `core.hooksPath`.
Older git gets a small `sh` script in `.git/hooks` that runs the existing hook first. `baton hooks uninstall` with the
same options removes only baton's entries and puts a chained hook back.

## Everyday commands

| Command | What it does |
| --- | --- |
| `baton who src/api/users.py` | Who holds a path. Exits 3 when someone else does. |
| `baton check <paths>` | Checks paths against live claims without claiming. |
| `baton claim 'src/api/**' --reason "refund refactor"` | Claims paths or patterns of this repository; `--mode shared`, `--wait` to queue. |
| `baton renew <claim>`, `baton release <claim>` | Renews or releases a claim with its current fencing token. |
| `baton handoff --to <member> --claim <claim> --state "…" --next "…"` | Hands claims and items to a member, or to `next-session`. |
| `baton tasks` | Your open work items. |
| `baton task ls\|show\|add\|start\|edit\|done` | Lists, adds, starts (takes the item's lock on this branch), changes, and finishes work items. |
| `baton trace src/api/users.py` | Walks the trace graph from a file, commit, item, or plan. |
| `baton session start\|end\|ls` | Your sessions; claims you make in a terminal belong to this device's direct session. |
| `baton status` | Your login, credential store, outage state, buffered events, and live claims. |
| `baton whoami` | The member, organization, and token this device acts with. |
| `baton doctor` | Checks the login, credential store, hooks, git hooks, heartbeats, and server. |
| `baton replay` | Sends the events buffered during an outage. |

Every command takes `--json` and prints the API's fields. `--debug` writes debug lines to stderr with tokens
removed.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Done |
| 2 | Refused or invalid: a bad argument, not signed in, a problem the server reported |
| 3 | Conflict: someone else holds the path or claim |
| 4 | Not found |
| 5 | baton is unreachable; hooks work uncoordinated (fail open) |
| 6 | Denied because baton is unreachable and the project fails closed |

## What happens offline

When the server does not answer within its budget (1.5 seconds for an edit, 3 seconds at session start), the hook
lets the action through and says `baton unreachable: working uncoordinated`, at most every 10 minutes. It keeps the
event in an outage buffer and skips the network for 30 seconds. A project that fails closed denies edits of paths
that need a claim instead, and names the contact to ask. When the server answers again, baton sends the buffer in
order; the server records each event once and never grants a claim back in time.

## Where it keeps things

| What | Where |
| --- | --- |
| Device, administrator, and session tokens | The OS credential store: macOS Keychain; Windows Credential Manager, persisted on this computer only; Linux Secret Service for the device token and the kernel keyring for session tokens. Never a file. |
| Linux without a Secret Service (SSH, servers, WSL) | The kernel keyring, which a reboot clears: run `baton login` again after a reboot. |
| CI and containers | `BATON_TOKEN` with `BATON_URL`; nothing is stored. |
| Logins, session cache, outage buffer, installation id | The data directory, user-only: `~/Library/Application Support/firefly-baton`, `%LOCALAPPDATA%\firefly-baton` or `$XDG_STATE_HOME/firefly-baton`. Set `BATON_DATA_DIR` to use another folder. |

A token goes only to the server it was issued for. `BATON_URL` picks among the servers you signed in to; a server you
did not sign in to is refused, so a repository's settings cannot send your token elsewhere. `baton mcp-headers`,
which the MCP configurations call, prints a session token, never the device token.

## Fix problems

| Symptom | What to do |
| --- | --- |
| `not signed in` | `baton login --url https://<your server>` |
| `is not a server you logged in to` | `BATON_URL` names another server: sign in to it with `baton login --url …`, or unset `BATON_URL`. |
| The hooks do not run | `baton doctor`: it reports missing, turned off (`disableAllHooks`), or moved hooks; run `baton hooks install` again. In Codex, trust the hooks with `/hooks`. |
| `git pre-commit … overridden` | A repository set `hook.baton-pre-commit.command`: remove it with `git config --unset hook.baton-pre-commit.command`. |
| Events wait in the buffer | `baton replay` once the server answers; `baton status` shows how many. |
| `kernel keyring: tokens are cleared at reboot` | Expected on Linux without a Secret Service: sign in again after a reboot. |
| A heartbeat stopped | The session's claims expire when it is idle; the next hook of the session starts a new session if the server ended it. |

## See also

[Hook contract](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/hooks.md) ·
[Packaging for agent hosts](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/packaging.md) ·
[Client platforms (ADR 0022)](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/adr/0022-client-platforms.md) ·
[The Python SDK](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/packages/sdk/README.md)
