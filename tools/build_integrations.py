"""Build the agent host integrations: copy the portable skill into both plugins and LICENSE into each zipped one;
and copy LICENSE and NOTICE beside each package the release ships.

contracts/packaging.md keeps one source of the baton skill (``integrations/skill/baton``) and has the plugin,
marketplace and skill versions follow the CLI's version (CalVer ``YY.MM.PATCH``), which this script stamps. It is
safe to run again: a second run changes nothing.

1. The version is the release part of ``packages/cli/pyproject.toml``'s version: ``26.12.0.dev0`` gives ``26.12.0``
   and the marketplaces pin the tag ``v26.12.0``, the tag that release carries.
2. It stamps that version into the skill's front matter, both plugin manifests and the Claude Code marketplace, and
   its tag into both marketplaces' plugin source and both cloud setup scripts' ``stamped_ref``, the default
   ``BATON_REF``. The committed setup scripts keep ``stamped_install_sha256`` empty, so they refuse to run: only the
   release's zips carry the SHA-256 of the tag's install.sh, which tools/release_bundle.py stamps once the release's
   install.sh exists.
3. It copies the repository's ``LICENSE`` into each integration tools/release_bundle.py zips (the skill, both
   plugins, the ChatGPT app and both cloud setups), so every archive and every plugin a marketplace installs carries
   the Apache-2.0 text. The copies are written from the root file, never edited by hand.
4. It replaces ``skills/baton`` in each plugin with an exact copy of the portable skill (its ``LICENSE`` included),
   removing stale files.
5. It copies the repository's ``LICENSE`` and ``NOTICE`` beside the ``pyproject.toml`` of each package
   tools/release_dists.py builds for the release (the protocol, the SDK, the devkit importer and the CLI), whose
   ``license-files`` name both, so every wheel and sdist carries the Apache-2.0 text and the notice that section 4(d)
   has it carry. tools/check_packaging.py refuses a wheel or sdist without either.

The hook files are never touched: their command text must not change across versions (ADR 0008).

Usage: uv run python tools/build_integrations.py [ROOT]
Then:  uv run python tools/check_integrations.py   (the check CI runs)
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CLI_PYPROJECT = "packages/cli/pyproject.toml"
SKILL_SOURCE = "integrations/skill/baton"
SKILL_COPIES = ("integrations/claude-code-plugin/skills/baton", "integrations/codex-plugin/skills/baton")
SKILL_FILE = f"{SKILL_SOURCE}/SKILL.md"
CLAUDE_PLUGIN = "integrations/claude-code-plugin/.claude-plugin/plugin.json"
CLAUDE_MARKETPLACE = "integrations/claude-code-marketplace/.claude-plugin/marketplace.json"
CODEX_PLUGIN = "integrations/codex-plugin/.codex-plugin/plugin.json"
CODEX_MARKETPLACE = "integrations/codex-marketplace/.agents/plugins/marketplace.json"
CODEX_SETUP = "integrations/codex-cloud/setup.sh"
CLAUDE_SETUP = "integrations/claude-code-cloud/setup.sh"
CLOUD_SETUPS = (CLAUDE_SETUP, CODEX_SETUP)
LICENSE = "LICENSE"
NOTICE = "NOTICE"
# The folders tools/release_bundle.py turns into the release's zips: each carries a copy of LICENSE.
LICENSE_FOLDERS = (
    SKILL_SOURCE,
    "integrations/claude-code-plugin",
    "integrations/codex-plugin",
    "integrations/chatgpt-app",
    "integrations/claude-code-cloud",
    "integrations/codex-cloud",
)
# The packages tools/release_dists.py builds for the release: each carries copies of LICENSE and NOTICE, its
# license-files.
RELEASE_PACKAGES = ("packages/protocol", "packages/sdk", "packages/devkit-import", "packages/cli")
# Each root file and the folders that carry a copy of it.
ROOT_FILE_COPIES = {LICENSE: (*LICENSE_FOLDERS, *RELEASE_PACKAGES), NOTICE: RELEASE_PACKAGES}

# A PEP 440 version whose release part is CalVer YY.MM.PATCH, with an optional pre-release or development suffix.
_CALVER = re.compile(r"^(?P<release>\d{2}\.(?:[1-9]|1[0-2])\.\d+)(?:(?:a|b|rc)\d+)?(?:\.dev\d+)?$")
_SKILL_VERSION = re.compile(r'(?m)^  version: "(?P<value>[^"\n]*)"$')
_SETUP_REF = re.compile(r'(?m)^stamped_ref="(?P<value>[^"\n]*)"$')
_SETUP_HASH = re.compile(r'(?m)^stamped_install_sha256="(?P<value>[^"\n]*)"$')


class BuildError(Exception):
    """A build input is wrong; the message says how to fix it."""


def release_version(version: str) -> str:
    """The CalVer release part of a PEP 440 version: ``26.12.0.dev0`` → ``26.12.0``."""
    found = _CALVER.match(version.strip())
    if found is None:
        raise BuildError(
            f"{CLI_PYPROJECT}: version {version!r} is not CalVer YY.MM.PATCH (with an optional .devN or rcN); "
            "set the release version with `dev calver --next` and run this again"
        )
    return found.group("release")


def cli_version(root: Path) -> str:
    """The CLI's version as its pyproject.toml declares it."""
    path = root / CLI_PYPROJECT
    try:
        project = tomllib.loads(path.read_text(encoding="utf-8"))["project"]
    except (OSError, KeyError, tomllib.TOMLDecodeError) as error:
        raise BuildError(f"{CLI_PYPROJECT}: cannot read [project] version ({error}); restore the file") from error
    version = project.get("version")
    if not isinstance(version, str):
        raise BuildError(f"{CLI_PYPROJECT}: [project] has no version string; restore the file")
    return version


def tag(version: str) -> str:
    """The release tag of a version (the delivery policy's vYY.MM.PATCH)."""
    return f"v{version}"


@dataclass(frozen=True)
class Stamp:
    """One stamped JSON field: a readable label, the keys that reach it, and the value it must hold."""

    label: str
    keys: tuple[str | int, ...]
    value: str

    def read(self, document: Any) -> Any:
        for key in self.keys:
            document = document[key]
        return document

    def write(self, document: Any) -> None:
        for key in self.keys[:-1]:
            document = document[key]
        document[self.keys[-1]] = self.value


def stamps(version: str) -> dict[str, tuple[Stamp, ...]]:
    """Each JSON file's stamped fields for a release version."""
    ref = ("plugins", 0, "source", "ref")
    return {
        CLAUDE_PLUGIN: (Stamp("version", ("version",), version),),
        CLAUDE_MARKETPLACE: (Stamp("version", ("version",), version), Stamp("plugin source ref", ref, tag(version))),
        CODEX_PLUGIN: (Stamp("version", ("version",), version),),
        CODEX_MARKETPLACE: (Stamp("plugin source ref", ref, tag(version)),),
    }


@dataclass(frozen=True)
class TextStamp:
    """One stamped value in a text file: the first match of ``pattern``'s ``value`` group."""

    label: str
    pattern: re.Pattern[str]
    value: str

    def read(self, text: str) -> str | None:
        found = self.pattern.search(text)
        return found.group("value") if found else None

    def write(self, text: str) -> str:
        found = self.pattern.search(text)
        if found is None:
            return text
        return text[: found.start("value")] + self.value + text[found.end("value") :]


def text_stamps(version: str) -> dict[str, tuple[TextStamp, ...]]:
    """Each text file's stamped values for a release version."""
    setup = (
        TextStamp('the line `stamped_ref="v…"`', _SETUP_REF, tag(version)),
        TextStamp('the line `stamped_install_sha256=""` (only the release\'s zip carries the hash)', _SETUP_HASH, ""),
    )
    return {
        SKILL_FILE: (TextStamp('the front matter\'s `metadata:` `  version: "…"`', _SKILL_VERSION, version),),
        **dict.fromkeys(CLOUD_SETUPS, setup),
    }


def _read_json(root: Path, relative: str) -> Any:
    path = root / relative
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise BuildError(f"{relative}: missing; restore it with `git checkout -- {relative}`") from error
    except json.JSONDecodeError as error:
        raise BuildError(f"{relative}: not valid JSON ({error}); fix it or restore it from git") from error


def _write_json(root: Path, relative: str, document: Any) -> None:
    (root / relative).write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _files(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }


def _stamp_text(root: Path, relative: str, fields: tuple[TextStamp, ...]) -> list[str]:
    path = root / relative
    if not path.is_file():
        raise BuildError(f"{relative}: missing; restore it with `git checkout -- {relative}`")
    original = text = path.read_text(encoding="utf-8")
    for stamp in fields:
        current = stamp.read(text)
        if current is None:
            raise BuildError(f"{relative}: {stamp.label} is missing; add it back, then run this again")
        if current != stamp.value:
            text = stamp.write(text)
    if text == original:
        return []
    path.write_text(text, encoding="utf-8")
    return [relative]


def _copy_root_files(root: Path) -> list[str]:
    """Write each file of ROOT_FILE_COPIES into its folders where the copy is missing or differs from the root's."""
    changed: list[str] = []
    for name, folders in ROOT_FILE_COPIES.items():
        try:
            text = (root / name).read_bytes()
        except FileNotFoundError as error:
            raise BuildError(f"{name}: missing; restore it with `git checkout -- {name}`") from error
        for folder in folders:
            if not (root / folder).is_dir():
                raise BuildError(f"{folder}: missing; restore it with `git checkout -- {folder}`")
            copy = root / folder / name
            if copy.is_file() and copy.read_bytes() == text:
                continue
            copy.write_bytes(text)
            changed.append(f"{folder}/{name}")
    return changed


def _copy_skill(root: Path) -> list[str]:
    source = _files(root / SKILL_SOURCE)
    changed: list[str] = []
    for copy in SKILL_COPIES:
        folder = root / copy
        current = _files(folder) if folder.is_dir() else {}
        if current == source:
            continue
        differing = {name for name in set(source) | set(current) if source.get(name) != current.get(name)}
        changed += sorted(f"{copy}/{name}" for name in differing)
        if folder.exists():
            shutil.rmtree(folder)
        shutil.copytree(root / SKILL_SOURCE, folder, ignore=shutil.ignore_patterns("__pycache__"))
    return changed


def build(root: Path = ROOT) -> list[str]:
    """Stamp the version, copy the license, the notice and the skill; returns the files it changed, relative to
    ``root``."""
    version = release_version(cli_version(root))
    changed: list[str] = []
    for relative, text_fields in text_stamps(version).items():
        changed += _stamp_text(root, relative, text_fields)
    for relative, fields in stamps(version).items():
        document = _read_json(root, relative)
        dirty = False
        for stamp in fields:
            try:
                current = stamp.read(document)
            except (KeyError, IndexError, TypeError) as error:
                message = f"{relative}: no {stamp.label} to stamp ({error!r}); restore the file from git"
                raise BuildError(message) from error
            if current != stamp.value:
                stamp.write(document)
                dirty = True
        if dirty:
            _write_json(root, relative, document)
            changed.append(relative)
    return changed + _copy_root_files(root) + _copy_skill(root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "root", nargs="?", type=Path, default=ROOT, metavar="ROOT", help="the repository root (default: this checkout)"
    )
    root = parser.parse_args(argv).root.resolve()
    if not (root / CLI_PYPROJECT).is_file():
        print(
            f"build_integrations: {root} is not a firefly-baton checkout (it has no {CLI_PYPROJECT}); "
            "run this inside the checkout, or pass the repository's root",
            file=sys.stderr,
        )
        return 2
    try:
        changed = build(root)
    except BuildError as error:
        print(f"build_integrations: {error}", file=sys.stderr)
        return 2
    version = release_version(cli_version(root))
    if not changed:
        print(f"integrations: already built for {version}")
        return 0
    print(f"integrations: built for {version} ({tag(version)}); changed:")
    for path in changed:
        print(f"  {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
