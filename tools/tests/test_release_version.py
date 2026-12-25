"""The release tag publishes exactly what the tagged commit says: the check names every difference, and set writes it.

Each test works on a copy of what the tool reads (packages/*/pyproject.toml and CHANGELOG.md), changes one thing the
way a release branch could get it wrong, and asserts what the check reports or what set writes.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from tools.release_version import ROOT, ReleaseError, changelog_section, main, parse_tag, problems, set_version

RELEASE_SECTION = "## [26.12.0] - 2026-12-29\n\n### Added\n\n- The first release.\n"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    copy = tmp_path / "repo"
    for path in sorted((ROOT / "packages").glob("*/pyproject.toml")):
        target = copy / path.relative_to(ROOT)
        target.parent.mkdir(parents=True)
        shutil.copy2(path, target)
    (copy / "CHANGELOG.md").write_text(f"# Changelog\n\n{RELEASE_SECTION}\n## [26.11.0] - 2026-11-30\n\n- Older.\n")
    return copy


def _versions(root: Path) -> dict[str, str]:
    return {
        path.parent.name: tomllib.loads(path.read_text(encoding="utf-8"))["project"]["version"]
        for path in sorted((root / "packages").glob("*/pyproject.toml"))
    }


def test_a_commit_set_to_the_tags_version_passes(root: Path) -> None:
    set_version(root, parse_tag("v26.12.0"))
    assert problems(root, parse_tag("v26.12.0")) == []


def test_a_development_version_is_not_published_under_a_release_tag(root: Path) -> None:
    set_version(root, parse_tag("v26.12.0"))
    cli = root / "packages/cli/pyproject.toml"
    cli.write_text(cli.read_text(encoding="utf-8").replace('version = "26.12.0"', 'version = "26.12.0.dev0"', 1))
    found = problems(root, parse_tag("v26.12.0"))
    assert len(found) == 1, found
    assert "packages/cli/pyproject.toml" in found[0]
    assert "'26.12.0.dev0', not '26.12.0'" in found[0]
    assert "tools/release_version.py set 26.12.0" in found[0]


def test_a_release_without_its_changelog_section_is_refused(root: Path) -> None:
    set_version(root, parse_tag("v26.12.1"))
    found = problems(root, parse_tag("v26.12.1"))
    assert found == [found[0]]
    assert found[0].startswith("CHANGELOG.md: no section `## [26.12.1]")


def test_an_empty_changelog_section_gives_no_notes(root: Path) -> None:
    (root / "CHANGELOG.md").write_text("# Changelog\n\n## [26.12.0] - 2026-12-29\n\n## [26.11.0]\n\n- Older.\n")
    assert changelog_section(root, "26.12.0") is None


def test_the_section_ends_at_the_next_heading_of_its_level(root: Path) -> None:
    assert changelog_section(root, "26.12.0") == "### Added\n\n- The first release."
    assert changelog_section(root, "26.11.0") == "- Older."
    assert changelog_section(root, "26.1.0") is None


def test_set_writes_the_version_and_every_pin_and_nothing_else(root: Path) -> None:
    before = {path: path.read_text(encoding="utf-8") for path in (root / "packages").glob("*/pyproject.toml")}
    changed = set_version(root, parse_tag("v26.12.3"))
    assert set(_versions(root).values()) == {"26.12.3"}
    assert len(changed) == len(before)
    cli = (root / "packages/cli/pyproject.toml").read_text(encoding="utf-8")
    assert '"firefly-baton-sdk==26.12.3"' in cli
    assert '"firefly-baton-devkit-import==26.12.3"' in cli
    # Pins of other projects, comments and every other line stay as they were.
    for path, text in before.items():
        old = [line for line in text.splitlines() if "26.12.0.dev0" not in line]
        new = [line for line in path.read_text(encoding="utf-8").splitlines() if "26.12.3" not in line]
        assert new == old, path
    assert re.search(r'"keyring>=25\.7\.0"', cli)
    assert set_version(root, parse_tag("v26.12.3")) == []


@pytest.mark.parametrize(
    ("tag", "version"), [("v26.12.0", "26.12.0"), ("v27.1.0", "27.1.0"), ("v26.12.14", "26.12.14")]
)
def test_a_tag_names_the_version_python_writes(tag: str, version: str) -> None:
    assert parse_tag(tag).version == version


# The release files, the marketplaces and the cloud setups name the release v plus the version as Python writes it,
# so a zero-padded tag would publish links to a release that does not exist.
@pytest.mark.parametrize(
    ("tag", "spelled"), [("v27.01.0", "v27.1.0"), ("v26.11.08", "v26.11.8"), ("v26.12.00", "v26.12.0")]
)
def test_a_zero_padded_tag_is_refused_with_the_tag_to_use(tag: str, spelled: str) -> None:
    with pytest.raises(ReleaseError, match=f"release it as {re.escape(spelled)}$"):
        parse_tag(tag)


def test_check_stops_a_zero_padded_tag_of_a_commit_its_spelling_passes(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    set_version(root, parse_tag("v27.1.0"))
    (root / "CHANGELOG.md").write_text("# Changelog\n\n## [27.1.0] - 2027-01-05\n\n- The first release.\n")
    assert main(["--root", str(root), "check", "v27.1.0"]) == 0
    capsys.readouterr()
    assert main(["--root", str(root), "check", "v27.01.0"]) == 2
    assert capsys.readouterr().err.rstrip().endswith("release it as v27.1.0")


@pytest.mark.parametrize("tag", ["26.12.0", "v26.12.0rc1", "v26.12.0.dev0", "v26.13.0", "v26.0.1", "v2026.12.0"])
def test_a_tag_outside_the_policy_format_is_refused(tag: str) -> None:
    with pytest.raises(ReleaseError):
        parse_tag(tag)


def test_check_writes_the_version_to_github_output_only_when_it_passes(root: Path, tmp_path: Path) -> None:
    output = tmp_path / "github-output"
    assert main(["--root", str(root), "check", "v26.12.0", "--github-output", str(output)]) == 1
    assert not output.exists()
    assert main(["--root", str(root), "set", "26.12.0"]) == 0
    assert main(["--root", str(root), "check", "v26.12.0", "--github-output", str(output)]) == 0
    assert output.read_text(encoding="utf-8") == "version=26.12.0\ntag=v26.12.0\n"


def test_a_wrong_tag_exits_2_with_the_format(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--root", str(root), "check", "latest"]) == 2
    assert "YY.MM.PATCH" in capsys.readouterr().err


def test_help_describes_the_tool() -> None:
    result = subprocess.run(
        [sys.executable, "tools/release_version.py", "--help"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert "Check, and set, the version that a release tag ships." in result.stdout
