"""Bundle what a release attaches to its GitHub release: the integrations people install from a file, and the notes.

contracts/packaging.md lists the integrations. The ones a person installs or uploads as files become one zip each,
with the release's version in the name; the marketplaces and the pull request check action are not bundled, because
hosts read them from the repository at the release tag.

| Archive | From | Its top folder |
| --- | --- | --- |
| ``baton-skill-<version>.zip`` | ``integrations/skill/baton`` | ``baton/``, the folder claude.ai's skill upload takes |
| ``baton-claude-code-plugin-<version>.zip`` | ``integrations/claude-code-plugin`` | ``baton/`` |
| ``baton-codex-plugin-<version>.zip`` | ``integrations/codex-plugin`` | ``baton/`` |
| ``baton-chatgpt-app-<version>.zip`` | ``integrations/chatgpt-app`` | ``chatgpt-app/`` |
| ``baton-claude-code-cloud-<version>.zip`` | ``integrations/claude-code-cloud`` | ``claude-code-cloud/`` |
| ``baton-codex-cloud-<version>.zip`` | ``integrations/codex-cloud`` | ``codex-cloud/`` |

Each archive is reproducible: its entries in path order, one fixed date, mode 644 (755 for executable files), and no
Python caches; the same tree gives the same bytes, so a checksum can be compared across builds. The notes,
``release-notes.md``, are the CHANGELOG section of the version, the text dev release gives the GitHub release.

The two cloud setup scripts install the CLI with the release's install.sh, checked by its SHA-256 (ADR 0054
decision 6). The committed copies carry the tag and an empty ``stamped_install_sha256``, so they refuse to run; in
the two cloud zips, ``setup.sh`` carries ``--installer-sha256``, the SHA-256 of the install.sh that
tools/release_installers.py wrote for this release. A setup script whose tag is not the version's is refused.

Run tools/build_integrations.py and tools/check_integrations.py first: this script bundles the files as they are.

Usage: uv run python tools/release_bundle.py --version 26.12.0 --installer-sha256 HEX --out DIR
Exit codes: 0 ok, 1 a source folder, the CHANGELOG section or a setup script's stamp is wrong, 2 a wrong argument.
"""

from __future__ import annotations

import argparse
import re
import stat
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

if __package__ in (None, ""):  # run as a script: put the repository root on the path, for `tools.*`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.release_version import ReleaseError, changelog_section, parse_version

ROOT = Path(__file__).resolve().parents[1]
NOTES = "release-notes.md"
# The date of every entry: the earliest a zip can hold, as wheels use it.
_EPOCH = (1980, 1, 1, 0, 0, 0)
_SKIPPED_PARTS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".DS_Store"}
SETUP = "setup.sh"
# The bundles whose setup.sh runs the release's install.sh: it gets that script's SHA-256.
CLOUD_BUNDLES = ("baton-claude-code-cloud", "baton-codex-cloud")
_EMPTY_HASH = 'stamped_install_sha256=""'


@dataclass(frozen=True)
class Bundle:
    """One archive: its name before the version, the folder it holds, and that folder's name inside it."""

    name: str
    source: str
    top: str

    def archive(self, version: str) -> str:
        return f"{self.name}-{version}.zip"


BUNDLES = (
    Bundle("baton-skill", "integrations/skill/baton", "baton"),
    Bundle("baton-claude-code-plugin", "integrations/claude-code-plugin", "baton"),
    Bundle("baton-codex-plugin", "integrations/codex-plugin", "baton"),
    Bundle("baton-chatgpt-app", "integrations/chatgpt-app", "chatgpt-app"),
    Bundle("baton-claude-code-cloud", "integrations/claude-code-cloud", "claude-code-cloud"),
    Bundle("baton-codex-cloud", "integrations/codex-cloud", "codex-cloud"),
)


class BundleError(Exception):
    """A source of the bundle is missing; the message says how to restore it."""


def _files(folder: Path) -> list[Path]:
    return sorted(
        path
        for path in folder.rglob("*")
        if path.is_file() and not _SKIPPED_PARTS.intersection(path.relative_to(folder).parts)
    )


def stamp_setup(text: str, version: str, installer_sha256: str, source: str) -> str:
    """A cloud setup script with the SHA-256 of the release's install.sh, refused unless it is for ``version``."""
    if not re.fullmatch(r"[0-9a-f]{64}", installer_sha256):
        raise BundleError(f"the SHA-256 of install.sh must be 64 hex digits, not {installer_sha256!r}")
    if f'stamped_ref="v{version}"' not in text.splitlines():
        raise BundleError(f"{source}: its stamped_ref is not v{version}; run tools/build_integrations.py")
    if text.splitlines().count(_EMPTY_HASH) != 1:
        raise BundleError(f"{source}: no line {_EMPTY_HASH}, which the zip's copy fills; restore it from git")
    return text.replace(f"\n{_EMPTY_HASH}\n", f'\nstamped_install_sha256="{installer_sha256}"\n', 1)


def write_archive(folder: Path, top: str, target: Path, replaced: dict[str, bytes] | None = None) -> int:
    """Write ``folder``'s files into ``target`` under ``top/``, reproducibly, a file of ``replaced`` (by its path
    in the folder) with the bytes given there; returns how many files it holds."""
    files = _files(folder)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            relative = path.relative_to(folder).as_posix()
            entry = zipfile.ZipInfo(f"{top}/{relative}", date_time=_EPOCH)
            entry.compress_type = zipfile.ZIP_DEFLATED
            executable = path.stat().st_mode & stat.S_IXUSR
            entry.external_attr = (stat.S_IFREG | (0o755 if executable else 0o644)) << 16
            archive.writestr(entry, (replaced or {}).get(relative, path.read_bytes()))
    return len(files)


def bundle(root: Path, version: str, out: Path, installer_sha256: str) -> list[Path]:
    """Write every archive and the notes of ``version`` into ``out``, the cloud setups carrying ``installer_sha256``;
    returns the files written."""
    notes = changelog_section(root, version)
    if notes is None:
        raise BundleError(f"CHANGELOG.md has no section `## [{version}] - <date>` with text: the release notes")
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for item in BUNDLES:
        folder = root / item.source
        if not folder.is_dir() or not _files(folder):
            raise BundleError(f"{item.source}: missing or empty; restore it with `git checkout -- {item.source}`")
        replaced: dict[str, bytes] = {}
        if item.name in CLOUD_BUNDLES:
            source = f"{item.source}/{SETUP}"
            text = (folder / SETUP).read_text(encoding="utf-8")
            replaced[SETUP] = stamp_setup(text, version, installer_sha256, source).encode("utf-8")
        target = out / item.archive(version)
        write_archive(folder, item.top, target, replaced)
        written.append(target)
    target = out / NOTES
    target.write_text(notes + "\n", encoding="utf-8")
    written.append(target)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT, help="the repository root (default: this checkout)")
    parser.add_argument("--version", required=True, help="the release version, such as 26.12.0")
    parser.add_argument(
        "--installer-sha256", required=True, help="the SHA-256 of the release's install.sh, for the cloud setups"
    )
    parser.add_argument("--out", type=Path, required=True, help="the folder the archives and the notes go to")
    arguments = parser.parse_args(argv)
    try:
        version = parse_version(arguments.version).version
    except ReleaseError as error:
        print(f"release_bundle: {error}", file=sys.stderr)
        return 2
    try:
        written = bundle(arguments.root.resolve(), version, arguments.out.resolve(), arguments.installer_sha256)
    except BundleError as error:
        print(f"release_bundle: {error}", file=sys.stderr)
        return 1
    for path in written:
        print(f"  {path.name}")
    print(f"release_bundle: {len(written) - 1} archives and the notes of {version} in {arguments.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
