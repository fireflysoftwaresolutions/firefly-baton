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

Run tools/build_integrations.py and tools/check_integrations.py first: this script bundles the files as they are.

Usage: uv run python tools/release_bundle.py --version 26.12.0 --out DIR
Exit codes: 0 ok, 1 a source folder or the CHANGELOG section is missing, 2 a wrong argument.
"""

from __future__ import annotations

import argparse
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


def write_archive(folder: Path, top: str, target: Path) -> int:
    """Write ``folder``'s files into ``target`` under ``top/``, reproducibly; returns how many files it holds."""
    files = _files(folder)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            entry = zipfile.ZipInfo(f"{top}/{path.relative_to(folder).as_posix()}", date_time=_EPOCH)
            entry.compress_type = zipfile.ZIP_DEFLATED
            executable = path.stat().st_mode & stat.S_IXUSR
            entry.external_attr = (stat.S_IFREG | (0o755 if executable else 0o644)) << 16
            archive.writestr(entry, path.read_bytes())
    return len(files)


def bundle(root: Path, version: str, out: Path) -> list[Path]:
    """Write every archive and the notes of ``version`` into ``out``; returns the files written."""
    notes = changelog_section(root, version)
    if notes is None:
        raise BundleError(f"CHANGELOG.md has no section `## [{version}] - <date>` with text: the release notes")
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for item in BUNDLES:
        folder = root / item.source
        if not folder.is_dir() or not _files(folder):
            raise BundleError(f"{item.source}: missing or empty; restore it with `git checkout -- {item.source}`")
        target = out / item.archive(version)
        write_archive(folder, item.top, target)
        written.append(target)
    target = out / NOTES
    target.write_text(notes + "\n", encoding="utf-8")
    written.append(target)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT, help="the repository root (default: this checkout)")
    parser.add_argument("--version", required=True, help="the release version, such as 26.12.0")
    parser.add_argument("--out", type=Path, required=True, help="the folder the archives and the notes go to")
    arguments = parser.parse_args(argv)
    try:
        version = parse_version(arguments.version).version
    except ReleaseError as error:
        print(f"release_bundle: {error}", file=sys.stderr)
        return 2
    try:
        written = bundle(arguments.root.resolve(), version, arguments.out.resolve())
    except BundleError as error:
        print(f"release_bundle: {error}", file=sys.stderr)
        return 1
    for path in written:
        print(f"  {path.name}")
    print(f"release_bundle: {len(written) - 1} archives and the notes of {version} in {arguments.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
