"""What a release publishes to PyPI: exactly the four client distributions, at the tag's version, with the license.

Each test writes the files the check reads (wheels with their METADATA, sdists with their top folder) the way
``uv build`` names them, then gets one of them wrong and asserts what the check reports.
"""

from __future__ import annotations

import io
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from tools.release_dists import NOT_PUBLISHED, PUBLISHED, ROOT, expected_files, main, problems

VERSION = "26.12.0"


def _wheel(dist: Path, name: str, version: str, requires: tuple[str, ...] = (), license_file: bool = True) -> None:
    stem = name.replace("-", "_")
    info = f"{stem}-{version}.dist-info"
    lines = ["Metadata-Version: 2.4", f"Name: {name}", f"Version: {version}"]
    lines += ["License-File: LICENSE"] if license_file else []
    lines += [f"Requires-Dist: {requirement}" for requirement in requires]
    with zipfile.ZipFile(dist / f"{stem}-{version}-py3-none-any.whl", "w") as wheel:
        wheel.writestr(f"{info}/METADATA", "\n".join(lines) + "\n")
        if license_file:
            wheel.writestr(f"{info}/licenses/LICENSE", "Apache License\n")


def _sdist(
    dist: Path, name: str, version: str, files: tuple[str, ...] = ("PKG-INFO", "pyproject.toml", "LICENSE")
) -> None:
    top = f"{name.replace('-', '_')}-{version}"
    with tarfile.open(dist / f"{top}.tar.gz", "w:gz") as sdist:
        for file in files:
            data = b"x\n"
            member = tarfile.TarInfo(f"{top}/{file}")
            member.size = len(data)
            sdist.addfile(member, io.BytesIO(data))


def _requires(name: str, version: str) -> tuple[str, ...]:
    if name == "firefly-baton-cli":
        return (
            f"firefly-baton-sdk=={version}",
            "keyring>=25.7.0",
            f"firefly-baton-devkit-import=={version} ; extra == 'devkit'",
        )
    return () if name == "firefly-baton-protocol" else (f"firefly-baton-protocol=={version}",)


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    folder = tmp_path / "dist"
    folder.mkdir()
    for name in PUBLISHED:
        _wheel(folder, name, VERSION, _requires(name, VERSION))
        _sdist(folder, name, VERSION)
    (folder / ".gitignore").write_text("*\n")  # uv build writes it; nothing uploads it
    return folder


def test_the_four_client_distributions_pass(dist: Path) -> None:
    assert problems(dist, VERSION) == []
    assert len(expected_files(VERSION)) == 8


def test_the_server_is_never_published(dist: Path) -> None:
    assert "firefly-baton-server" in NOT_PUBLISHED
    assert "firefly-baton-server" not in PUBLISHED
    _wheel(dist, "firefly-baton-server", VERSION)
    assert problems(dist, VERSION) == [
        f"firefly_baton_server-26.12.0-py3-none-any.whl: in {dist}, but the release publishes no such file"
    ]


def test_a_wheel_without_the_license_file_is_refused(dist: Path) -> None:
    _wheel(dist, "firefly-baton-sdk", VERSION, _requires("firefly-baton-sdk", VERSION), license_file=False)
    found = problems(dist, VERSION)
    assert len(found) == 1, found
    assert found[0].startswith("firefly_baton_sdk-26.12.0-py3-none-any.whl: no LICENSE file")


@pytest.mark.parametrize(
    "requirement",
    ["firefly-baton-sdk>=26.12.0", "firefly-baton-sdk==26.12.0.dev0", "firefly-baton-sdk==26.12.0.dev0;extra=='x'"],
)
def test_a_pin_to_anything_but_the_release_is_refused(dist: Path, requirement: str) -> None:
    _wheel(dist, "firefly-baton-cli", VERSION, (requirement,))
    found = problems(dist, VERSION)
    assert found == [f"firefly_baton_cli-26.12.0-py3-none-any.whl: requires {requirement!r}; pin it to ==26.12.0"]


def test_a_pin_followed_by_its_marker_passes(dist: Path) -> None:
    _wheel(dist, "firefly-baton-cli", VERSION, ("firefly-baton-devkit-import==26.12.0;extra=='devkit'",))
    assert problems(dist, VERSION) == []


def test_a_requirement_on_the_server_is_refused(dist: Path) -> None:
    _wheel(dist, "firefly-baton-sdk", VERSION, (f"firefly-baton-server=={VERSION}",))
    found = problems(dist, VERSION)
    assert found == [
        "firefly_baton_sdk-26.12.0-py3-none-any.whl: requires firefly-baton-server, which is not published to PyPI"
    ]


def test_metadata_of_another_version_is_refused(dist: Path) -> None:
    wheel = dist / "firefly_baton_protocol-26.12.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        info = "firefly_baton_protocol-26.12.0.dist-info"
        archive.writestr(
            f"{info}/METADATA", "Name: firefly-baton-protocol\nVersion: 26.12.0.dev0\nLicense-File: LICENSE\n"
        )
        archive.writestr(f"{info}/licenses/LICENSE", "Apache License\n")
    assert problems(dist, VERSION) == [f"{wheel.name}: its metadata says firefly-baton-protocol 26.12.0.dev0"]


def test_a_missing_sdist_and_an_sdist_without_its_license_are_both_named(dist: Path) -> None:
    (dist / "firefly_baton_cli-26.12.0.tar.gz").unlink()
    _sdist(dist, "firefly-baton-sdk", VERSION, files=("PKG-INFO", "pyproject.toml"))
    found = problems(dist, VERSION)
    assert found[0].startswith("firefly_baton_cli-26.12.0.tar.gz: missing from")
    assert found[1:] == ["firefly_baton_sdk-26.12.0.tar.gz: no firefly_baton_sdk-26.12.0/LICENSE"]


def test_check_exits_1_on_a_development_build(dist: Path, tmp_path: Path) -> None:
    other = tmp_path / "dev"
    other.mkdir()
    for name in PUBLISHED:
        _wheel(other, name, "26.12.0.dev0", _requires(name, "26.12.0.dev0"))
        _sdist(other, name, "26.12.0.dev0")
    assert main(["check", str(other), "v26.12.0"]) == 1
    assert main(["check", str(dist), "v26.12.0"]) == 0


def test_help_describes_the_tool() -> None:
    result = subprocess.run(
        [sys.executable, "tools/release_dists.py", "--help"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert "Build the Python distributions a release publishes to PyPI" in result.stdout
