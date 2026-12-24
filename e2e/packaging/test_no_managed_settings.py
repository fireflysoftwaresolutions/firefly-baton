"""baton's Claude Code and Codex plugin packages, and the guides that deploy baton, ask nothing of an organization's
admin (R12.1, R38.22): no managed-settings snippet, no managed hooks for Codex's ``requirements.toml``, and install
steps each member runs for their own account, whose commands name the marketplace and the plugin the packages are."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

PACKAGES = (
    "integrations/claude-code-plugin",
    "integrations/claude-code-marketplace",
    "integrations/codex-plugin",
    "integrations/codex-marketplace",
)
GUIDES = (
    "docs/operations/deploy.md",
    "docs/connect-claude.md",
    "docs/how-to/install-the-clients.md",
)
# What a managed deployment of the hosts is made of: Claude Code's managed settings file and the key that limits hooks
# to managed ones, Codex's admin requirements file, and the system folders an admin writes either to.
MANAGED = re.compile(
    r"managed[-_ ]settings|allowManagedHooksOnly|requirements\.toml|managed[-_ ]hooks|/etc/claude-code"
    r"|Application Support/ClaudeCode|Program Files\\+ClaudeCode|/etc/codex|--scope[ =]managed|\bsudo\b",
    re.IGNORECASE,
)
INSTALL = re.compile(r"^\s*(claude|codex) plugin (?:install|add) (\S+)@(\S+)\s*$", re.MULTILINE)
MARKETPLACE_ADD = re.compile(r"^\s*(claude|codex) plugin marketplace add (\S+)\s*$", re.MULTILINE)
MARKETPLACE_FILES = {
    "claude": ".claude-plugin/marketplace.json",
    "codex": ".agents/plugins/marketplace.json",
}
PLUGIN_MANIFESTS = {"claude": ".claude-plugin/plugin.json", "codex": ".codex-plugin/plugin.json"}
READMES = {"claude": "integrations/claude-code-plugin/README.md", "codex": "integrations/codex-plugin/README.md"}


def package_files() -> list[Path]:
    files = [path for package in PACKAGES for path in sorted((ROOT / package).rglob("*")) if path.is_file()]
    return [path for path in files if "__pycache__" not in path.parts]


@pytest.mark.criteria("AC-266")
def test_no_package_file_or_deployment_guide_holds_a_managed_settings_snippet_or_managed_hooks() -> None:
    """AC-266: The packages need no managed settings."""
    files = package_files()
    assert {path.relative_to(ROOT).parts[1] for path in files} == {package.split("/")[1] for package in PACKAGES}
    found = {
        f"{path.relative_to(ROOT)}: {match.group(0)}"
        for path in [*files, *(ROOT / guide for guide in GUIDES)]
        for match in MANAGED.finditer(path.read_text(encoding="utf-8"))
    }
    names = {path.name for path in files}
    assert found == set()
    assert not names & {"managed-settings.json", "requirements.toml"}


@pytest.mark.criteria("AC-266")
def test_each_plugins_install_steps_add_its_own_marketplace_and_install_that_package_for_the_member() -> None:
    """AC-266: The packages need no managed settings."""
    for host, readme in READMES.items():
        text = (ROOT / readme).read_text(encoding="utf-8")
        added = MARKETPLACE_ADD.findall(text)
        installed = INSTALL.findall(text)
        assert added, f"{readme} adds no marketplace"
        assert installed, f"{readme} installs no plugin"
        for added_by, source in added:
            assert added_by == host
            marketplace = json.loads((ROOT / source / MARKETPLACE_FILES[host]).read_text(encoding="utf-8"))
            for installed_by, plugin, marketplace_name in installed:
                assert (installed_by, marketplace_name) == (host, marketplace["name"])
                listed = {entry["name"]: entry["source"] for entry in marketplace["plugins"]}
                assert plugin in listed, f"{marketplace_name} lists no plugin {plugin}"
                package = ROOT / listed[plugin]["path"]
                manifest = json.loads((package / PLUGIN_MANIFESTS[host]).read_text(encoding="utf-8"))
                assert manifest["name"] == plugin
                assert package.relative_to(ROOT).as_posix() in PACKAGES
