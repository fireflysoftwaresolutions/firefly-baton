"""Build the Python distributions a release ships on its GitHub release, and check them before they go.

Four of the five distributions under packages/ are files of the GitHub release ``v<version>``, never of a package
index (ADR 0054): the protocol, the SDK, the devkit importer, which the CLI's ``devkit`` extra installs, and the CLI.
None of them depends on pyfly. The server ships as the container image instead (deploy/docker/Dockerfile): it
depends on pyfly from its git tag (ADR 0002).

Nobody registered baton's four names on an index, so anyone can. In each wheel and sdist a release ships, every
dependency on another of the four is therefore a direct reference to that wheel on the same release, with its
SHA-256 as a fragment::

    firefly-baton-protocol @ <base>/firefly_baton_protocol-<V>-py3-none-any.whl#sha256=<64 hex>

``<base>`` is ``https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v<V>``. An installer that
reads the metadata (uv, pip, a program's lock) then never asks an index for one of baton's names, and refuses a
replaced file even without a hashed requirements file (contracts/packaging.md, "Wheel metadata").

``build`` builds the four in dependency order (protocol, SDK, devkit importer, CLI) with ``uv build --no-sources``.
Each package is built from a copy of its folder, in which every ``"<name>==<V>"`` pin on one of the four becomes the
reference above, with the SHA-256 of the wheel it has just built. The committed ``pyproject.toml`` files keep their
``==`` pins, which the workspace resolves to its members. ``--url-base`` writes another base, for an install check
against a local copy of the release before anything is published: uv refuses two URLs for one package, so the
wheels such a check installs must name the local base.

``check`` reads what was built: exactly a wheel and an sdist of each distribution at the release's version, each
wheel's metadata with that version and the license file, every reference to one of the four exactly as above (a
``==`` pin, another URL or another hash is refused, in a wheel's METADATA and in an sdist's PKG-INFO), and nothing
else in the folder.

Usage:
  uv run python tools/release_dists.py build DIST [--url-base URL]
  uv run python tools/release_dists.py check DIST v26.12.0 [--url-base URL]
Exit codes: 0 ok, 1 a build failed or the folder is not what the release ships, 2 a wrong argument.
"""

from __future__ import annotations

import argparse
import email.parser
import hashlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path

if __package__ in (None, ""):  # run as a script: put the repository root on the path, for `tools.*`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.release_version import ReleaseError, parse_tag

ROOT = Path(__file__).resolve().parents[1]
RELEASES = "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download"

# What the release ships, in the order each one's references need them: a distribution names only those before it.
PUBLISHED = ("firefly-baton-protocol", "firefly-baton-sdk", "firefly-baton-devkit-import", "firefly-baton-cli")
NOT_PUBLISHED = {"firefly-baton-server": "it depends on pyfly from a git tag (ADR 0002); it ships as the image"}
LICENSE = "LICENSE"
# Never copied into a build's folder: caches and the outputs of earlier builds.
_SKIPPED = shutil.ignore_patterns("__pycache__", ".pytest_cache", ".ruff_cache", ".venv", "dist", "build", "*.pyc")
# A requirement: its name, its extras, then a version pin or a direct reference. It is baton's when the name's PEP 503
# form starts with firefly-baton-, whatever its spelling (Firefly_Baton.Protocol): installers compare names so.
_REQUIREMENT = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*(?P<extras>\[[^\]]*\])?\s*(?P<rest>[^;]*?)\s*(?:;.*)?$"
)
_PIN = re.compile(r'"(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(?P<extras>\[[^\]"]*\])?==(?P<version>[^";\s]+)"')


class BuildError(Exception):
    """A build input is wrong; the message says how to fix it."""


def _stem(name: str) -> str:
    """The file name stem of a distribution: ``firefly-baton-cli`` → ``firefly_baton_cli``."""
    return re.sub(r"[-_.]+", "_", name).lower()


def canonical(name: str) -> str:
    """A distribution name as installers compare it (PEP 503): ``Firefly_Baton.CLI`` → ``firefly-baton-cli``."""
    return re.sub(r"[-_.]+", "-", name).lower()


def is_batons(name: str) -> bool:
    return canonical(name).startswith("firefly-baton-")


def folder(name: str) -> str:
    """The package folder of a distribution: ``firefly-baton-devkit-import`` → ``packages/devkit-import``."""
    return f"packages/{name.removeprefix('firefly-baton-')}"


def wheel_name(name: str, version: str) -> str:
    return f"{_stem(name)}-{version}-py3-none-any.whl"


def release_base(version: str) -> str:
    """The URL of the GitHub release's files: ``…/releases/download/v<version>``."""
    return f"{RELEASES}/v{version}"


def reference(name: str, version: str, url_base: str, digest: str) -> str:
    """The direct reference to ``name``'s wheel on the release at ``url_base``, with its SHA-256."""
    return f"{name} @ {url_base.rstrip('/')}/{wheel_name(name, version)}#sha256={digest}"


def expected_files(version: str) -> dict[str, str]:
    """The files a release's DIST holds, each with the distribution it belongs to."""
    files: dict[str, str] = {}
    for name in PUBLISHED:
        files[wheel_name(name, version)] = name
        files[f"{_stem(name)}-{version}.tar.gz"] = name
    return files


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def package_version(root: Path, name: str) -> str:
    """The version ``name``'s pyproject.toml declares."""
    path = root / folder(name) / "pyproject.toml"
    try:
        version = tomllib.loads(path.read_text(encoding="utf-8"))["project"]["version"]
    except (OSError, KeyError, tomllib.TOMLDecodeError) as error:
        raise BuildError(f"{path.relative_to(root)}: cannot read [project] version ({error}); restore it") from error
    return str(version)


def write_references(text: str, version: str, url_base: str, digests: dict[str, str]) -> str:
    """``text`` (a pyproject.toml) with every ``"<name>==<version>"`` pin on one of baton's distributions replaced by
    the direct reference to that wheel; ``digests`` holds the SHA-256 of each wheel built so far."""

    def replace(found: re.Match[str]) -> str:
        if not is_batons(found["name"]):
            return found[0]
        name, extras, pinned = canonical(found["name"]), found["extras"] or "", found["version"]
        if name not in PUBLISHED:
            raise BuildError(f"a release ships no {name}, which the package depends on: depend on the four only")
        if pinned != version:
            raise BuildError(f"the pin {name}=={pinned} is not this release's {version}: run tools/release_version.py")
        if name not in digests:
            raise BuildError(f"{name} is built after the package that depends on it: fix the order of PUBLISHED")
        target = reference(name, version, url_base, digests[name])
        return f'"{target.replace(name, name + extras, 1)}"'

    return _PIN.sub(replace, text)


def build(root: Path, dist: Path, url_base: str | None = None) -> int:
    """Build each distribution into ``dist`` in the order of PUBLISHED, every reference to another of them written
    for ``url_base`` (default: the release's GitHub URL); returns the exit code of the first build that failed."""
    dist.mkdir(parents=True, exist_ok=True)
    try:
        versions = {name: package_version(root, name) for name in PUBLISHED}
    except BuildError as error:
        print(f"release_dists: {error}", file=sys.stderr)
        return 1
    if len(set(versions.values())) != 1:
        found = ", ".join(f"{name} {version}" for name, version in versions.items())
        print(f"release_dists: the four distributions differ in version ({found}): run tools/release_version.py set")
        return 1
    version = versions[PUBLISHED[0]]
    base = url_base or release_base(version)
    digests: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="release-dists-") as scratch:
        for name in PUBLISHED:
            copy = Path(scratch) / Path(folder(name)).name
            shutil.copytree(root / folder(name), copy, ignore=_SKIPPED)
            pyproject = copy / "pyproject.toml"
            try:
                pyproject.write_text(
                    write_references(pyproject.read_text(encoding="utf-8"), version, base, digests), encoding="utf-8"
                )
            except BuildError as error:
                print(f"release_dists: {folder(name)}/pyproject.toml: {error}", file=sys.stderr)
                return 1
            print(f"release_dists: building {name} {version}, its references for {base}", flush=True)
            command = ["uv", "build", str(copy), "--no-sources", "--out-dir", str(dist)]
            result = subprocess.run(command, cwd=root, check=False)
            if result.returncode != 0:
                print(
                    f"release_dists: `{' '.join(command)}` failed with exit code {result.returncode}", file=sys.stderr
                )
                return result.returncode or 1
            digests[name] = _sha256(dist / wheel_name(name, version))
    return 0


def _reference_problems(file: str, requirements: list[str], version: str, url_base: str, dist: Path) -> list[str]:
    found: list[str] = []
    for requirement in requirements:
        internal = _REQUIREMENT.match(requirement.strip())
        if internal is None or not is_batons(internal["name"]):
            continue
        name = canonical(internal["name"])
        if name in NOT_PUBLISHED or name not in PUBLISHED:
            found.append(f"{file}: requires {name}, which no release ships")
            continue
        wheel = dist / wheel_name(name, version)
        digest = _sha256(wheel) if wheel.is_file() else "<the SHA-256 of its wheel>"
        expected = reference(name, version, url_base, digest)
        if internal["name"] != name or internal["rest"] != expected.removeprefix(name).strip():
            found.append(f"{file}: requires {requirement!r}; it must be {expected!r} (tools/release_dists.py build)")
    return found


def _wheel_problems(path: Path, name: str, version: str, url_base: str) -> list[str]:
    stem = f"{_stem(name)}-{version}.dist-info"
    with zipfile.ZipFile(path) as wheel:
        entries = set(wheel.namelist())
        try:
            metadata = email.parser.Parser().parsestr(wheel.read(f"{stem}/METADATA").decode("utf-8"))
        except KeyError:
            return [f"{path.name}: no {stem}/METADATA"]
    found: list[str] = []
    if metadata.get("Name") != name or metadata.get("Version") != version:
        found.append(f"{path.name}: its metadata says {metadata.get('Name')} {metadata.get('Version')}")
    if LICENSE not in metadata.get_all("License-File", []) or f"{stem}/licenses/{LICENSE}" not in entries:
        found.append(f'{path.name}: no {LICENSE} file; add license-files = ["{LICENSE}"] and the file to the package')
    return found + _reference_problems(path.name, metadata.get_all("Requires-Dist", []), version, url_base, path.parent)


def _sdist_problems(path: Path, name: str, version: str, url_base: str) -> list[str]:
    top = f"{_stem(name)}-{version}"
    with tarfile.open(path) as sdist:
        members = set(sdist.getnames())
        handle = sdist.extractfile(f"{top}/PKG-INFO") if f"{top}/PKG-INFO" in members else None
        info = handle.read().decode("utf-8", errors="replace") if handle is not None else ""
    missing = [f"{top}/{file}" for file in ("PKG-INFO", "pyproject.toml", LICENSE) if f"{top}/{file}" not in members]
    found = [f"{path.name}: no {', '.join(missing)}"] if missing else []
    requirements = email.parser.Parser().parsestr(info).get_all("Requires-Dist", [])
    return found + _reference_problems(path.name, requirements, version, url_base, path.parent)


def problems(dist: Path, version: str, url_base: str | None = None) -> list[str]:
    """Every way ``dist`` differs from the files the release ships, its references written for ``url_base``
    (default: the release's GitHub URL)."""
    base = url_base or release_base(version)
    expected = expected_files(version)
    present = {path.name for path in dist.iterdir() if path.is_file() and not path.name.startswith(".")}
    found = [
        f"{name}: missing from {dist}; build it with `tools/release_dists.py build`"
        for name in sorted(set(expected) - present)
    ]
    found += [f"{name}: in {dist}, but the release ships no such file" for name in sorted(present - set(expected))]
    for file, name in sorted(expected.items()):
        path = dist / file
        if not path.is_file():
            continue
        check = _wheel_problems if file.endswith(".whl") else _sdist_problems
        found += check(path, name, version, base)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT, help="the repository root (default: this checkout)")
    commands = parser.add_subparsers(dest="command", required=True)
    build_command = commands.add_parser("build", help="build the four distributions into DIST")
    build_command.add_argument("dist", type=Path, metavar="DIST")
    build_command.add_argument("--url-base", help="the base the references name (default: the release's GitHub URL)")
    check_command = commands.add_parser("check", help="check DIST against what the tag ships")
    check_command.add_argument("dist", type=Path, metavar="DIST")
    check_command.add_argument("tag", help="the release tag, such as v26.12.0")
    check_command.add_argument("--url-base", help="the base the references must name (default: the tag's)")
    arguments = parser.parse_args(argv)
    dist: Path = arguments.dist.resolve()
    if arguments.command == "build":
        return build(arguments.root.resolve(), dist, arguments.url_base)
    try:
        version = parse_tag(arguments.tag).version
    except ReleaseError as error:
        print(f"release_dists: {error}", file=sys.stderr)
        return 2
    if not dist.is_dir():
        print(f"release_dists: {dist} is not a folder; build it with `tools/release_dists.py build`", file=sys.stderr)
        return 2
    found = problems(dist, version, arguments.url_base)
    for problem in found:
        print(problem)
    if found:
        print(f"release_dists: {len(found)} problem(s) in {dist}; nothing of it may be published")
        return 1
    print(
        f"release_dists: {dist} holds the {len(PUBLISHED)} distributions of {version}, each a wheel and an sdist, "
        f"their references naming {arguments.url_base or release_base(version)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
