"""What a release ships: exactly the four client distributions, at the tag's version, with the license, each naming
the others by the release's wheel URL and its SHA-256.

Most tests write the files the check reads (wheels with their METADATA, sdists with their top folder and PKG-INFO)
the way ``uv build`` names them, then get one of them wrong and assert what the check reports. One test runs the
real build of the four packages.
"""

from __future__ import annotations

import email.parser
import hashlib
import io
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from tools.release_dists import (
    NOT_PUBLISHED,
    PUBLISHED,
    ROOT,
    BuildError,
    build,
    expected_files,
    folder,
    main,
    package_version,
    problems,
    reference,
    release_base,
    wheel_name,
    write_references,
)

VERSION = "26.12.0"
BASE = release_base(VERSION)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _wheel(dist: Path, name: str, version: str, requires: tuple[str, ...] = (), license_file: bool = True) -> None:
    stem = name.replace("-", "_")
    info = f"{stem}-{version}.dist-info"
    lines = ["Metadata-Version: 2.4", f"Name: {name}", f"Version: {version}"]
    lines += ["License-File: LICENSE"] if license_file else []
    lines += [f"Requires-Dist: {requirement}" for requirement in requires]
    with zipfile.ZipFile(dist / wheel_name(name, version), "w") as wheel:
        wheel.writestr(f"{info}/METADATA", "\n".join(lines) + "\n")
        if license_file:
            wheel.writestr(f"{info}/licenses/LICENSE", "Apache License\n")


def _sdist(
    dist: Path,
    name: str,
    version: str,
    files: tuple[str, ...] = ("PKG-INFO", "pyproject.toml", "LICENSE"),
    requires: tuple[str, ...] = (),
) -> None:
    top = f"{name.replace('-', '_')}-{version}"
    with tarfile.open(dist / f"{top}.tar.gz", "w:gz") as sdist:
        for file in files:
            lines = [f"Name: {name}", f"Version: {version}", *(f"Requires-Dist: {r}" for r in requires)]
            data = ("\n".join(lines) + "\n").encode() if file == "PKG-INFO" else b"x\n"
            member = tarfile.TarInfo(f"{top}/{file}")
            member.size = len(data)
            sdist.addfile(member, io.BytesIO(data))


def _requires(dist: Path, name: str, version: str) -> tuple[str, ...]:
    """What uv build writes for ``name``: the references to the wheels already in ``dist``, and a third party."""

    def ref(other: str) -> str:
        return reference(other, version, release_base(version), _digest(dist / wheel_name(other, version)))

    if name == "firefly-baton-cli":
        return (
            ref("firefly-baton-sdk"),
            ref("firefly-baton-protocol"),
            "keyring>=25.7.0",
            f"{ref('firefly-baton-devkit-import')} ; extra == 'devkit'",
        )
    if name == "firefly-baton-devkit-import":
        return (ref("firefly-baton-sdk"), ref("firefly-baton-protocol"))
    return () if name == "firefly-baton-protocol" else (ref("firefly-baton-protocol"), "httpx>=0.28.1")


def _release(folder_: Path, version: str) -> None:
    for name in PUBLISHED:  # in build order, so each reference names a wheel already there
        requires = _requires(folder_, name, version)
        _wheel(folder_, name, version, requires)
        _sdist(folder_, name, version, requires=requires)


def _dependents(dist: Path, changed: str) -> None:
    """Write again the distributions after ``changed``, so their references name its new wheel."""
    for name in PUBLISHED[PUBLISHED.index(changed) + 1 :]:
        requires = _requires(dist, name, VERSION)
        _wheel(dist, name, VERSION, requires)
        _sdist(dist, name, VERSION, requires=requires)


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    folder_ = tmp_path / "dist"
    folder_.mkdir()
    _release(folder_, VERSION)
    (folder_ / ".gitignore").write_text("*\n")  # uv build writes it; nothing uploads it
    return folder_


def test_the_four_client_distributions_pass(dist: Path) -> None:
    assert problems(dist, VERSION) == []
    assert len(expected_files(VERSION)) == 8


def test_the_server_is_never_published(dist: Path) -> None:
    assert "firefly-baton-server" in NOT_PUBLISHED
    assert "firefly-baton-server" not in PUBLISHED
    _wheel(dist, "firefly-baton-server", VERSION)
    assert problems(dist, VERSION) == [
        f"firefly_baton_server-26.12.0-py3-none-any.whl: in {dist}, but the release ships no such file"
    ]


def test_a_wheel_without_the_license_file_is_refused(dist: Path) -> None:
    requires = _requires(dist, "firefly-baton-sdk", VERSION)
    _wheel(dist, "firefly-baton-sdk", VERSION, requires, license_file=False)
    _dependents(dist, "firefly-baton-sdk")
    found = problems(dist, VERSION)
    assert len(found) == 1, found
    assert found[0].startswith("firefly_baton_sdk-26.12.0-py3-none-any.whl: no LICENSE file")


def _wrong(dist: Path, case: str) -> str:
    protocol = _digest(dist / wheel_name("firefly-baton-protocol", VERSION))
    if case == "an == pin":
        return f"firefly-baton-protocol=={VERSION}"
    if case == "another URL":
        return reference("firefly-baton-protocol", VERSION, "https://example.org/baton", protocol)
    return reference("firefly-baton-protocol", VERSION, BASE, "0" * 64)


@pytest.mark.parametrize("case", ["an == pin", "another URL", "another hash"])
def test_check_refuses_an_equals_pin_another_url_or_another_hash(dist: Path, case: str) -> None:
    requirement = _wrong(dist, case)
    _wheel(dist, "firefly-baton-sdk", VERSION, (requirement, "httpx>=0.28.1"))
    _dependents(dist, "firefly-baton-sdk")  # so the SDK's own reference is the one problem
    expected = reference(
        "firefly-baton-protocol", VERSION, BASE, _digest(dist / wheel_name("firefly-baton-protocol", VERSION))
    )
    assert problems(dist, VERSION) == [
        f"firefly_baton_sdk-26.12.0-py3-none-any.whl: requires {requirement!r}; it must be {expected!r} "
        "(tools/release_dists.py build)"
    ]


@pytest.mark.parametrize("spelling", ["firefly_baton_protocol", "Firefly-Baton-Protocol", "firefly.baton.protocol"])
def test_check_refuses_a_pin_in_any_spelling_an_installer_reads_as_batons(dist: Path, spelling: str) -> None:
    """Installers compare names in their PEP 503 form, so every one of these asks an index for the protocol."""
    requirement = f"{spelling}=={VERSION}"
    _wheel(dist, "firefly-baton-sdk", VERSION, (requirement, "httpx>=0.28.1"))
    _dependents(dist, "firefly-baton-sdk")

    found = problems(dist, VERSION)

    assert len(found) == 1, found
    assert found[0].startswith(f"firefly_baton_sdk-26.12.0-py3-none-any.whl: requires {requirement!r}; it must be ")


@pytest.mark.parametrize("spelling", ["firefly_baton_protocol", "Firefly-Baton-Protocol", "firefly.baton.protocol"])
def test_the_build_rewrites_a_pin_in_any_spelling(spelling: str) -> None:
    text = f'dependencies = [\n    "{spelling}==26.12.0",\n    "httpx>=0.28.1",\n]\n'
    digest = "a" * 64

    rewritten = write_references(text, "26.12.0", BASE, {"firefly-baton-protocol": digest})

    assert rewritten == text.replace(
        f"{spelling}==26.12.0", reference("firefly-baton-protocol", "26.12.0", BASE, digest)
    )


def test_the_build_refuses_a_pin_on_another_version_instead_of_rewriting_it() -> None:
    # a pin tools/release_version.py did not move: rewritten, the wheel would name this release's protocol silently
    text = 'dependencies = [\n    "firefly-baton-protocol==26.11.3",\n]\n'

    with pytest.raises(BuildError, match=r"the pin firefly-baton-protocol==26\.11\.3 is not this release's 26\.12\.0"):
        write_references(text, "26.12.0", BASE, {"firefly-baton-protocol": "a" * 64})


def test_an_sdist_that_names_the_protocol_by_an_equals_pin_is_refused(dist: Path) -> None:
    _sdist(dist, "firefly-baton-sdk", VERSION, requires=(f"firefly-baton-protocol=={VERSION}",))
    found = problems(dist, VERSION)
    assert len(found) == 1, found
    assert found[0].startswith("firefly_baton_sdk-26.12.0.tar.gz: requires 'firefly-baton-protocol==26.12.0'")


def test_a_reference_followed_by_its_marker_passes(dist: Path) -> None:
    requires = _requires(dist, "firefly-baton-cli", VERSION)
    assert requires[-1].endswith("; extra == 'devkit'")
    assert problems(dist, VERSION) == []


def test_a_requirement_on_the_server_is_refused(dist: Path) -> None:
    _wheel(dist, "firefly-baton-sdk", VERSION, (f"firefly-baton-server=={VERSION}",))
    _dependents(dist, "firefly-baton-sdk")
    assert problems(dist, VERSION) == [
        "firefly_baton_sdk-26.12.0-py3-none-any.whl: requires firefly-baton-server, which no release ships"
    ]


def test_metadata_of_another_version_is_refused(dist: Path) -> None:
    wheel = dist / "firefly_baton_protocol-26.12.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        info = "firefly_baton_protocol-26.12.0.dist-info"
        archive.writestr(
            f"{info}/METADATA", "Name: firefly-baton-protocol\nVersion: 26.12.0.dev0\nLicense-File: LICENSE\n"
        )
        archive.writestr(f"{info}/licenses/LICENSE", "Apache License\n")
    _dependents(dist, "firefly-baton-protocol")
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
    _release(other, "26.12.0.dev0")
    assert main(["check", str(other), "v26.12.0"]) == 1
    assert main(["check", str(dist), "v26.12.0"]) == 0


def test_check_with_a_url_base_wants_references_to_that_base(dist: Path) -> None:
    local = "http://127.0.0.1:8123"
    assert main(["check", str(dist), "v26.12.0"]) == 0
    assert main(["check", str(dist), "v26.12.0", "--url-base", local]) == 1


def _requires_dist(wheel: Path) -> list[str]:
    with zipfile.ZipFile(wheel) as archive:
        name = next(entry for entry in archive.namelist() if entry.endswith(".dist-info/METADATA"))
        return email.parser.Parser().parsestr(archive.read(name).decode()).get_all("Requires-Dist", [])


def test_built_wheels_name_each_other_by_release_url_and_hash(tmp_path: Path) -> None:
    committed = {name: (ROOT / folder(name) / "pyproject.toml").read_bytes() for name in PUBLISHED}
    version = package_version(ROOT, "firefly-baton-cli")
    base = "http://127.0.0.1:8123/release"
    dist = tmp_path / "dist"

    assert build(ROOT, dist, base) == 0

    def ref(name: str) -> str:
        return reference(name, version, base, _digest(dist / wheel_name(name, version)))

    sdk = _requires_dist(dist / wheel_name("firefly-baton-sdk", version))
    cli = _requires_dist(dist / wheel_name("firefly-baton-cli", version))
    assert ref("firefly-baton-protocol") in sdk
    assert ref("firefly-baton-sdk") in cli
    assert f"{ref('firefly-baton-devkit-import')} ; extra == 'devkit'" in cli
    assert not [line for line in sdk + cli if line.startswith("firefly-baton-") and "==" in line.split(";")[0]]
    assert problems(dist, version, base) == []
    # the build wrote the references into copies: the committed files keep their == pins
    assert {name: (ROOT / folder(name) / "pyproject.toml").read_bytes() for name in PUBLISHED} == committed


def test_help_describes_the_tool() -> None:
    result = subprocess.run(
        [sys.executable, "tools/release_dists.py", "--help"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert "Build the Python distributions a release ships on its GitHub release" in result.stdout
