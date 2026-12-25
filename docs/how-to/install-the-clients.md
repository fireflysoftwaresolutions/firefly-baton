# Install the clients on macOS, Windows, and Linux

This guide gets the `baton` command, and with it the hooks for Claude Code, Codex, and git, onto a computer, so that
you and your agents on that computer work with baton. It also shows how to upgrade the command, where it lives, and
how to remove it. Chat apps need nothing installed: see [Connect Claude](../connect-claude.md) and
[Connect ChatGPT](../connect-chatgpt.md).

baton is on no package index. Each release's install script installs the command from the files of baton's GitHub
release and checks every file by its SHA-256 hash.

## Before you begin

- Your organization's baton address, such as `https://baton.example.org`, and an account you can sign in to the
  console with.
- An x86_64 or arm64 computer with macOS 14 or later, Windows 11, or Linux with glibc 2.31 or later.
- Access to `github.com`, `release-assets.githubusercontent.com`, `pypi.org`, and `files.pythonhosted.org`, or to
  your organization's PyPI mirror instead of the last two (see [Settings](#settings)).

You need no Python and no uv of your own: the script brings both.

## 1. Install the command

On macOS or Linux, in a terminal:

```bash
curl --proto '=https' --tlsv1.2 -fsSL https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | sh
```

On Windows 11, in PowerShell:

```powershell
irm https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.ps1 | iex
```

The script installs the newest release and ends by printing its version, the path of the `baton` command, and
`baton doctor` as the next command to run. When the command's folder was not on your `PATH`, the script adds it to
your shell's profile (on Windows, to your user `Path`): open a new terminal before you run `baton`.

To check which release the command runs, before you sign in:

```bash
baton --version
```

It prints `baton` and the installed version, such as `baton 26.12.0`.

Every install holds the whole command, the devkit importer behind `baton import devkit` and the folder watcher
behind `baton watch` included.

To install a given release instead of the newest one, replace `releases/latest/download/` in the address with
`releases/download/` and the release's tag, as in `releases/download/v26.12.0/install.sh`.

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

Its first line, `installed by`, says how the `baton` command was installed. After the install script on a Mac, it
reads:

```text
ok    installed by: the GitHub release, baton 26.12.0 in /Users/lea/.local/share/firefly-baton/cli/26.12.0: upgrade with curl --proto '=https' --tlsv1.2 -fsSL https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | sh
```

[What `baton doctor` says about the install](#what-baton-doctor-says-about-the-install) lists every form of that
line.

## What `baton doctor` says about the install

The `installed by` line reads where the installed `firefly-baton-cli` package came from, and where the packages it
installs with it came from: `firefly-baton-sdk`, `firefly-baton-protocol`, and `firefly-baton-devkit-import` when it
is there. Each one must be its own wheel of the installed release. In the lines below, `VERSION` is the installed
release, `FOLDER` is where it is installed, and `PASTE` is the install command of step 1 for your system: the
`curl … | sh` command on macOS and Linux, the `irm … | iex` command on Windows.

| What `baton doctor` prints | How the command was installed | What to do |
| --- | --- | --- |
| `ok    installed by: the GitHub release, baton VERSION in FOLDER: upgrade with PASTE` | The install script, from the files of baton's GitHub release | Nothing. To upgrade, run `PASTE` |
| `ok    installed by: Homebrew, baton VERSION from the GitHub release: upgrade with brew upgrade firefly-baton-cli` | A Homebrew formula, from the files of baton's GitHub release, which Homebrew downloads and installs from its own folder | Nothing. To upgrade, run `brew upgrade firefly-baton-cli` |
| `ok    installed by: a development checkout (editable): FOLDER` | A clone of the repository, with `uv sync`, as in [Getting started](../getting-started.md) | Nothing. To update, pull and run `uv sync` again |
| `FAIL  installed by: baton was installed from a package index, where anyone can publish its name: remove it with REMOVAL, then install it with PASTE` | By name from a package index, with pip, pipx, or `uv tool install` | Run the removal command, then `PASTE` |
| `FAIL  installed by: baton was installed from URL, which is not its wheel on baton's GitHub release: remove it with REMOVAL, then install it with PASTE` | From a file that is not the CLI's wheel of the installed release on GitHub, such as a local build or another release's wheel | Run the removal command, then `PASTE` |
| `FAIL  installed by: firefly-baton-sdk was installed from a package index, where anyone can publish its name: remove it with REMOVAL, then install baton with PASTE` | A package the CLI installs with it came by name from an index, or from a file that is not its own wheel of the release; the line names that package | Run the removal command, then `PASTE` |
| `warn  installed by: no installed metadata of firefly-baton-cli: it runs from files` | Not installed as a package at all | Install it with `PASTE` |

`REMOVAL` is the command that removes that install, chosen by where it is installed:
`uv tool uninstall firefly-baton-cli` for `uv tool`, `pipx uninstall firefly-baton-cli` for pipx, the install
script's own uninstall for a folder the script installed, and `pip uninstall` with the package's name otherwise. A
`FAIL` line makes `baton doctor` end with exit code 2.

For a folder the install script installed, such as one it installed from a copy of the release instead of baton's
GitHub release, both commands name that folder with `BATON_INSTALL_DIR`: the script's uninstall
([Remove the command](#remove-the-command)) removes it, and the install command puts the release back in it. Running
the install command alone changes nothing while the same version is installed, and the folder has no `pip`. The
uninstall removes baton's hooks too, so install them again afterwards
([3. Install the hooks for your agents](#3-install-the-hooks-for-your-agents)).

## Upgrade to the next release

Run the install command of step 1 again. The script installs the new release beside the one you have, checks that
it runs, and only then switches the `baton` command to it. When the newest release is already installed, it says so
and changes nothing.

The hooks keep working through an upgrade: they run `baton` by a path that every upgrade keeps, so no hook
changes. The `installed by` line of `baton doctor` prints the upgrade command for the way the command was installed
([What `baton doctor` says about the install](#what-baton-doctor-says-about-the-install)).

## What the install script checks

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/diagrams/client-install-chain-dark.svg">
  <img src="../images/diagrams/client-install-chain-light.svg" alt="The paste command fetches the release's install script, which checks the pinned uv and the release's requirements file by SHA-256, then installs baton's four wheels from the release and third-party wheels from PyPI, every file by hash; no index is asked for baton's names." width="100%">
</picture>

Each release writes its own `install.sh` and `install.ps1`, with that release's version and the hashes it checks
written into them:

- **uv 0.13.7**, the installer it runs, which it downloads from uv's own GitHub release and checks against its
  SHA-256. It never runs another uv.
- **The release's requirements file**, `firefly-baton-cli-requirements.txt`, which lists every package the command
  installs with its version and its hashes. The script checks the file against its SHA-256.
- **Every package, by hash.** uv installs only what the file lists, only as wheels, and stops at a file whose hash
  differs. baton's four packages come from the release by their address; the other packages come from PyPI.
- **No setting of yours changes that.** For its own calls, the script drops every `UV_*` and `PIP_*` variable and
  reads no uv configuration file, so nothing can turn off the hashes or point uv at another index.
- **A failed install changes nothing.** The new release runs before the script switches to it; when it fails, the
  script removes it and keeps the one you had. A download cut short runs nothing: the script starts its work only
  on its last line.

To check the script before you run it, download it from the release and verify that baton's release workflow built
it from the release's tag, on a runner GitHub hosts. Replace `v26.12.0`, in both commands, with the release you
install:

```bash
gh release download v26.12.0 --repo fireflysoftwaresolutions/firefly-baton --pattern install.sh
gh attestation verify install.sh --repo fireflysoftwaresolutions/firefly-baton --deny-self-hosted-runners \
  --signer-workflow fireflysoftwaresolutions/firefly-baton/.github/workflows/release.yml --source-ref refs/tags/v26.12.0
sh install.sh
```

In PowerShell, download `install.ps1` the same way, verify it, then run it with
`Get-Content -Raw .\install.ps1 | iex`. To check every file of the release against its signed `SHA256SUMS`, see
[Verify the release files](../operations/install-the-server-image.md#3-verify-the-release-files).

## Where the command lives

| | macOS, Linux | Windows |
| --- | --- | --- |
| The installation | `~/.local/share/firefly-baton` (in `$XDG_DATA_HOME` when you set it) | `%LOCALAPPDATA%\firefly-baton` |
| The `baton` command | `~/.local/bin/baton`, a link into the installation | `%USERPROFILE%\.local\bin\baton.exe`, a copy |

The installation holds the current and the previous release under `cli/`, the `cli/current` link, uv, and the
Python 3.13 it installs with. Your sign-ins, the session cache, and the outage buffer stay in the command's own data
folder and your credential store, which no upgrade or removal touches
([Where it keeps things](../../packages/cli/README.md#where-it-keeps-things)).

## Settings

All settings are optional environment variables, which the script reads when it runs:

| Variable | Effect |
| --- | --- |
| `BATON_INSTALL_DIR` | Installs to this folder instead of the default. Name a new or empty folder, or the one that already holds baton's installation: a folder with other files in it, such as your home folder, stops the install before it writes anything, so that removing baton later never deletes those files |
| `BATON_BIN_DIR` | Writes the `baton` command to this folder instead of the default |
| `BATON_NO_MODIFY_PATH=1` | Never changes your shell's profile or your user `Path` |
| `BATON_PYPI_MIRROR` | An `https://` address of your organization's PyPI mirror, for the packages that are not baton's; every file is still checked by its hash, and baton's own files still come from the release |

On macOS and Linux, write the variable before `sh`:

```bash
curl --proto '=https' --tlsv1.2 -fsSL https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | BATON_NO_MODIFY_PATH=1 sh
```

In PowerShell, set it for the session first, and remove it after:

```powershell
$env:BATON_NO_MODIFY_PATH = '1'; irm https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.ps1 | iex; Remove-Item Env:BATON_NO_MODIFY_PATH
```

## Remove the command

Run the install command with `BATON_ACTION=uninstall`. It removes baton's hooks first, then the installation and
the `baton` command:

```bash
curl --proto '=https' --tlsv1.2 -fsSL https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | BATON_ACTION=uninstall sh
```

```powershell
$env:BATON_ACTION = 'uninstall'; irm https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.ps1 | iex; Remove-Item Env:BATON_ACTION
```

Your sign-ins stay in the credential store. To revoke this computer's device token as well, run `baton logout`
before you remove the command.

## Replace an earlier install

A `baton` that you installed with `uv tool` or pipx stops the script before it changes anything: it prints the
command that removes that one, such as `uv tool uninstall firefly-baton-cli` or `pipx uninstall firefly-baton-cli`.
Run it, then run the install command again.

Never install baton by name from a package index, with pip, pipx, or `uv tool install`. baton is not on any index,
so whoever registers its names there would get their package installed in its place. `baton doctor` fails such a
command with `baton was installed from a package index, where anyone can publish its name`, followed by the command
that removes it and the install command
([What `baton doctor` says about the install](#what-baton-doctor-says-about-the-install)).

## If the install stops

| Exit code | What it means | What to do |
| --- | --- | --- |
| 1 | A download failed | Allow the host the message names, then run the command again |
| 2 | A setting has a wrong value, or `BATON_INSTALL_DIR` names a folder that holds other files | Correct the variable the message names: `BATON_PYPI_MIRROR` must start with `https://`, and `BATON_INSTALL_DIR` must name a new or empty folder |
| 3 | The computer's system or processor is not one the release serves | Use an x86_64 or arm64 computer with macOS 14 or later, Windows 11, or Linux with glibc 2.31 or later |
| 4 | The hash of uv or of the requirements file differs; nothing changed | Run the command again; when it fails the same way, do not work around it, and tell your baton administrator |
| 5 | The install, or its check, failed; the release you had is kept | Read the error the script printed before it stopped, then run the command again. When the last line says that a downloaded file did not match its recorded hash, the file changed after the release recorded it, which no network setting causes: when it fails the same way again, do not work around it, and tell your baton administrator |
| 6 | The command's folder holds a `baton` that the script did not write | Run the removal command it prints, then the install command ([Replace an earlier install](#replace-an-earlier-install)) |

baton has no Homebrew tap yet. Cloud agent environments run the same install script from their setup scripts:
see the [Claude Code cloud](../../integrations/claude-code-cloud/README.md) and
[Codex cloud](../../integrations/codex-cloud/README.md) guides.

## Next steps

- Connect Claude Code's or Codex's MCP server: [Connect Claude](../connect-claude.md#connect-claude-code),
  [Connect ChatGPT and Codex](../connect-chatgpt.md#connect-codex).
- Learn the everyday commands: [Work together](../work-together.md) and the [command reference](../cli.md).

## See also

[Getting started](../getting-started.md) · [CLI package](../../packages/cli/README.md) ·
[Sessions, devices, and hosts](../concepts/sessions-devices-and-hosts.md) ·
[How baton ships (ADR 0054)](../adr/0054-clients-ship-from-the-github-release-never-an-index.md)
