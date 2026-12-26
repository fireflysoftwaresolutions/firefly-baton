"""Write the requirements file a release ships for the CLI: every package it installs, pinned, with hashes.

``firefly-baton-cli-requirements.txt`` is the one list the release's install scripts install the CLI from
(ADR 0054, contracts/packaging.md "The requirements file"). It holds:

- baton's four distributions by the release's URL, each with the SHA-256 of its wheel in DIST:
  ``firefly-baton-cli @ <base>/firefly_baton_cli-<V>-py3-none-any.whl --hash=sha256:<64 hex>``, so no installer
  asks an index for one of baton's names, which anyone could register there;
- every package the CLI and both its extras (``devkit``, ``watch``) need on macOS, Windows and Linux, exported from
  uv.lock with ``uv export``: the version uv.lock pins, the hash of each of its files that uv.lock records, and the
  marker of a package only some systems need.

It is read only with ``--require-hashes --only-binary :all:`` (``uv pip install``, or ``pip install`` for a person
without uv), so a file whose hash is not listed, and any sdist, never installs. ``uv tool install``, pipx,
``--constraints`` and ``--find-links`` are no install paths: uv 0.13.7's ``uv tool install`` checks no hash, and pip
in hash mode refuses the CLI's URL beside a constraints file. The file has the same name in every release.

``<base>`` is the release's GitHub URL, ``https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/
v<V>``. ``--url-base`` names another one, for an install check against a local copy of the release: the wheels in
DIST must then be built for that base too (``tools/release_dists.py build --url-base``), as uv refuses two URLs for
one package.

Usage:
  python3 tools/export_requirements.py --dist DIST --out DIR [--url-base URL]
  ``DIST`` is what ``tools/release_dists.py build`` wrote; the file goes to ``DIR/firefly-baton-cli-requirements.txt``.
  ``uv`` must be on the PATH. The export reads uv.lock as it is (``--frozen``): the release's verify job checked it
  with ``uv sync --locked``. Running it again with the same files writes the same bytes.
Exit codes: 0 written; 1 refused (the reason is printed: a missing wheel, wheels of two versions, an exported line
without an exact pin or a hash); 2 a wrong argument.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

if __package__ in (None, ""):  # run as a script: put the repository root on the path, for `tools.*`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.release_dists import PUBLISHED, release_base, wheel_name

ROOT = Path(__file__).resolve().parents[1]
CLI = "firefly-baton-cli"
FILE = f"{CLI}-requirements.txt"
EXPORT = (
    *("uv", "export", "--package", CLI, "--all-extras", "--no-dev", "--frozen", "--no-emit-workspace"),
    *("--format", "requirements.txt", "--no-header", "--no-annotate", "--quiet"),
)
"""Every package the CLI and its extras install, without baton's own (workspace) packages, which the wheels add."""

_LINE = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^\s;\\]+)\s*(?:;\s*(?P<marker>[^\\]*?))?\s*"
    r"(?P<hashes>(?:--hash=sha256:[0-9a-f]{64}\s*)+)$"
)
_HASH = re.compile(r"--hash=sha256:([0-9a-f]{64})")


class ExportError(Exception):
    """A reason the file cannot be written; the message says what to do."""


@dataclass(frozen=True)
class Pin:
    """One line of the file: a package at exactly one version, the files it may install from, and its marker; one
    of baton's distributions by the URL of its wheel on the release instead of its version."""

    name: str
    version: str
    hashes: tuple[str, ...]
    marker: str | None = None
    url: str | None = None

    def render(self) -> str:
        pin = f"{self.name} @ {self.url}" if self.url else f"{self.name}=={self.version}"
        requirement = pin + (f" ; {self.marker}" if self.marker else "")
        return " \\\n".join([requirement, *(f"    --hash=sha256:{digest}" for digest in self.hashes)])


def parse(text: str) -> list[Pin]:
    """The pins of ``uv export``'s requirements text; a line without an exact pin and a hash is refused."""
    pins: list[Pin] = []
    for line in re.sub(r"\\\n", " ", text).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        found = _LINE.match(line)
        if found is None:
            raise ExportError(
                f"uv export gave {line.split()[0]!r}, which is not an exact version with its hashes: a git, path or "
                "URL source cannot be pinned by hash. Depend on a release from PyPI and run uv lock"
            )
        marker = found["marker"].strip() if found["marker"] else None
        pins.append(Pin(found["name"], found["version"], tuple(sorted(set(_HASH.findall(found["hashes"])))), marker))
    return pins


def _stem(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def baton_wheels(dist: Path, url_base: str | None = None) -> list[Pin]:
    """baton's four distributions at the release's version, each by its wheel's URL under ``url_base`` (default: the
    release's GitHub URL) with the SHA-256 of its wheel in ``dist``."""
    pins: list[Pin] = []
    for name in PUBLISHED:
        wheels = sorted(dist.glob(f"{_stem(name)}-*-py3-none-any.whl"))
        if len(wheels) != 1:
            found = ", ".join(path.name for path in wheels) or "none"
            raise ExportError(
                f"{dist} holds {found} for {name}: build one release's files with tools/release_dists.py build"
            )
        version = wheels[0].name.split("-")[1]
        pins.append(Pin(name, version, (hashlib.sha256(wheels[0].read_bytes()).hexdigest(),)))
    versions = sorted({pin.version for pin in pins})
    if len(versions) != 1:
        raise ExportError(f"{dist} holds baton wheels of {', '.join(versions)}: keep one release's files")
    base = (url_base or release_base(versions[0])).rstrip("/")
    return [Pin(pin.name, pin.version, pin.hashes, url=f"{base}/{wheel_name(pin.name, pin.version)}") for pin in pins]


def export(root: Path) -> str:
    """The requirements text ``uv export`` writes from ``root``'s uv.lock."""
    result = subprocess.run(EXPORT, cwd=root, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise ExportError(f"`{' '.join(EXPORT)}` failed with exit code {result.returncode}: {result.stderr.strip()}")
    return result.stdout


def render(baton: Sequence[Pin], others: Sequence[Pin]) -> str:
    """The file: a header naming the release, then every pin in name order."""
    clashes = sorted({pin.name for pin in others} & {pin.name for pin in baton})
    if clashes:
        raise ExportError(f"uv export pins {', '.join(clashes)}, which the release builds: check [tool.uv.sources]")
    version = baton[0].version
    header = (
        f"# {CLI} {version} and every package it and its extras (devkit, watch) install on macOS, Windows and\n"
        "# Linux, at the version the release was tested with, each with the SHA-256 of every file it may install\n"
        "# from; baton's four distributions by the release's URL. Written by tools/export_requirements.py from\n"
        "# uv.lock and the release's wheels. The release's install.sh and install.ps1 install it; by hand, only so:\n"
        f"#   uv pip install --require-hashes --only-binary :all: -r {FILE}\n"
    )
    pins = sorted([*baton, *others], key=lambda pin: (pin.name, pin.marker or ""))
    return header + "\n".join(pin.render() for pin in pins) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dist", type=Path, required=True, help="the folder tools/release_dists.py build wrote")
    parser.add_argument("--out", type=Path, required=True, help=f"the folder {FILE} goes to")
    parser.add_argument("--url-base", help="the base of baton's wheel URLs (default: the release's GitHub URL)")
    arguments = parser.parse_args(argv)
    out: Path = arguments.out
    try:
        baton = baton_wheels(arguments.dist, arguments.url_base)
        others = parse(export(ROOT))
        text = render(baton, others)
    except ExportError as error:
        print(f"export_requirements: {error}", file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)
    (out / FILE).write_text(text, encoding="utf-8", newline="\n")
    print(
        f"export_requirements: wrote {out / FILE}: {CLI} {baton[0].version}, {len(baton)} baton wheels by URL and "
        f"{len(others)} packages from uv.lock, every one with its hashes"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
