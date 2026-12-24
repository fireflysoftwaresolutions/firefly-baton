"""The baton skill as the agent host plugins ship it (contracts/packaging.md): one portable ``SKILL.md`` that the
Claude Code plugin and the Codex plugin carry as the same bytes, telling the agent to check a file before it edits
it."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PLUGINS = ("integrations/claude-code-plugin", "integrations/codex-plugin")


def test_both_plugins_carry_the_same_baton_skill_which_says_to_check_before_editing() -> None:
    """AC-143 (in part: each plugin carries it at skills/baton/, not under .claude/skills/ and .agents/skills/): the
    Claude Code and Codex plugin packages are read; both carry the portable baton SKILL.md byte for byte, and it
    tells the agent to call baton_check before it edits files."""
    source = (ROOT / "integrations/skill/baton/SKILL.md").read_bytes()
    carried = {plugin: (ROOT / plugin / "skills/baton/SKILL.md").read_bytes() for plugin in PLUGINS}

    assert carried == dict.fromkeys(PLUGINS, source)
    text = source.decode("utf-8")
    assert text.startswith("---\nname: baton\n")
    assert "- Files and folders: `baton_check` first; claim with `kind` `path`" in text
