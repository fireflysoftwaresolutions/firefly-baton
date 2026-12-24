# Install the clients on macOS, Windows, and Linux

This guide gets the `baton` command, and with it the hooks for Claude Code, Codex, and git, onto a computer, so that
you and your agents on that computer work with baton. Chat apps need nothing installed: see
[Connect Claude](../connect-claude.md) and [Connect ChatGPT](../connect-chatgpt.md).

## Before you begin

- Your organization's baton address, such as `https://baton.example.org`, and an account you can sign in to the
  console with.
- macOS, Windows 11, or Linux, and [uv](https://docs.astral.sh/uv/getting-started/installation/) or pipx.

## 1. Install the command

Install it with the release's requirements file, which pins every package the CLI installs to the version the
release was tested with and lists the SHA-256 of each file. With pipx, which checks every file against those hashes
and stops at one that differs:

```bash
pipx upgrade-shared
pipx install --pip-args="-c https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/firefly-baton-cli-requirements.txt" firefly-baton-cli
```

The first command updates pipx's own copy of pip. Without it, pipx 1.6 and later update that copy during the
install, with the requirements file, whose hashes stop it before the CLI installs. pipx before 1.6 has no
`upgrade-shared` command and needs only the second line.

With uv, which takes the versions from the file but does not check its hashes:

```bash
uv tool install --constraints https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/firefly-baton-cli-requirements.txt firefly-baton-cli
```

The commands are the same in PowerShell on Windows 11. On macOS, `brew install fireflysoftwaresolutions/baton/firefly-baton-cli`
installs the same files, each pinned by its SHA-256. The `devkit` and `watch` extras, an older release, how to check
the requirements file, and how to upgrade or remove the command are in
[the CLI's install guide](../../packages/cli/README.md#install).

The CLI, the SDK, and the protocol package come from PyPI, each file with an attestation of the release that built
it.

## 2. Sign the computer in

```bash
baton login --url https://baton.example.org
```

The command prints a code and opens the console's **Sign in a device** page. Compare the code, and approve the
device. The device's token goes to the computer's credential store: the Keychain on macOS, the Credential Manager on
Windows, and the Secret Service or the kernel keyring on Linux. Check who you are now:

```bash
baton whoami
```

It answers with your name, your organization, and the device, such as
`Lea Park in Acme (device token, device lea-laptop) at https://baton.example.org`.

## 3. Install the hooks for your agents

```bash
baton hooks install --claude-code
baton hooks install --codex
baton hooks install --git
```

Install only the hooks of the hosts you use. Then check the whole setup; each line says what is fine and what to
fix:

```bash
baton doctor
```

## Next steps

- Connect Claude Code's or Codex's MCP server: [Connect Claude](../connect-claude.md#connect-claude-code),
  [Connect ChatGPT and Codex](../connect-chatgpt.md#connect-codex).
- Learn the everyday commands: [Work together](../work-together.md) and the [command reference](../cli.md).

## See also

[Getting started](../getting-started.md) · [CLI package](../../packages/cli/README.md) ·
[Sessions, devices, and hosts](../concepts/sessions-devices-and-hosts.md)
