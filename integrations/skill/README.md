# The baton skill and how the integrations are built

[baton/SKILL.md](baton/SKILL.md) is the one source of the baton skill: it teaches an agent to claim shared work
before changing it, to answer a conflict, and to hand work over. [baton/references/tools.md](baton/references/tools.md)
lists every tool of baton's MCP server. Both plugins carry a copy, which the build makes; never edit a copy.

## Change the skill or release a version

1. Edit `baton/SKILL.md` or its references. Keep `SKILL.md` within 5,000 characters, the work that is not code
   first, and the front matter's `name: baton`.
2. Build, which copies the skill into both plugins and stamps the CLI's version everywhere it belongs:

   ```bash
   uv run python tools/build_integrations.py
   ```

   It prints each file it changed, or `already built for <version>`. Run it after any change to the skill and after
   each change to the version in `packages/cli/pyproject.toml`.

3. Check, as CI does:

   ```bash
   uv run python tools/check_integrations.py
   ```

   It prints `integrations: ok`, or one line per problem with its file and its fix, and exits 1.

Both scripts work on this checkout, or on the repository root you pass them. `--help` shows what each one does and
checks.

## What the build stamps

The version is the CalVer part of the CLI's version (`26.12.0.dev0` gives `26.12.0`), and the tag is `v` before it.

| File | What it gets |
| --- | --- |
| `skill/baton/SKILL.md` | the version, in the front matter's `metadata` |
| `claude-code-plugin/.claude-plugin/plugin.json`, `codex-plugin/.codex-plugin/plugin.json` | the version |
| `claude-code-marketplace/.claude-plugin/marketplace.json` | the version, and the tag its plugin source pins |
| `codex-marketplace/.agents/plugins/marketplace.json` | the tag its plugin source pins |
| `codex-cloud/setup.sh` | the tag it installs by default |

The hook files never change with a version: their command text stays the same (ADR 0008).

## If the build or the check fails

| Message | Fix |
| --- | --- |
| `… is not a firefly-baton checkout …` (exit 2) | Run it inside the checkout, or pass the repository root as its argument |
| `version '…' is not CalVer YY.MM.PATCH` | Set the release version with `uv run python tools/release_version.py set 26.12.0` (your version), then build again |
| `… differs from the portable skill …` or `… the CLI's version gives …` | Run the build |
| `… differs from the JSON in contracts/packaging.md …` | Copy the contract's entry; a change to the hooks starts in the contract |
| `… does not match its schema at …` | Fix the field it names; the check's schemas follow each host's manifest reference |
| `… differs from the … that baton hooks install … writes` | Make the plugin and `packages/cli/src/baton_cli/install.py` agree |

See also: [the Claude Code plugin](../claude-code-plugin/README.md), [the Codex plugin](../codex-plugin/README.md).
