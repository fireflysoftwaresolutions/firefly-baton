# baton in Codex cloud

Codex cloud tasks run in a container built from your repository. `setup.sh` is the environment's install script: it
installs the `baton` command and baton's git hooks, so commits a cloud task makes are checked against live claims and
recorded with their session.

## Set up the environment

In the environment's settings:

1. **Install script**: paste the `setup.sh` of the release you use. It is in that release's
   `baton-codex-cloud-<version>.zip`, on the [releases page](https://github.com/fireflysoftwaresolutions/firefly-baton/releases).

   That copy carries the release's tag and the SHA-256 of the tag's `install.sh`. It downloads `install.sh` from the
   release, checks its SHA-256, and runs it: the CLI and every package it needs are installed from files checked by
   hash, and baton's own packages come from the release, never from a package index. Then it runs
   `baton hooks install --git`: once in the global git configuration with git 2.54 or later, otherwise in the checkout.
   It is safe to run again.

   The `setup.sh` in this folder of the repository carries no hash, so it stops with
   `this copy of setup.sh carries no SHA-256 of install.sh`. Use the one from the release's zip.

2. **Internet access**: allow these domains, and keep them allowed for the install script:

   | Domain | For |
   | --- | --- |
   | `github.com` | the release's files and uv, whose download addresses redirect |
   | `release-assets.githubusercontent.com` | the release's files, uv, and the Python that uv installs |
   | `pypi.org`, `files.pythonhosted.org` | the third-party packages, each checked by hash |
   | your baton's host, such as `baton.example.org` | the CLI's calls |

   An organization that mirrors PyPI sets `BATON_PYPI_MIRROR` to the mirror's `https://` index and allows its host
   instead of `pypi.org` and `files.pythonhosted.org`; every file is still checked by hash.

3. **Variables**: set `BATON_URL` to your baton's address, such as `https://baton.example.org`, and `BATON_TOKEN`
   to your connector token. Make it in the console: open **My agents**, select **Connect in your chats**, then **Use
   a token instead**. **Copy** puts `Bearer` and the token on your clipboard: set `BATON_TOKEN` to the token alone,
   without `Bearer` and the space. Store the token as a network secret for your baton's host where the environment
   offers one, so the task sees a placeholder and never the token itself.

To install another release than the one the script was built for, set `BATON_REF` to its tag, such as `v26.12.1`,
and `BATON_INSTALL_SHA256` to the SHA-256 of `install.sh` in that release's `SHA256SUMS`. A branch or a commit is
refused: only a release has a checked install script.

A cloud task acts with your own connector token: v1 has no cloud runner identity
([ADR 0041](../../docs/adr/0041-runner-identity-leaves-v1.md)). baton records the work with trust `cloud_reported`
and only advises; the git hooks and the [pull request check](../github-action/README.md) enforce.

## If something fails

| What the install script prints | Fix |
| --- | --- |
| `this copy of setup.sh carries no SHA-256 of install.sh` | Paste the `setup.sh` from the release's `baton-codex-cloud-<version>.zip` |
| `BATON_REF must be a release tag` | Set `BATON_REF` to a release tag such as `v26.12.0`, or leave it unset |
| `BATON_REF … is not the release this script was built for` | Set `BATON_INSTALL_SHA256` from that release's `SHA256SUMS` |
| `could not download …` | Allow `github.com` and `release-assets.githubusercontent.com` |
| `install.sh of … has SHA-256 …, not …` | The file is not the release's: check `BATON_REF` and `BATON_INSTALL_SHA256`; nothing was installed |
| `installing baton … failed` | The preceding lines name the domain to allow or the fix; `pypi.org` and `files.pythonhosted.org` are the usual ones |
| `baton hooks install --git … failed` | Run `baton doctor` in the task's terminal: it names the cause |
| `git older than 2.54 installs hooks per repository` | Run the script from the repository's checkout |

## Release check

Before each release, a maintainer sets up an environment as this page says, with their own connector token and
their own ChatGPT Plus or Pro account, which includes Codex, runs a cloud task, and makes a claim from it that shows
on the console board ([Release a version](../../docs/operations/release.md#2-check-each-surface-on-a-real-account)).
The table holds the last check:

| Surface | Release | Plan | Date | Result |
| --- | --- | --- | --- | --- |
| Codex cloud | None yet | – | – | Not checked yet |

See also: [the Codex plugin](../codex-plugin/README.md), [Claude Code cloud sessions](../claude-code-cloud/README.md).
