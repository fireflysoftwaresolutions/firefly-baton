# baton in Claude Code cloud sessions

Cloud sessions (Claude Code on the web, the Desktop and mobile apps' cloud sessions, `claude --cloud`) start from a
fresh clone of your repository and run the hooks and MCP servers the repository commits. This folder holds the two
files to commit, and the steps that set up the cloud environment for them.

| File | Copy it to | What it does |
| --- | --- | --- |
| `.claude/settings.json` | `.claude/settings.json` at your repository's root | The same eight hooks as the [Claude Code plugin](../claude-code-plugin/README.md) |
| `.mcp.json` | `.mcp.json` at your repository's root | baton's MCP server at `${BATON_URL}/mcp`, with `baton mcp-headers` as the header helper |

If your repository already has either file, merge baton's `hooks` and `mcpServers` entries into it.

## Set up the cloud environment

Open the environment's settings at claude.ai/code (the environment selector, then **Edit environment**) and set
three things.

1. **Setup script**: install the `baton` command for every session, pinned to a release tag such as `v26.12.0`:

   ```bash
   #!/bin/bash
   UV_TOOL_DIR=/opt/uv-tools UV_TOOL_BIN_DIR=/usr/local/bin uv tool install --force \
     "git+https://github.com/fireflysoftwaresolutions/firefly-baton@v26.12.0#subdirectory=packages/cli"
   ```

   The script runs as root before Claude Code starts, and `uv` is already installed; `/opt` and `/usr/local/bin`
   put `baton` on every session's `PATH`.

   Once the release is on PyPI (from baton's first release on), install it from there instead, with the release's
   requirements file, which pins every package the CLI installs to the version the release was tested with:

   ```bash
   #!/bin/bash
   UV_TOOL_DIR=/opt/uv-tools UV_TOOL_BIN_DIR=/usr/local/bin uv tool install --force \
     --constraints https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v26.12.0/firefly-baton-cli-requirements.txt \
     firefly-baton-cli==26.12.0
   ```

   A version on PyPI never changes once published, unlike a git tag, which can be moved. uv takes the file's
   versions, not its hashes. The setup script reaches `pypi.org` and `github.com`, as the preceding git install does.

2. **Network access**: select **Limited**, keep **Allow package managers** checked for the setup script, and add your
   baton's host to **Allowed domains**, one per line, without a scheme:

   ```text
   baton.example.org
   ```

3. **Environment variables**: your baton's address and your connector token.

   ```text
   BATON_URL=https://baton.example.org
   BATON_TOKEN=<your connector token>
   ```

   To make the connector token, open **Devices and connectors** in the console, select **Connect Claude**, then
   **Use a token instead**, as [Connect Claude](../../docs/connect-claude.md#if-signing-in-through-claude-fails)
   says. It lasts 30 days.

## The connector token, not a runner identity

v1 has no identity for a cloud runner ([ADR 0041](../../docs/adr/0041-runner-identity-leaves-v1.md)): a cloud
session acts with your own connector token. baton records its work as a cloud device with trust `cloud_reported`,
shows it as reported, and only advises in it: its hooks warn about a conflict but never deny an edit, so the git
hooks and the [pull request check](../github-action/README.md) are what enforce a claim.

Anyone who uses an environment can read its variables. Keep `BATON_TOKEN` in an environment of your own, never in a
shared environment and never in the repository, and revoke it in the console's **Devices and connectors** page when
you stop.

## If something fails

| What you see | Why | Fix |
| --- | --- | --- |
| The session starts without a baton briefing | `baton` is not installed, or the setup script failed | Read the setup script's log in the session; check that `github.com` and PyPI are reachable |
| The briefing says "baton unreachable: working uncoordinated" | The baton host is not in **Allowed domains** | Add the host as in step 2, then start a new session |
| The briefing says the device is not signed in | `BATON_URL` or `BATON_TOKEN` is missing | Set both as in step 3; a running session reads them again only after its VM restarts |

See also: [the Claude Code plugin](../claude-code-plugin/README.md), [Codex cloud](../codex-cloud/README.md).
