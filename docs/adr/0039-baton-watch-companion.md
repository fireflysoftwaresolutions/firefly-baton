# ADR 0039: The `baton watch` companion for folders that are not git

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the developer (design v7, R47) and the tech lead (Morpheus), D74, D76; designed by the Software
  architect (The Architect); DevEx engineer (Kid) builds it; Backend engineer (Tank) informed; the Security engineer
  (The Keymaker) reviews the threats below
- **Applies:** R47, D76, OQ-55, OQ-56; research note recommendation 9 and the watcher spike (macOS 27.0.1, Python 3.13)
- **Amends:** [ADR 0008](0008-integration-surfaces-and-fail-open.md) (a new observed integration and trust level),
  [ADR 0019](0019-packaging-for-agent-hosts.md) (the CLI's `watch` extra), [ADR 0022](0022-client-platforms.md)
  (per-user agents on three platforms)

## Context

Work outside git (local folders, folders synced from SharePoint, OneDrive or Google Drive, Cowork's trusted
folders) must be coordinated too (R47): record the edits of people and agents with the same attribution, check
claims, warn on conflicts, and fail open like the hooks. No file system notification API gives the writing process
without entitlements or administrator rights (OQ-55), Office scripts that agents run through Bash rewrite files that
path hooks cannot see, and every OS drops events under load.

Forces:

- **Requirements:** macOS, Windows and Linux under the member's account with the device's token (R47.1); save,
  create, rename and delete with path, content hash, time, member and device, source observed; an agent session only
  with its own report or a covering claim (R47.2, D76); within 10 seconds a desktop notification naming the holder,
  a recorded conflict, and the holder told; never claim, block or revert (R47.3); fail open with the outage buffer
  (R47.4, NFR-9); ignore temporary and lock files and exempt paths, record a sync client's conflicted copy as a new
  file (R47.5).
- **Research findings:** watchfiles 1.3.0 (MIT, abi3 wheels on all three systems, Rust `notify` 8.2 underneath,
  debounce 1.6 s) idles at 0.037 s CPU in 30 s for 2,000 files; macOS reported a false delete in the spike; inotify is
  per directory and counted against `fs.inotify.max_user_watches`; polling on network shares costs about ten times the
  CPU; cloud placeholders must never be hydrated.
- **Constraints:** the CLI stays Python 3.11+ with a fast hook start (rule 6 of layout.md); no administrator rights.

## Decision

1. **Where it lives.** `baton_cli.watch` in the CLI package, behind the optional extra `firefly-baton-cli[watch]`
   that adds `watchfiles==1.3.0`; the hook start path never imports it. `baton watch add <source> <local path>` maps a
   folder source on this device (the local root stays on the device, never sent); `baton watch install` registers a
   per-user agent (a macOS LaunchAgent with `ProcessType` `Background`, a Windows scheduled task at logon, a Linux
   `systemd --user` unit); `baton watch status` and `baton doctor` report it.
2. **Events are hints, confirmed.** watchfiles behind a small adapter (watchdog as the fallback choice) delivers
   batches; each path is confirmed with `lstat` (symbolic links are never followed), cloud attributes are read, and
   placeholders are skipped (Windows `RECALL_ON_DATA_ACCESS` or `RECALL_ON_OPEN`, macOS dataless files): a
   placeholder's change is recorded by metadata only. Only a changed size, modification time or inode triggers a
   streamed SHA-256 (the git blob form, ADR 0022); files over 2 GiB record "too large" with their size; files under
   64 bytes record their size without a hash (pending the Security engineer's review). "Deleted" is recorded only
   after a `stat` fails. A `scandir` sweep every 5 minutes and after wake from sleep reconciles lost events.
3. **Attribution by evidence (D76).** Each observation records the signal used: `agent_report` (a live session of
   this member on this device reported the edit through a hook or MCP within 10 seconds), `agent_claim` (such a
   session holds a claim covering the path), `office_lock` (an Office `~$` or LibreOffice `.~lock` file appeared next
   to it on this device: a person or an agent driving the app), `sync_client` (only extended attributes or the change
   time moved, or the file was a placeholder), or `unattributed` ("person or unattributed process on" and the device name).
   Only the first two name a session.
4. **The wire.** `POST /v1/watch/events` with the device token: batches of observations with `client_seq`, the
   folder source id and the relative path in wire form (claims.md), idempotent by device and `client_seq`. The answer
   lists the conflicts it found (another holder's exclusive or shared claim covering the path or a part of the
   document it maps to, R43.5), each with the holder's sanitized name and the claim, so the companion shows the
   desktop notification within 10 seconds of the save (R47.3). baton records `watch.observed` and
   `claim.conflict_observed` entries with trust `device_watch` and tells the holder in their next answer and inbox.
5. **Ignored files.** Editor temporary and lock files (`~$*`, `.~lock.*#`, `*.tmp`, `*.swp`, `.DS_Store`,
   `desktop.ini`, `Thumbs.db`, `*.partial`, `*.crdownload`) and the project's exempt paths are not recorded, except
   that a lock file's appearance is evidence for decision 3; a sync client's conflicted copy (`report (1).docx`,
   `report-DESKTOP-ABC.docx`) is recorded as a new file.
6. **Fail open.** When baton is unreachable the companion says "working uncoordinated" once, buffers observations in
   the device's outage buffer (NFR-9) and replays them in order when baton answers; it never blocks or delays a save.
7. **The Linux watch limit (OQ-56).** Supported: folders of up to 50,000 directories and 500,000 files per device.
   On Linux, before watching, the companion counts the directories and reads `/proc/sys/fs/inotify/max_user_watches`
   and the watches in use; when the folder needs more than 80% of what is free it watches that folder by the 5-minute
   sweep only (`watching by polling`), and `baton doctor` names the limit, the count and the command an administrator
   runs (`sysctl fs.inotify.max_user_watches=524288`, persisted in `/etc/sysctl.d/`). Network shares (NFS, SMB) are
   always watched by the sweep.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. watchfiles behind an adapter, hint-then-confirm, sweep, attribution by evidence, a per-user agent (chosen) | Portable, low idle cost, no administrator rights; attribution is evidence, not certainty | **Chosen** |
| B. watchdog | Pure Python on more back ends, but higher idle cost and the same unreliable event types | Fallback only |
| C. Process attribution through Endpoint Security, ETW or fanotify | Names the process, but needs entitlements or administrator rights on each OS | Rejected (OQ-55) |
| D. Provider change notifications (Graph subscriptions, Drive `changes.watch`) | Knows remote editors, but needs provider OAuth scopes and a scheduler; out of v1's "addressed by URI" scope | After v1 (ADR 0031) |
| E. A system service | Runs without the member signed in, but needs administrator rights and holds no member token | Rejected |

## Threats

Pending the Security engineer's review.

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| `postWatchEvents` | Spoofing: forged observations for another member's folder | Device token only, the member's own folder sources, trust `device_watch`, observations never grant or deny |
| Local hashing | Information disclosure: hashes of tiny files guessed | No hash under 64 bytes; paths and hashes only, never contents |
| Symbolic links and placeholders | Hashing files outside the folder; pulling cloud files to the device | `lstat` only, never followed; placeholders never opened |
| Desktop notifications | Spoofing or injection through a holder's name or reason | Names through `sanitize_inline()`, fixed templates, no reason text |
| The device token | Theft from the companion's process | OS keychain as for the CLI (R14.5); revocation stops it within 5 seconds |

## Consequences

- A new trust level `device_watch` (observed for the file, reported for the actor) and journal entries
  `watch.observed` and `claim.conflict_observed` (events.md).
- The companion's CI runs on macOS, Windows and Linux runners (ADR 0022); a spike inside a File Provider folder
  and on Windows is the DevEx engineer's first task, because the research note could not verify either.
- Members see watched edits in the trace with the signal that attributed them.
