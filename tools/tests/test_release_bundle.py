"""The files a GitHub release carries: one reproducible zip per integration people install from a file, and the notes.

The tests bundle a copy of integrations/ with a CHANGELOG of their own, then assert what the archives hold, that two
runs give the same bytes, and that a missing source or section stops the bundle.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from tools.release_bundle import BUNDLES, ROOT, BundleError, bundle, main

INSTALLER = "c0ffee" * 10 + "abcd"  # the SHA-256 of the release's install.sh
CHANGELOG = "# Changelog\n\n## [26.12.0] - 2026-12-29\n\n### Added\n\n- The first release.\n\n## [26.11.0]\n\n- Old.\n"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    copy = tmp_path / "repo"
    shutil.copytree(ROOT / "integrations", copy / "integrations", ignore=shutil.ignore_patterns("__pycache__"))
    (copy / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    return copy


def _digests(folder: Path) -> dict[str, str]:
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(folder.iterdir())}


def test_each_integration_becomes_one_zip_and_the_notes_are_the_changelog_section(root: Path, tmp_path: Path) -> None:
    written = bundle(root, "26.12.0", tmp_path / "out", INSTALLER)
    assert [path.name for path in written] == [*(item.archive("26.12.0") for item in BUNDLES), "release-notes.md"]
    assert (tmp_path / "out/release-notes.md").read_text(encoding="utf-8") == "### Added\n\n- The first release.\n"
    with zipfile.ZipFile(tmp_path / "out/baton-skill-26.12.0.zip") as skill:
        assert "baton/SKILL.md" in skill.namelist()
        assert all(name.startswith("baton/") for name in skill.namelist())
    with zipfile.ZipFile(tmp_path / "out/baton-claude-code-plugin-26.12.0.zip") as plugin:
        names = plugin.namelist()
        assert "baton/.claude-plugin/plugin.json" in names
        assert "baton/hooks/hooks.json" in names
        assert names == sorted(names)


def test_two_bundles_of_one_tree_have_the_same_bytes(root: Path, tmp_path: Path) -> None:
    bundle(root, "26.12.0", tmp_path / "first", INSTALLER)
    for path in (root / "integrations").rglob("*"):
        os.utime(path, (1_900_000_000, 1_900_000_000))  # a later checkout: other file times, the same contents
    bundle(root, "26.12.0", tmp_path / "second", INSTALLER)
    assert _digests(tmp_path / "first") == _digests(tmp_path / "second")


def test_caches_are_left_out_and_the_executable_bit_is_kept(root: Path, tmp_path: Path) -> None:
    cache = root / "integrations/chatgpt-app/__pycache__"
    cache.mkdir()
    (cache / "app.cpython-313.pyc").write_bytes(b"\x00")
    setup = root / "integrations/codex-cloud/setup.sh"
    setup.chmod(0o755)
    bundle(root, "26.12.0", tmp_path / "out", INSTALLER)
    with zipfile.ZipFile(tmp_path / "out/baton-chatgpt-app-26.12.0.zip") as app:
        assert not [name for name in app.namelist() if "__pycache__" in name or name.endswith(".pyc")]
    with zipfile.ZipFile(tmp_path / "out/baton-codex-cloud-26.12.0.zip") as cloud:
        assert (cloud.getinfo("codex-cloud/setup.sh").external_attr >> 16) & 0o777 == 0o755
        assert (cloud.getinfo("codex-cloud/README.md").external_attr >> 16) & 0o777 == 0o644


@pytest.mark.parametrize(
    ("bundle_name", "top"), [("baton-codex-cloud", "codex-cloud"), ("baton-claude-code-cloud", "claude-code-cloud")]
)
def test_the_cloud_zips_carry_the_hash_of_the_releases_install_script(
    root: Path, tmp_path: Path, bundle_name: str, top: str
) -> None:
    committed = (root / "integrations" / top / "setup.sh").read_text(encoding="utf-8")
    assert 'stamped_install_sha256=""' in committed.splitlines()

    bundle(root, "26.12.0", tmp_path / "out", INSTALLER)

    with zipfile.ZipFile(tmp_path / f"out/{bundle_name}-26.12.0.zip") as cloud:
        stamped = cloud.read(f"{top}/setup.sh").decode("utf-8")
    assert stamped == committed.replace('stamped_install_sha256=""', f'stamped_install_sha256="{INSTALLER}"')
    assert 'stamped_ref="v26.12.0"' in stamped.splitlines()
    # the repository's copy keeps no hash, so it refuses to run
    assert (root / "integrations" / top / "setup.sh").read_text(encoding="utf-8") == committed


def test_a_setup_script_stamped_for_another_release_is_refused(root: Path, tmp_path: Path) -> None:
    setup = root / "integrations/codex-cloud/setup.sh"
    setup.write_text(setup.read_text(encoding="utf-8").replace('stamped_ref="v26.12.0"', 'stamped_ref="v26.11.0"'))

    with pytest.raises(BundleError, match=r"codex-cloud/setup.sh: its stamped_ref is not v26\.12\.0"):
        bundle(root, "26.12.0", tmp_path / "out", INSTALLER)


def test_a_version_without_its_changelog_section_writes_nothing(root: Path, tmp_path: Path) -> None:
    with pytest.raises(BundleError, match=r"no section `## \[26\.12\.1\]"):
        bundle(root, "26.12.1", tmp_path / "out", INSTALLER)
    assert not (tmp_path / "out").exists()


def test_a_missing_integration_stops_the_bundle_with_its_restore_command(root: Path, tmp_path: Path) -> None:
    shutil.rmtree(root / "integrations/codex-plugin")
    with pytest.raises(BundleError, match=r"git checkout -- integrations/codex-plugin"):
        bundle(root, "26.12.0", tmp_path / "out", INSTALLER)


def test_the_command_exits_2_on_a_tag_given_as_the_version(root: Path, tmp_path: Path) -> None:
    common = ["--root", str(root), "--installer-sha256", INSTALLER, "--out", str(tmp_path / "out")]
    assert main([*common, "--version", "v26.12.0"]) == 2
    assert main([*common, "--version", "26.12.0"]) == 0


def test_help_describes_the_tool() -> None:
    result = subprocess.run(
        [sys.executable, "tools/release_bundle.py", "--help"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert "Bundle what a release attaches to its GitHub release" in result.stdout
