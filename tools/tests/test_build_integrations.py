"""The license copies tools/build_integrations.py writes: every zip of a release carries the repository's LICENSE,
and every package the release ships carries its LICENSE and NOTICE.

The tests build a copy of integrations/ and of the release packages' license files with the root LICENSE and NOTICE and
the CLI's pyproject.toml, then assert what the copies and the release's archives hold, that a drifting copy is
rewritten from the root file, that a missing root file stops the build, and that this checkout is already built.
"""

from __future__ import annotations

import shutil
import tomllib
import zipfile
from pathlib import Path

import pytest

from tools.build_integrations import LICENSE_FOLDERS, RELEASE_PACKAGES, ROOT, SKILL_COPIES, BuildError, build, main
from tools.release_bundle import BUNDLES, bundle
from tools.release_dists import PUBLISHED

CHANGELOG = "# Changelog\n\n## [26.12.0] - 2026-12-29\n\n### Added\n\n- The first release.\n"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    copy = tmp_path / "repo"
    shutil.copytree(ROOT / "integrations", copy / "integrations", ignore=shutil.ignore_patterns("__pycache__"))
    package_files = [f"{package}/{name}" for package in RELEASE_PACKAGES for name in ("LICENSE", "NOTICE")]
    for relative in ("LICENSE", "NOTICE", "packages/cli/pyproject.toml", *package_files):
        (copy / relative).parent.mkdir(parents=True, exist_ok=True)
        if (ROOT / relative).is_file():
            shutil.copy2(ROOT / relative, copy / relative)
    (copy / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    return copy


def _without_license_copies(root: Path) -> None:
    for path in (root / "integrations").rglob("LICENSE"):
        path.unlink()


def test_the_license_goes_to_every_folder_a_release_zips() -> None:
    assert sorted(LICENSE_FOLDERS) == sorted(item.source for item in BUNDLES)


def test_build_copies_the_root_license_into_each_zipped_integration_and_both_skill_copies(root: Path) -> None:
    _without_license_copies(root)
    changed = build(root)
    expected = [f"{folder}/LICENSE" for folder in (*LICENSE_FOLDERS, *SKILL_COPIES)]
    assert sorted(path for path in changed if path.endswith("/LICENSE")) == sorted(expected)
    license_text = (root / "LICENSE").read_bytes()
    assert all((root / path).read_bytes() == license_text for path in expected)
    assert build(root) == []


def test_every_archive_of_a_release_carries_the_license(root: Path, tmp_path: Path) -> None:
    _without_license_copies(root)
    build(root)
    bundle(root, "26.12.0", tmp_path / "out", "0123456789abcdef" * 4)  # the SHA-256 of install.sh
    license_text = (root / "LICENSE").read_bytes()
    for item in BUNDLES:
        with zipfile.ZipFile(tmp_path / "out" / item.archive("26.12.0")) as archive:
            assert archive.read(f"{item.top}/LICENSE") == license_text, item.archive("26.12.0")


def test_a_copy_that_drifts_from_the_root_license_is_rewritten(root: Path) -> None:
    build(root)
    drifted = root / "integrations/chatgpt-app/LICENSE"
    drifted.write_text("MIT License\n", encoding="utf-8")
    assert build(root) == ["integrations/chatgpt-app/LICENSE"]
    assert drifted.read_bytes() == (root / "LICENSE").read_bytes()


def test_a_missing_root_license_stops_the_build_with_its_restore_command(root: Path) -> None:
    (root / "LICENSE").unlink()
    with pytest.raises(BuildError, match=r"git checkout -- LICENSE"):
        build(root)


def test_the_license_and_notice_go_to_every_package_the_release_ships_and_its_license_files_name_both() -> None:
    projects = {
        package: tomllib.loads((ROOT / package / "pyproject.toml").read_text())["project"]
        for package in RELEASE_PACKAGES
    }
    assert sorted(project["name"] for project in projects.values()) == sorted(PUBLISHED)
    for package, project in projects.items():
        assert project["license-files"] == ["LICENSE", "NOTICE"], f"{package}/pyproject.toml"


def test_build_copies_the_root_license_and_notice_beside_each_package_the_release_ships(root: Path) -> None:
    for package in RELEASE_PACKAGES:
        for name in ("LICENSE", "NOTICE"):
            (root / package / name).unlink(missing_ok=True)
    changed = build(root)
    expected = [f"{package}/{name}" for package in RELEASE_PACKAGES for name in ("LICENSE", "NOTICE")]
    assert sorted(path for path in changed if path.startswith("packages/")) == sorted(expected)
    for path in expected:
        assert (root / path).read_bytes() == (root / path.rsplit("/", 1)[1]).read_bytes(), path
    assert build(root) == []


def test_a_package_notice_that_drifts_from_the_root_notice_is_rewritten(root: Path) -> None:
    build(root)
    drifted = root / "packages/sdk/NOTICE"
    drifted.write_text("firefly baton\nCopyright 2025 Someone Else\n", encoding="utf-8")
    assert build(root) == ["packages/sdk/NOTICE"]
    assert drifted.read_bytes() == (root / "NOTICE").read_bytes()


def test_a_missing_root_notice_stops_the_build_with_its_restore_command(root: Path) -> None:
    (root / "NOTICE").unlink()
    with pytest.raises(BuildError, match=r"git checkout -- NOTICE"):
        build(root)


def test_a_missing_zipped_integration_stops_the_build_with_its_restore_command(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.rmtree(root / "integrations/claude-code-cloud")
    assert main([str(root)]) == 2
    assert "git checkout -- integrations/claude-code-cloud" in capsys.readouterr().err


def test_this_checkout_is_built(root: Path) -> None:
    assert build(root) == [], "run `uv run python tools/build_integrations.py` and keep the files it writes"
