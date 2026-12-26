"""Write the CLI's install scripts for one release: ``install.sh`` (macOS, Linux) and ``install.ps1`` (Windows 11).

The CLI installs only through these scripts (ADR 0054 decision 3, contracts/packaging.md "The install scripts"). Each
is written for one release from its template in packaging/installers/ and embeds three things, so that it checks
every file it downloads and has no setting that changes where it downloads from:

- the release's version;
- the SHA-256 of that release's ``firefly-baton-cli-requirements.txt`` (tools/export_requirements.py);
- the SHA-256 of uv's archive for each platform it serves, from packaging/installers/uv.json (uv 0.13.7, the
  archives of https://github.com/astral-sh/uv/releases/download/0.13.7/).

The scripts download the requirements file from ``<base>``, the release's GitHub URL by default. ``--url-base`` writes
scripts for a local copy of the release instead, for the install checks that run before anything is published; a
loopback ``http://`` base is allowed there, and only there. ``--uv-manifest`` names another uv.json, for a test that
serves a changed uv archive. Neither is a setting of a shipped script: each is fixed when the script is written.

``--check DIR`` is the release's own check of the scripts it ships: DIR's install.sh and install.ps1 must be byte for
byte what this tool writes for the version at its GitHub URL, with packaging/installers/uv.json, so a shipped script
can never carry a local base, a plain-http download or another uv.

Usage:
  python3 tools/release_installers.py --version 26.12.0 --requirements FILE --out DIR [--url-base URL]
      [--uv-manifest FILE]
  python3 tools/release_installers.py --version 26.12.0 --requirements FILE --check DIR
  --out writes DIR/install.sh (mode 755) and DIR/install.ps1; running it again with the same files writes the same
  bytes.
Exit codes: 0 written, or the shipped scripts are the release's; 1 refused (the reason is printed: a template, the
uv manifest or the requirements file is wrong, or a shipped script differs); 2 a wrong argument.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

if __package__ in (None, ""):  # run as a script: put the repository root on the path, for `tools.*`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.release_dists import release_base

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "packaging" / "installers"
UV_MANIFEST = TEMPLATES / "uv.json"
SCRIPTS = ("install.sh", "install.ps1")
PLATFORMS = ("macos-arm64", "macos-x86_64", "linux-x86_64", "linux-arm64", "windows-x86_64", "windows-arm64")
REQUIREMENTS = "firefly-baton-cli-requirements.txt"

# A version, a URL and a file name go into the scripts between quotes: only characters no shell or PowerShell reads
# as code inside them.
_VERSION = re.compile(r"^\d{2}\.(?:[1-9]|1[0-2])\.\d+(?:(?:a|b|rc)\d+)?(?:\.dev\d+)?$")
_URL = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d+)?(?:/[A-Za-z0-9._~%/+-]*)?$")
_LOOPBACK = re.compile(r"^http://(?:127\.0\.0\.1|localhost)(?::\d+)?(?:/[A-Za-z0-9._~%/+-]*)?$")
_FILE = re.compile(r"^uv-[a-z0-9_-]+\.(?:tar\.gz|zip)$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PLACEHOLDER = re.compile(r"@@[A-Z0-9_]+@@")


class InstallerError(Exception):
    """A reason the scripts cannot be written; the message says what to fix."""


@dataclass(frozen=True)
class Uv:
    """The uv the scripts download: its version, the URL its archives are under, and each platform's archive."""

    version: str
    base: str
    archives: dict[str, tuple[str, str]]  # platform → (file, SHA-256)


def read_uv(path: Path) -> Uv:
    """The uv manifest: every platform of PLATFORMS with its archive's file name and SHA-256."""
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        message = f"{path}: cannot read the uv manifest ({error}); restore packaging/installers/uv.json"
        raise InstallerError(message) from error
    manifest = cast("dict[str, Any]", data) if isinstance(data, dict) else {}
    version, base, archives = manifest.get("version"), manifest.get("base"), manifest.get("archives")
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise InstallerError(f"{path}: version {version!r} is not uv's X.Y.Z")
    if not isinstance(base, str) or not (_URL.match(base) or _LOOPBACK.match(base)):
        raise InstallerError(f"{path}: base {base!r} is not an https:// URL")
    entries = cast("dict[str, Any]", archives) if isinstance(archives, dict) else {}
    if set(entries) != set(PLATFORMS):
        raise InstallerError(f"{path}: archives must name exactly the platforms {', '.join(PLATFORMS)}")
    found: dict[str, tuple[str, str]] = {}
    for platform in PLATFORMS:
        entry = cast("dict[str, Any]", entries[platform]) if isinstance(entries[platform], dict) else {}
        file, digest = entry.get("file"), entry.get("sha256")
        if not isinstance(file, str) or not _FILE.match(file):
            raise InstallerError(f"{path}: {platform} has no uv archive file name ({file!r})")
        if not isinstance(digest, str) or not _SHA256.match(digest):
            raise InstallerError(f"{path}: {platform}'s archive has no SHA-256 of 64 hex digits ({digest!r})")
        found[platform] = (file, digest)
    return Uv(version, base.rstrip("/"), found)


def values(version: str, requirements_sha256: str, url_base: str, uv: Uv) -> dict[str, str]:
    """What each ``@@NAME@@`` of the templates becomes."""
    if not _VERSION.match(version):
        raise InstallerError(f"version {version!r} is not CalVer YY.MM.PATCH (with an optional rcN or .devN)")
    if not _SHA256.match(requirements_sha256):
        raise InstallerError(f"{requirements_sha256!r} is not a SHA-256 of 64 hex digits")
    if _URL.match(url_base):
        proto = "=https"
    elif _LOOPBACK.match(url_base):
        proto = "=http,https"  # a local copy of the release for a test; uv still comes over https
    else:
        raise InstallerError(f"the URL base {url_base!r} is neither https:// nor a loopback http:// for a test")
    found = {
        "VERSION": version,
        "BASE": url_base.rstrip("/"),
        "REQUIREMENTS_SHA256": requirements_sha256,
        "UV_VERSION": uv.version,
        "UV_BASE": uv.base,
        "PROTO": proto,
    }
    for platform, (file, digest) in uv.archives.items():
        key = platform.upper().replace("-", "_")
        found[f"UV_FILE_{key}"] = file
        found[f"UV_SHA256_{key}"] = digest
    return found


def render(template: str, replacements: dict[str, str]) -> str:
    """``template`` with every ``@@NAME@@`` replaced; a name the values lack is refused."""
    unknown = sorted({match[2:-2] for match in _PLACEHOLDER.findall(template)} - set(replacements))
    if unknown:
        raise InstallerError(f"the template names {', '.join(unknown)}, which tools/release_installers.py does not set")
    return _PLACEHOLDER.sub(lambda match: replacements[match[0][2:-2]], template)


def scripts(
    version: str, requirements: Path, url_base: str | None = None, uv_manifest: Path = UV_MANIFEST
) -> dict[str, str]:
    """The text of each script for ``version``, checking ``requirements``' SHA-256, at ``url_base``."""
    try:
        digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
    except OSError as error:
        raise InstallerError(f"{requirements}: cannot read the requirements file ({error}); write it first") from error
    replacements = values(version, digest, url_base or release_base(version), read_uv(uv_manifest))
    texts: dict[str, str] = {}
    for script in SCRIPTS:
        text = render((TEMPLATES / f"{script}.in").read_text(encoding="utf-8"), replacements)
        if not text.isascii():
            raise InstallerError(f"{script}.in: keep it ASCII, as Windows PowerShell 5.1 reads a file without a BOM")
        texts[script] = text
    return texts


def check(version: str, requirements: Path, folder: Path) -> list[str]:
    """Every shipped script in ``folder`` that is not what the release writes at its GitHub URL with the pinned uv."""
    expected = scripts(version, requirements)
    found: list[str] = []
    for script, text in expected.items():
        path = folder / script
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            found.append(
                f"{path}: {script} differs from the script written for {version} at {release_base(version)} with "
                "packaging/installers/uv.json; write it without --url-base and --uv-manifest"
            )
    return found


def write(
    version: str, requirements: Path, out: Path, url_base: str | None = None, uv_manifest: Path = UV_MANIFEST
) -> list[Path]:
    """Write both scripts into ``out``; returns their paths."""
    texts = scripts(version, requirements, url_base, uv_manifest)
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for script, text in texts.items():
        target = out / script
        target.write_text(text, encoding="utf-8", newline="\n")
        if script.endswith(".sh"):
            target.chmod(0o755)
        written.append(target)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", required=True, help="the release's version, such as 26.12.0")
    parser.add_argument("--requirements", type=Path, required=True, help=f"the release's {REQUIREMENTS}")
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--out", type=Path, help="the folder the scripts go to")
    where.add_argument("--check", type=Path, metavar="DIR", help="check the scripts a release ships, in DIR")
    parser.add_argument("--url-base", help="the base of the release's files (default: the release's GitHub URL)")
    parser.add_argument("--uv-manifest", type=Path, default=UV_MANIFEST, help="the uv archives (default: uv.json)")
    arguments = parser.parse_args(argv)
    if arguments.check is not None:
        if arguments.url_base or arguments.uv_manifest != UV_MANIFEST:
            parser.error(
                "--check compares with the scripts for the release's GitHub URL: drop --url-base and --uv-manifest"
            )
        try:
            found = check(arguments.version, arguments.requirements, arguments.check)
        except InstallerError as error:
            print(f"release_installers: {error}", file=sys.stderr)
            return 1
        for problem in found:
            print(f"release_installers: {problem}", file=sys.stderr)
        if found:
            return 1
        print(f"release_installers: {arguments.check}'s scripts are the release's for {arguments.version}")
        return 0
    try:
        written = write(
            arguments.version, arguments.requirements, arguments.out, arguments.url_base, arguments.uv_manifest
        )
    except InstallerError as error:
        print(f"release_installers: {error}", file=sys.stderr)
        return 1
    base = arguments.url_base or release_base(arguments.version)
    print(f"release_installers: wrote {', '.join(str(path) for path in written)} for {arguments.version} at {base}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
