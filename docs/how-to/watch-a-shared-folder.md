# Watch a shared folder

This guide shows a person how to have baton record the edits they save in a folder that is not git, such as a
SharePoint, OneDrive, or Google Drive folder synced to their computer, and warn them when a file they save is
someone else's claim. The `baton watch` companion records and warns; it never blocks, changes, or reverts a file.

## Before you begin

- The `baton` command with its `watch` extra: install `"firefly-baton-cli[watch]"` in place of `firefly-baton-cli`,
  as [Getting started](../getting-started.md#install-the-baton-command-on-your-teams-machines) shows. The Homebrew
  formula includes it.
- A signed-in device: `baton login --url https://<your baton>`.
- A folder source of your project for the shared folder. A maintainer adds it under **Project settings**, then
  **Sources**, or with `baton source bind --kind folder`. `baton source ls --project <key>` lists the project's
  sources.

## 1. Map the folder on this device

Name the folder source and the folder on this computer that holds it:

```bash
baton watch add "Marketing share" ~/OneDrive/Marketing --project acme/market-study
```

On Windows, quote a path with spaces:

```powershell
baton watch add "Marketing share" "D:\Shared\Market study" --project acme/market-study
```

The folder's place stays on this device; baton receives only paths relative to the source.

## 2. Run the watcher at every sign-in

```bash
baton watch install
```

It registers the watcher for your user, without administrator rights: a LaunchAgent on macOS, a task at your logon
on Windows, and a systemd user unit on Linux. To watch only while a terminal is open, run `baton watch run` instead,
and stop it with Ctrl-C.

## 3. Check that it watches

```bash
baton watch status
```

It lists each watched folder, how it is watched (natively, or by a sweep every 5 minutes, and why), the last batch
it sent, the records that wait in the outage buffer, and the agent. With no folder mapped, it says
`No folder is watched on this device: baton watch add <source> <folder> maps one.`

## What happens when you save

- **baton records the save:** the file's path in the source, its hash, the time, you, and your device. It records
  creates, renames, and deletes too, never a file's contents.
- **It warns you within 10 seconds** with a desktop notification when the file, or the part of the document it maps
  to, is someone else's claim. The holder is told as well, and the conflict is recorded.
- **It says who saved when it can tell:** your agent's session, when that session reported the edit or holds a claim
  on the file; or a person or an unattributed process on your device.
- **It leaves editor and sync files out**, such as `~$report.docx`, `*.tmp`, `.DS_Store`, and `Thumbs.db`. A sync
  client's conflicted copy, such as `report (1).docx`, is recorded as a new file. Files that the sync client keeps
  online only are never downloaded: their changes are recorded from their metadata.
- **It keeps working while baton is away:** it says `working uncoordinated` once, keeps the records in the device's
  outage buffer, and sends them in order when baton answers; see [Recover after an outage](recover-after-an-outage.md).

## Stop watching

```bash
baton watch remove "Marketing share"
baton watch uninstall
```

`remove` stops watching one folder source on this device; `uninstall` stops the watcher and removes what
`baton watch install` registered.

## If something does not work

| What you see | What to do |
| --- | --- |
| On Linux, `baton doctor` says a folder is watched by a sweep every 5 minutes because its directories need more of the free inotify watches | Changes are still recorded, by the sweep. An administrator raises the limit with `sysctl fs.inotify.max_user_watches=524288`, kept in `/etc/sysctl.d/` |
| A folder on a network share (SMB, NFS, and the like) is watched by the sweep | Expected: network shares are always swept every 5 minutes |
| The watcher stopped and does not start again | Another `baton watch` already runs on this device, or the `watch` extra is missing. Stop the other one or install the extra, then run `baton watch install` again |
| A drive or a share is away | Nothing is recorded for that folder until it is back. If you replaced the folder for good, run `baton watch remove`, then `baton watch add` |

The watcher's log is `watch/agent.log` in baton's data folder on macOS and Windows; on Linux,
`journalctl --user -u baton-watch` shows it.

## See also

[Claims](../concepts/claims.md) · [Command reference: baton watch](../cli.md#baton-watch) ·
[Work together](../work-together.md) ·
[ADR 0039: the baton watch companion](../adr/0039-baton-watch-companion.md)
