# `firefly-baton-cli`

`firefly-baton-cli` installs the `baton` command for any kind of shared work: research, documents, data, and code.
It plans who does what, shows what waits for you, claims a part of the work before anyone collides, hands work over,
and keeps the ledger of results and changes. It also signs a device in, answers the hooks of Claude Code and Codex,
installs the git hooks that check claims before a commit or a push, keeps each agent session alive in the
background, and buffers events while the server cannot be reached, so baton never blocks your work.

[Install](#install) · [Sign in](#sign-in) · [Install the hooks](#install-the-hooks) ·
[Everyday commands](#everyday-commands) · [From devkit](#from-devkit) · [In an agent session](#in-an-agent-session) ·
[Confirm in the console](#confirm-in-the-console) · [Exit codes](#exit-codes) ·
[What happens offline](#what-happens-offline) · [Where it keeps things](#where-it-keeps-things) ·
[Fix problems](#fix-problems)

## Install

`baton` runs on macOS 14 or later, Windows 11, and Linux with glibc 2.31 or later. Install it as a tool, in an
environment of its own, with pipx, [uv](https://docs.astral.sh/uv/getting-started/installation/), or on macOS
Homebrew.

Each release publishes `firefly-baton-cli-requirements.txt` on its GitHub release: every package the CLI installs,
at the version the release was tested with, and the SHA-256 of each of its files. Install with that file, so your
computer never gets a newer `httpx`, `keyring`, or `platformdirs` than the release was tested with. The commands
are the same in a terminal on macOS and Linux and in PowerShell on Windows 11.

With pipx, which checks every file against the release's hashes and stops at one that differs:

```bash
pipx upgrade-shared
pipx install --pip-args="-c https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/firefly-baton-cli-requirements.txt" firefly-baton-cli
```

The first command updates pipx's own copy of pip. Without it, pipx 1.6 and later update that copy during the
install, with the requirements file, whose hashes stop it before the CLI installs. pipx before 1.6 has no
`upgrade-shared` command and needs only the second line.

With Homebrew on macOS, whose formula pins the same files by their SHA-256:

```bash
brew install fireflysoftwaresolutions/baton/firefly-baton-cli
```

With uv, which takes the release's versions from the file but does not check its hashes:

```bash
uv tool install --constraints https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/firefly-baton-cli-requirements.txt firefly-baton-cli
```

`latest/download` is the newest release. For another one, write its tag instead, such as
`releases/download/v26.12.0/firefly-baton-cli-requirements.txt`: the file pins the CLI's own version too, so the
command installs exactly that release.

uv brings its own Python 3.11 or later; pipx needs one from python.org or your system. The Microsoft Store Python
keeps its files in another folder than the one baton reads, so baton does not work with it. Then check that the
command runs:

```bash
baton --help
```

`baton import devkit` needs the `devkit` extra, and `baton watch` the `watch` extra: write
`"firefly-baton-cli[devkit]"`, `"firefly-baton-cli[watch]"`, or `"firefly-baton-cli[devkit,watch]"` in place of
`firefly-baton-cli`. The requirements file covers both.

| To | pipx | uv | Homebrew |
| --- | --- | --- | --- |
| Upgrade | `pipx upgrade-shared`, then the install command with `--force` after `install` | The install command with `--force` after `install` | `brew upgrade firefly-baton-cli` |
| Remove | `pipx uninstall firefly-baton-cli` | `uv tool uninstall firefly-baton-cli` | `brew uninstall firefly-baton-cli` |

The install command reads the newest release's file, so running it again with `--force` moves to that release;
`uv tool upgrade` keeps the version the file pinned. The hooks that `baton hooks install` writes keep working after
an upgrade: they run the installed `baton` by a path that each of these upgrades keeps.

To check the requirements file before you install with it, download it with the release's `SHA256SUMS`, which the
release workflow signs, and check both (replace `v26.12.0` with the release; on macOS, `shasum -a 256` in place of
`sha256sum`):

```bash
gh release download v26.12.0 --repo fireflysoftwaresolutions/firefly-baton \
  --pattern firefly-baton-cli-requirements.txt --pattern 'SHA256SUMS*'
sha256sum --check --ignore-missing SHA256SUMS
cosign verify-blob --bundle SHA256SUMS.sigstore.json SHA256SUMS \
  --certificate-identity https://github.com/fireflysoftwaresolutions/firefly-baton/.github/workflows/release.yml@refs/tags/v26.12.0 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

Then give the downloaded file's path to `-c` or `--constraints` in place of the address.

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

`baton <command> --help` shows every option with examples. Every command takes `--json` and prints the API's fields,
every read takes `--as-of <position or time>` to read a past moment, and the reads that have a Markdown form take
`--markdown` for a handoff note. `--debug` writes debug lines to stderr with tokens removed.

### Plan and share the work

| Command | What it does |
| --- | --- |
| `baton plan new "EU heat pump brief" --kind plan --file brief.md` | Adds a plan, spec, spike, bug fix, decision record, or doc from a Markdown file. |
| `baton plan revise\|approve\|supersede P-…` | Records a new version with a reason, approves one version (`--version <n>`), or replaces the plan. |
| `baton plan work P-… [--markdown]` | Who does what: every item and step with its responsible, accountable, consulted, and informed. |
| `baton plan distribute P-… --by capability,load [--apply --reason "…"]` | Proposes who takes the unassigned work; `--apply` makes the change. |
| `baton work mine`, `baton work assign <unit> --to <who>` | The work you hold a role on; changes who does what on an item or a step. |
| `baton work take <unit>`, `baton work answer <req_ id> accept\|decline` | Takes work, or asks whoever decides; answers a take request. |
| `baton board [--project\|--plan\|--team\|--mine]`, `baton board move\|limits` | The work board; moves a card; sets work in progress limits. |
| `baton task ls\|show\|add\|start\|edit\|done\|block\|cancel\|reopen\|delegate\|renew\|changelog\|reconcile` | Work items of any type, through their whole lifecycle. |
| `baton run start "…" --steps "sources=1h; draft=2h after sources"` | A progress run with its steps; `baton run show\|note\|add\|end`. |
| `baton step start\|close\|checkpoint\|resume\|reassign\|approve <stp_ id>` | A run's steps; a step closes only with evidence. |
| `baton playbook list\|start` | Pinned procedures: market research, a document, a data analysis, a code change. |

### Know what waits

| Command | What it does |
| --- | --- |
| `baton inbox`, `baton inbox done\|take <inb_ id>` | Handoffs, requests, decisions, mentions, and work your team may take. |
| `baton handoff ls\|show\|accept\|decline\|withdraw` | Answers handoffs; `accept` gives the carried claims new tokens in your live session in the project, or parks them when you have none, and says which; `--session <ses_ id>` names the session, `--park` keeps them for a later one. |
| `baton handoff --to <member> --item … --state "…" --next "…"` | Hands work and claims to a teammate, or to `next-session`. |
| `baton standup`, `baton report`, `baton overview`, `baton presence` | What happened since a time, a project's report, every project, and who works on what now. |
| `baton lesson add\|recur\|recall\|supersede\|retire\|merge` | Lessons from mistakes, recalled when work matches their anchors. |
| `baton log "Interviewed 3 installers"` | A session line written by hand. |

### Claim a part of the work

| Command | What it does |
| --- | --- |
| `baton claim 'chapters/2/**' --reason "pricing chapter"` | Claims parts of the work; `--mode shared`, `--wait` to queue. |
| `baton who <path>`, `baton check <paths>` | Who holds a part, or checks parts without claiming. Exits 3 when someone else holds one. |
| `baton claim … --source <src_ id or address>` | Names the source when baton cannot tell it from the repository's remote. |
| `baton renew <claim>`, `baton release <claim>` | Renews or releases a claim with its current fencing token. |
| `baton session start\|end\|ls`, `baton status`, `baton whoami` | Your sessions, this device's state and your live claims, and who this device acts as. |

### Projects, sources, teams, and you

| Command | What it does |
| --- | --- |
| `baton source bind <address> --kind documents\|folder\|dataset\|corpus\|uri\|git` | Binds a source to a project (maintainers); `baton source ls\|unbind`. |
| `baton corpus add <corpus> <uri> --title "…"` | Adds an entry to a research corpus; baton records when you retrieved it and fetches nothing. |
| `baton note show\|set`, `baton initiative …` | A project's handoff note, section by section; programmes across projects. |
| `baton project create\|set\|archive\|overview`, `baton milestone add\|set\|close\|ls` | Projects and their milestones. |
| `baton team ls\|show`, `baton team create\|set\|add\|remove` | Teams; changing them needs `baton login --admin`. |
| `baton me capacity <n>`, `baton me away add <from> <to>` | Your capacity, capabilities, and away periods. |
| `baton agent set --capabilities research,writing` | Your agents' capabilities, surfaces, and label. |
| `baton org surface claude-connectors on --reason "…"` | Switches a surface family on or off (admins), with the reason the journal keeps. |

### The ledger

| Command | What it does |
| --- | --- |
| `baton finding record --statement "…" --cite <uri> --quote "…"` | Records a finding with the sources it cites. |
| `baton citation check <res_ id>` | Fetches each cited page from this device, compares the quote, and records a fact check. |
| `baton journal verify [--file <export>]`, `baton export -o <file>` | Verifies a journal chain on the server, or an export offline; exports a chain. |
| `baton verify state` | Checks that what baton reports agrees with its journal. |
| `baton schema get\|validate`, `baton trace <node>` | Registry documents; the trace graph from a file, commit, item, or plan. |
| `baton import devkit ~/Development/.handoff [--dry-run]` | Imports a devkit handoff repository; see [From devkit](#from-devkit). |
| `baton doctor`, `baton replay` | Checks this device's setup; sends the events buffered during an outage. |

## From devkit

`baton import devkit <path>` reads a devkit handoff repository, shows what it holds and how each `user@machine`
identity maps, asks before it writes (`--yes` skips the question), and reports what baton created, updated, and
skipped. `--dry-run` asks the server what it would do and writes nothing; running it again imports only what
changed. `--map ana@ana-mbp=me:ana-mbp` names the member (`me`, an email or an `mbr_` id) and, after the colon, the
device; an identity you do not map becomes a placeholder member that an administrator can merge later. It needs the devkit
importer, the CLI's optional `devkit` part: `uv tool install 'firefly-baton-cli[devkit]'`. When the server fails part
way, the command exits 5 and says how many batches it sent; run the same command again and it resumes the same import.

| devkit | baton |
| --- | --- |
| `dev task add\|start\|done\|block\|cancel\|reopen\|delegate\|reconcile` | `baton task add\|start\|done\|block\|cancel\|reopen\|delegate\|reconcile` |
| `dev plan new\|revise\|approve` | `baton plan new\|revise\|approve --version <n>` |
| `dev progress start\|step\|note\|done`, `dev progress assign` | `baton run start\|note\|end`, `baton step close`, `baton work assign <stp_ id>` |
| `dev lesson add\|recur\|supersede\|retire` | `baton lesson add\|recur\|supersede\|retire` |
| `dev handoff --log "…"`, `dev note set` | `baton log "…"`, `baton note set` |
| `dev standup`, `dev report`, `dev overview`, `dev team` | `baton standup`, `baton report`, `baton overview`, `baton presence` and `baton team show` |
| `dev session claim`, `dev session tell` | `baton claim`, `baton handoff` |

## In an agent session

Inside an agent session (`BATON_SESSION` names it), the CLI sends that session's token, so baton applies an agent's
rules to what the agent runs. A change to another person's work then answers that only a person may make it, and
the CLI prints the console page and the command the person runs in their own terminal. Project, milestone, team,
capacity, away and organization commands refuse to run inside an agent session at all. Assignments, take requests,
distributions, board moves and lock renewals are never buffered: while baton is unreachable they print
`baton is unreachable; nothing changed.` and exit 5.

## Confirm in the console

An agent with a shell can run the CLI with your device token, so a change only a person may make (another person's
work, a plan's work or settings, a distribution, a take answer, a project, a milestone, a board limit, your capacity,
capabilities or away periods) waits for you. The command prints
`Confirm in the console: https://<server>/confirm/pcf_… (expires 14:05)` and opens that page in your browser; there
you see the device, the time and what the change does, and approve or decline it. On approval the command sends the
same request again and prints its answer as usual. A decline, or no answer before the time shown, changes nothing and
exits 2; Ctrl-C declines it and exits 130. `--no-browser` prints the page without opening it, and the administrator token of
`baton login --admin` needs no confirmation.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Done |
| 2 | Refused or invalid: a bad argument, not signed in, a problem the server reported, a document that fails its schema, or an operation the server does not serve yet |
| 3 | Conflict: someone else holds a part, the journal or the state does not verify, a citation changed or is gone, a plan's body differs from its record, or an import completed with chain breaks or refused records |
| 4 | Not found |
| 5 | baton is unreachable or failed on its side; hooks work uncoordinated (fail open). Run the command again. |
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
| `baton: command not found`, or in PowerShell `baton is not recognized` | The tool folder is not on your `PATH` yet: run `uv tool update-shell` (or `pipx ensurepath`), then open a new terminal. |
| `not signed in` | `baton login --url https://<your server>` |
| `is not a server you logged in to` | `BATON_URL` names another server: sign in to it with `baton login --url …`, or unset `BATON_URL`. |
| The hooks do not run | `baton doctor`: it reports missing, turned off (`disableAllHooks`), or moved hooks; run `baton hooks install` again. In Codex, trust the hooks with `/hooks`. |
| `git pre-commit … overridden` | A repository set `hook.baton-pre-commit.command`: remove it with `git config --unset hook.baton-pre-commit.command`. |
| Events wait in the buffer | `baton replay` once the server answers; `baton status` shows how many. |
| `kernel keyring: tokens are cleared at reboot` | Expected on Linux without a Secret Service: sign in again after a reboot. |
| `this needs an admin token` | Team membership and organization surfaces need one: `baton login --admin` (it lasts one hour), then repeat the command. |
| `only a person may change this` | You ran it inside an agent session: open the console page it names, or run the command it prints in your own terminal. |
| `no run you can see holds stp_…` | Name the step's run: `--run <run_ id>`, or write the step as `run_…/stp_…`. |
| `needs the devkit importer` | `uv tool install 'firefly-baton-cli[devkit]'`, then run `baton import devkit` again. |
| `name the source with --source` | The project has more than one source and baton cannot tell which one the paths belong to: add `--source` with the `src_` id or the address `baton source ls` prints. |
| `does not serve GET /v1/…` | The server is older than this CLI, or that part of baton is not built yet: ask your baton administrator which version runs. |
| `the server failed on this request (500, request req-…)` | Run the command again; an import resumes where it stopped. If it fails again, give your baton administrator the request id. |
| `nothing was imported: … add --yes` | The import asks before it writes: run it in a terminal, or add `--yes` after a `--dry-run`. |
| `Declined in the console; nothing changed.` | You, or someone signed in as you, declined it: run the command again and approve it on the page it prints. |
| `Not confirmed in time; nothing changed.` | The confirmation lasts 5 minutes: run the command again and approve it sooner. |
| `baton repeated a page cursor` | The server sent the same page twice; the command stopped instead of reading forever. Run it again, and report it if it repeats. |
| A heartbeat stopped | The session's claims expire when it is idle; the next hook of the session starts a new session if the server ended it. |

## See also

[Hook contract](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/hooks.md) ·
[Packaging for agent hosts](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/packaging.md) ·
[Client platforms (ADR 0022)](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/adr/0022-client-platforms.md) ·
[The Python SDK](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/packages/sdk/README.md)
