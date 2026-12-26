# baton in Claude Code cloud sessions

Cloud sessions (Claude Code on the web, the Desktop and mobile apps' cloud sessions, `claude --cloud`) start from a
fresh clone of your repository and run the hooks and MCP servers the repository commits. This folder holds the two
files to commit, the environment's setup script, and the steps that set up the cloud environment for them.

| File | Copy it to | What it does |
| --- | --- | --- |
| `.claude/settings.json` | `.claude/settings.json` at your repository's root | The same eight hooks as the [Claude Code plugin](../claude-code-plugin/README.md) |
| `.mcp.json` | `.mcp.json` at your repository's root | baton's MCP server at `${BATON_URL}/mcp`, with `baton mcp-headers` as the header helper |

If your repository already has either file, merge baton's `hooks` and `mcpServers` entries into it. `setup.sh` is not
committed: you paste the release's copy into the environment's settings (step 1).

## Set up the cloud environment

Open the environment's settings at claude.ai/code (the environment selector, then **Edit environment**) and set
three things.

1. **Setup script**: paste the `setup.sh` of the release you use. It is in that release's
   `baton-claude-code-cloud-<version>.zip`, on the
   [releases page](https://github.com/fireflysoftwaresolutions/firefly-baton/releases).

   The script runs as root before Claude Code starts. It downloads the release's `install.sh`, checks it against the
   SHA-256 it carries, and runs it: the CLI and every package it needs are installed from files checked by hash, and
   baton's own packages come from the release, never from a package index. The CLI goes to `/opt/firefly-baton` and
   its launcher to `/usr/local/bin/baton`, so every session finds `baton` on its `PATH`. It installs no hooks: the
   `.claude/settings.json` you commit carries them.

   The `setup.sh` in this folder of the repository carries no hash, so it stops with
   `this copy of setup.sh carries no SHA-256 of install.sh`. Use the one from the release's zip. To install another
   release than the one the script was built for, set `BATON_REF` to its tag and `BATON_INSTALL_SHA256` to the
   SHA-256 of `install.sh` in that release's `SHA256SUMS`.

2. **Network access**: select **Limited**, and add these domains to **Allowed domains**, one per line, without a
   scheme:

   ```text
   github.com
   release-assets.githubusercontent.com
   pypi.org
   files.pythonhosted.org
   baton.example.org
   ```

   `github.com` and `release-assets.githubusercontent.com` serve the release's files, uv, and the Python that uv
   installs; `pypi.org` and `files.pythonhosted.org` the third-party packages, each checked by hash; the last line is
   your baton's host. An organization that mirrors PyPI sets `BATON_PYPI_MIRROR` to the mirror's `https://` index and
   allows its host instead of the two PyPI domains.

3. **Environment variables**: your baton's address and your connector token.

   ```text
   BATON_URL=https://baton.example.org
   BATON_TOKEN=<your connector token>
   ```

   To make the connector token, open **My agents** in the console, select **Connect in your chats**, then **Use a
   token instead**, as [Connect Claude](../../docs/connect-claude.md#if-signing-in-through-claude-fails) says. It
   lasts 30 days. **Copy** puts `Bearer` and the token on your clipboard: set `BATON_TOKEN` to the token alone,
   without `Bearer` and the space.

## The connector token, not a runner identity

v1 has no identity for a cloud runner ([ADR 0041](../../docs/adr/0041-runner-identity-leaves-v1.md)): a cloud
session acts with your own connector token. baton records its work on your cloud device, **cloud · Claude Code on
the web**, which your first cloud session creates, with trust `cloud_reported`, shows it as reported, and only
advises in it: its hooks warn about a conflict but never deny an edit, so the git hooks and the
[pull request check](../github-action/README.md) are what enforce a claim.

The session start sends the connector token; the session's other calls use the session token the start returns. The
cloud has no credential store, so the hooks keep that token in the session's own file in baton's data folder, which
only you can read, and it ends with the session.

Anyone who uses an environment can read its variables. Keep `BATON_TOKEN` in an environment of your own, never in a
shared environment and never in the repository. When you stop, revoke it in the console, as
[Connect Claude](../../docs/connect-claude.md#disconnect) says.

## If something fails

| What you see | Why | Fix |
| --- | --- | --- |
| The session starts without a baton briefing | `baton` is not installed, or the setup script failed | Read the setup script's log in the session: each `baton setup:` line names the fix |
| `this copy of setup.sh carries no SHA-256 of install.sh` | The setup script is the repository's copy | Paste the `setup.sh` from the release's `baton-claude-code-cloud-<version>.zip` |
| `could not download …` or `installing baton … failed` | A domain of step 2 is not allowed | Add the domains of step 2, then start a new session |
| `install.sh of … has SHA-256 …, not …` | The file is not the release's | Check `BATON_REF` and `BATON_INSTALL_SHA256`; nothing was installed |
| The briefing says "baton unreachable: working uncoordinated" | The baton host is not in **Allowed domains** | Add the host as in step 2, then start a new session |
| The briefing says the device is not signed in | `BATON_URL` or `BATON_TOKEN` is missing | Set both as in step 3; a running session reads them again only after its VM restarts |
| An edit inside someone's claim goes ahead with a warning, then the commit is stopped | A cloud session only advises; the git hooks enforce the claim | Ask the holder for a handoff, wait for the claim to end, or work on something else, then commit again |

## Release check

Before each release, a maintainer sets up an environment as this page says, with their own connector token and
their own account on an individual Claude plan, starts a cloud session, and makes a claim from it that shows on the
console board ([Release a version](../../docs/operations/release.md#2-check-each-surface-on-a-real-account)). The
table holds the last check:

| Surface | Release | Plan | Date | Result |
| --- | --- | --- | --- | --- |
| Claude Code on the web | None yet | – | – | Not checked yet |

See also: [the Claude Code plugin](../claude-code-plugin/README.md), [Codex cloud](../codex-cloud/README.md).
