# `firefly-baton-cli`

`firefly-baton-cli` installs the `baton` command. It signs a device in, runs baton commands, answers the hooks
of Claude Code and Codex, installs the git hooks that check claims before a commit or a push, keeps a session's
heartbeat in the background, and buffers events while the server cannot be reached.

## Requirements

- Python 3.11 or later, on macOS 14 or later, Windows 11 and Linux (glibc 2.31 or later).
- The OS credential store through `keyring`: macOS Keychain, Windows Credential Manager, or the Linux Secret
  Service. Tokens are never written to a plain file.

## See also

[Hook contract](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/hooks.md) ·
[Client platforms (ADR 0022)](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/adr/0022-client-platforms.md) ·
[Repository layout](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/architecture/layout.md)
