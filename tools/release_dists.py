"""Build the Python distributions a release publishes to PyPI, and check them before they go.

Four of the five distributions under packages/ go to PyPI, as ADR 0022 decision 10 has the clients installed
(``uv tool install firefly-baton-cli``, or pipx): the protocol, the SDK, the CLI and the devkit importer, which the
CLI's ``devkit`` extra installs. None of them depends on pyfly.

The server never goes to PyPI. It depends on pyfly from its git tag (ADR 0002), and an index can hold neither that
source nor a direct reference: from PyPI its ``pyfly==26.11.8`` would resolve to the unrelated ``pyfly`` project
there. The server ships as the container image instead (deploy/docker/Dockerfile).

``build`` runs ``uv build --no-sources`` for each published distribution, so each one builds from its own files the
way an index user's installer sees it, never from the workspace's sources. ``check`` reads what was built: exactly a
wheel and an sdist of each published distribution at the release's version, each wheel's metadata with that version,
the ``==`` pins to the others and the license file, and nothing else in the folder.

Usage:
  uv run python tools/release_dists.py build DIST
  uv run python tools/release_dists.py check DIST v26.12.0
Exit codes: 0 ok, 1 a build failed or the folder is not what the release publishes, 2 a wrong argument.
"""

from __future__ import annotations

import argparse
import email.parser
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

if __package__ in (None, ""):  # run as a script: put the repository root on the path, for `tools.*`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.release_version import ReleaseError, parse_tag

ROOT = Path(__file__).resolve().parents[1]

# What PyPI gets, in the order an installer needs them; the server is never in this list (see the module text).
PUBLISHED = ("firefly-baton-protocol", "firefly-baton-sdk", "firefly-baton-devkit-import", "firefly-baton-cli")
NOT_PUBLISHED = {"firefly-baton-server": "it depends on pyfly from a git tag (ADR 0002); it ships as the image"}
LICENSE = "LICENSE"


def _stem(name: str) -> str:
    """The file name stem of a distribution: ``firefly-baton-cli`` → ``firefly_baton_cli``."""
    return re.sub(r"[-_.]+", "_", name).lower()


def expected_files(version: str) -> dict[str, str]:
    """The files a release's DIST holds, each with the distribution it belongs to."""
    files: dict[str, str] = {}
    for name in PUBLISHED:
        files[f"{_stem(name)}-{version}-py3-none-any.whl"] = name
        files[f"{_stem(name)}-{version}.tar.gz"] = name
    return files


def build(root: Path, dist: Path) -> int:
    """Build each published distribution into ``dist``; returns the exit code of the first build that failed."""
    dist.mkdir(parents=True, exist_ok=True)
    for name in PUBLISHED:
        print(f"release_dists: building {name}", flush=True)
        command = ["uv", "build", "--package", name, "--no-sources", "--out-dir", str(dist)]
        result = subprocess.run(command, cwd=root, check=False)
        if result.returncode != 0:
            print(f"release_dists: `{' '.join(command)}` failed with exit code {result.returncode}", file=sys.stderr)
            return result.returncode or 1
    return 0


def _wheel_problems(path: Path, name: str, version: str) -> list[str]:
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
    for requirement in metadata.get_all("Requires-Dist", []):
        other = re.match(r"^(firefly-baton-[a-z-]+)\s*([^;\s]*)", requirement)
        if other is None:
            continue
        if other[1] in NOT_PUBLISHED or other[1] not in PUBLISHED:
            found.append(f"{path.name}: requires {other[1]}, which is not published to PyPI")
        elif other[2] != f"=={version}":
            found.append(f"{path.name}: requires {requirement!r}; pin it to =={version}")
    return found


def _sdist_problems(path: Path, name: str, version: str) -> list[str]:
    top = f"{_stem(name)}-{version}"
    with tarfile.open(path) as sdist:
        members = set(sdist.getnames())
    missing = [f"{top}/{file}" for file in ("PKG-INFO", "pyproject.toml", LICENSE) if f"{top}/{file}" not in members]
    return [f"{path.name}: no {', '.join(missing)}"] if missing else []


def problems(dist: Path, version: str) -> list[str]:
    """Every way ``dist`` differs from the files the release publishes to PyPI."""
    expected = expected_files(version)
    present = {path.name for path in dist.iterdir() if path.is_file() and not path.name.startswith(".")}
    found = [
        f"{name}: missing from {dist}; build it with `tools/release_dists.py build`"
        for name in sorted(set(expected) - present)
    ]
    found += [f"{name}: in {dist}, but the release publishes no such file" for name in sorted(present - set(expected))]
    for file, name in sorted(expected.items()):
        path = dist / file
        if not path.is_file():
            continue
        check = _wheel_problems if file.endswith(".whl") else _sdist_problems
        found += check(path, name, version)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT, help="the repository root (default: this checkout)")
    commands = parser.add_subparsers(dest="command", required=True)
    build_command = commands.add_parser("build", help="build the published distributions into DIST")
    build_command.add_argument("dist", type=Path, metavar="DIST")
    check_command = commands.add_parser("check", help="check DIST against what the tag publishes")
    check_command.add_argument("dist", type=Path, metavar="DIST")
    check_command.add_argument("tag", help="the release tag, such as v26.12.0")
    arguments = parser.parse_args(argv)
    dist: Path = arguments.dist.resolve()
    if arguments.command == "build":
        return build(arguments.root.resolve(), dist)
    try:
        version = parse_tag(arguments.tag).version
    except ReleaseError as error:
        print(f"release_dists: {error}", file=sys.stderr)
        return 2
    if not dist.is_dir():
        print(f"release_dists: {dist} is not a folder; build it with `tools/release_dists.py build`", file=sys.stderr)
        return 2
    found = problems(dist, version)
    for problem in found:
        print(problem)
    if found:
        print(f"release_dists: {len(found)} problem(s) in {dist}; nothing of it may be published")
        return 1
    print(f"release_dists: {dist} holds the {len(PUBLISHED)} distributions of {version}, each a wheel and an sdist")
    return 0


if __name__ == "__main__":
    sys.exit(main())
