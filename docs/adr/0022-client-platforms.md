# ADR 0022: Client platforms macOS, Windows and Linux

- **Status:** Accepted, amended by 0039 and 0054
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus); DevEx engineer (Kid) and Release engineer (Link) consulted
- **Applies:** R39 (spec v5, D33), D34; settles OQ-37 and, with the Release engineer, OQ-38
- **Research:** `2026-12-21-research-windows.md` v2 (Technical researcher, Roland)

## Context

The CLI, the SDK, the Claude Code and Codex adapters and plugins, and the git hooks run on macOS 14 or later, Windows
11 and Linux (glibc 2.31 or later), including the desktop apps that host the agents (R39.1); the server runs only in
Linux containers (R39.8). Windows hook payloads carry absolute paths with backslashes and a drive letter whose case
depends on the launch surface, and Claude Code may fire PreToolUse twice for one `tool_use_id`. Claude Code runs hook
commands through Git Bash or PowerShell depending on the machine, while it also accepts an exec form with no shell;
Codex always runs hooks through a shell (PowerShell, cmd or bash). Git for Windows drops shebang arguments. Python
decodes pipes with the ANSI code page until 3.15. Machine ids (`MachineGuid`, `IOPlatformUUID`) are readable by any
process and shared by cloned machines. GitHub-hosted macOS and Windows runners have no Linux containers.

## Decision

1. **Wire paths are POSIX and NFC.** The client applies, in order: the repository root from
   `git rev-parse --show-toplevel`; the hook's absolute path with `\` replaced by `/`, a `\\?\` prefix dropped and
   the drive letter upper-cased; the root prefix compared case-insensitively on Windows and on case-insensitive
   volumes, with one retry after `os.path.realpath` of both sides (symbolic links, 8.3 short names); the relative
   key without `.` segments; NFC. A path outside the root (another drive included) is not sent (R39.2). The server
   validates again ([claims.md](../architecture/claims.md#paths-on-every-platform)) and compares `casefold(NFC(key))`
   unless the project sets `path_case: sensitive` (R39.3).
2. **Windows-impossible names are accepted by the server.** A segment that is a reserved device name (`aux.c`), ends
   with a space or a period, or contains `< > : " | ? *` cannot exist on Windows, but it exists in real
   repositories that Linux and macOS teams use; refusing it would make those files unclaimable. Windows clients
   never produce such paths, and git's `core.protectNTFS` already protects Windows checkouts.
3. **Content hash** in post-tool records and file results is the git blob hash of the file as git would store it
   (`git hash-object --path=<key> <file>`, after `core.autocrlf` and clean filters), so the same content has the same
   hash on every platform (R39.4, OQ-37).
4. **Hook commands.** Claude Code entries use the exec form with no shell:
   `{"type": "command", "command": "baton", "args": ["hook", "claude-code", "<event>"], "timeout": 5, "onFailure": "continue"}`
   (`onFailure` set explicitly; `"block"` only in fail-closed projects' managed settings), never
   `${CLAUDE_PLUGIN_ROOT}` or shell syntax. Codex entries are `command = commandWindows = "baton hook codex <event>"`:
   no quotes, `$`, `%` or paths, so PowerShell, cmd and bash parse it the same way. The hook reads stdin as bytes
   (`sys.stdin.buffer`), decodes UTF-8, and writes ASCII-only JSON (non-ASCII escaped). PreToolUse events are
   deduplicated by `tool_use_id` for 60 seconds per session.
5. **Git hooks.** With git 2.54 or later, config-defined hooks (`hook.baton-<event>.command = baton git-hook <event>`
   with `hook.baton-<event>.event = <event>`), installed once per device in the global configuration (or per
   repository with `--repo`); they run next to husky, the pre-commit framework or `core.hooksPath` hooks without
   chaining, and need no executable bit or LF file. Older git gets an extensionless LF `#!/bin/sh` shim
   (`exec baton git-hook <event> "$@"`) chained after existing hooks (R13.9). An unbound repository makes the hook
   exit at once (R2.4).
6. **Credentials** through `keyring` (25.7 or later): macOS Keychain, Windows Credential Manager with
   persistence set to local machine (the default roams the token to the user's other computers), Linux Secret
   Service; on Linux without a Secret Service (SSH, servers, WSL without a desktop) the user's kernel keyring, which
   a reboot clears (D34). CI and cloud runners pass a token in `BATON_TOKEN`. Never a plain file (R14.5). Tokens stay
   under 1,280 characters (they are about 60).
7. **Device identity** is a random 128-bit installation id generated at the first login and kept in the credential
   store; the device record keeps its SHA-256, so a re-login on the same installation reuses the device (UC-1 3a).
   Machine ids are never read.
8. **Data directories** through `platformdirs` user (not roaming) directories: macOS
   `~/Library/Application Support/firefly-baton`, Windows `%LOCALAPPDATA%\firefly-baton`, Linux
   `$XDG_STATE_HOME/firefly-baton`, user-only permissions; the outage buffer and the session cache live there.
   Paths with spaces or non-ASCII letters (`C:\Users\Ana María\`) work (R39.6). uv-managed or python.org Python is
   required (the Microsoft Store Python virtualizes `AppData`).
9. **Repository identity** is the project and the normalized remote, never an absolute path (one repository can be
   `C:\src\repo`, `/mnt/c/src/repo` and `\\wsl.localhost\Ubuntu\home\u\repo`).
10. **Distribution:** replaced by [ADR 0054](0054-clients-ship-from-the-github-release-never-an-index.md): the
    clients ship from the GitHub release, never from a package index, and the CLI installs with the release's install
    scripts on all three systems, plus a Homebrew tap. winget, Scoop and frozen binaries wait.
11. **Background heartbeat** started detached (`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` on Windows, a new
    session elsewhere), watching the host process by id; Codex kills a hook's process tree on timeout, so the
    heartbeat is started through a process that leaves the hook's job object (`CREATE_BREAKAWAY_FROM_JOB`, falling
    back to the call-based liveness of connectors when breakaway is refused, which `baton doctor` reports).
12. **CI (OQ-38).** Client suites and the R39 end-to-end criteria run on Linux, Windows and macOS runners against a
    **real server started from source in the same job** (`uv run baton-server`) with PostgreSQL 17 installed on the
    runner by a SHA-pinned setup action; the production container image and Testcontainers run on Linux only.
    Windows and macOS run on every pull request for the client suites and nightly for the full end-to-end subset.
    The server code therefore stays portable: no hard dependency on uvloop or Linux-only system calls (enforced by
    running its unit suite on all three in CI). Running from source in CI is a test harness, not a supported server
    platform (R39.8 stands).

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| Accept backslashes on the wire and normalize on the server | Lenient, but every consumer of paths must know Windows rules | Rejected: one normal form at the edge |
| Refuse Windows-impossible segments on the server (research rule 5) | Protects Windows teammates from unclaimable files, but makes real Linux files such as `aux.c` unclaimable | Rejected |
| Shell-form Claude Code hooks | One command string, but every Windows failure found was a shell or quoting failure | Rejected: exec form |
| Machine ids as device identity | Stable, but readable by any process and shared by clones | Rejected |
| An owner-only token file behind an organization policy where no keychain exists | Works without a kernel keyring, but contradicts R14.5; the Security engineer reviews | Rejected for v1 (D34 stands) |
| CI: a Linux job that serves macOS and Windows jobs over a tunnel | One server build, but cross-job networking and secrets | Rejected |
| CI: a shared long-lived test server | No per-job setup, but shared state across runs and an always-on service | Rejected |
| CI: self-hosted runners with Docker | Containers everywhere, but runner maintenance | Later, if the native harness proves flaky |

## Consequences

- Windows host fixtures (seven Windows payloads from public issues in the research note) are recorded in the hook
  fixture tree; a Windows CI job replays them and measures hook latency first ([hooks.md](../../contracts/hooks.md#fixtures-and-tests)).
- macOS runner minutes cost about ten times Linux minutes; the nightly split keeps the bill bounded.

> **Amended by [ADR 0039](0039-baton-watch-companion.md)** (2026-12-21): `baton watch` runs on macOS, Windows and Linux as a per-user agent.
>
> **Amended by [ADR 0054](0054-clients-ship-from-the-github-release-never-an-index.md)** (2026-12-24): decision 10, distribution from the GitHub release instead of PyPI.
