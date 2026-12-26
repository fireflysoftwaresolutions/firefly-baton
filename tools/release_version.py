"""Check, and set, the version that a release tag ships.

``dev release`` tags main ``vYY.MM.PATCH`` (the delivery policy's format), and .github/workflows/release.yml publishes
the distributions under packages/ from that tag. What it publishes is what the tagged commit says, never a version
stamped later, so the commit must already carry the release:

1. The tag is ``v`` and a CalVer release ``YY.MM.PATCH`` as Python writes it, with no zero padding and no
   pre-release, development or local part: ``v27.1.0``, never ``v27.01.0``. The release files, the marketplaces and
   the cloud setups name the release ``v`` and that version, so a padded tag would publish links to no release.
2. Every ``packages/*/pyproject.toml`` declares exactly that version (``26.12.0``). The pins between the
   distributions follow the versions (tools/tests/test_ci_package_pins.py), and the integrations follow the CLI's
   (tools/check_integrations.py).
3. CHANGELOG.md has the version's section (``## [26.12.0] - 2026-12-29``) with text in it: the release notes.

``check`` runs first in the release workflow and fails the release before anything is built. ``set`` writes a
version into every distribution and every pin between them, on the release branch, before the release commit.

Usage:
  uv run python tools/release_version.py check v26.12.0 [--github-output FILE]
  uv run python tools/release_version.py set 26.12.0
Exit codes: 0 ok, 1 the checkout does not match the tag (each problem is printed with its fix), 2 a wrong argument.
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = "CHANGELOG.md"
PACKAGES = "packages"

# The policy's tag: v, two digits of year, the month, the patch. It reads a zero-padded tag so that parse_tag can
# refuse it with the spelling to use.
_TAG = re.compile(r"^v(?P<year>\d{2})\.(?P<month>\d{1,2})\.(?P<patch>\d{1,3})$")
_VERSION = re.compile(r"^(?P<year>\d{2})\.(?P<month>\d{1,2})\.(?P<patch>\d{1,3})$")
_PROJECT_VERSION = re.compile(r'(?m)^version = "(?P<value>[^"\n]*)"$')


class ReleaseError(Exception):
    """An argument that names no release; the message says what a release looks like."""


@dataclass(frozen=True)
class Release:
    """A CalVer release: the version as Python writes it, and the tag that carries it."""

    year: int
    month: int
    patch: int

    @property
    def version(self) -> str:
        return f"{self.year}.{self.month}.{self.patch}"

    @property
    def tag(self) -> str:
        return f"v{self.version}"


def _release(found: re.Match[str] | None, text: str, what: str) -> Release:
    if found is None:
        raise ReleaseError(
            f"{text!r} is not a release {what} (YY.MM.PATCH, such as {'v' if what == 'tag' else ''}26.12.0)"
        )
    release = Release(int(found["year"]), int(found["month"]), int(found["patch"]))
    if not 1 <= release.month <= 12:
        raise ReleaseError(f"{text!r} has month {release.month}; CalVer YY.MM.PATCH takes a month from 1 to 12")
    return release


def parse_tag(tag: str) -> Release:
    """The release a tag names: ``v26.12.0`` names 26.12.0, and a zero-padded ``v26.12.00`` is refused."""
    release = _release(_TAG.match(tag.strip()), tag, "tag")
    if tag.strip() != release.tag:
        raise ReleaseError(
            f"{tag!r} pads a number with zeros, but the release files, the marketplaces and the cloud setups name "
            f"the release v and the version as Python writes it ({release.version}): release it as {release.tag}"
        )
    return release


def parse_version(version: str) -> Release:
    """The release a version names: ``26.12.0``."""
    return _release(_VERSION.match(version.strip()), version, "version")


def pyprojects(root: Path) -> list[Path]:
    """The pyproject.toml of every distribution under packages/, in path order."""
    return sorted((root / PACKAGES).glob("*/pyproject.toml"))


def _project(path: Path) -> dict[str, Any]:
    project: Any = tomllib.loads(path.read_text(encoding="utf-8")).get("project")
    if not isinstance(project, dict):
        raise ReleaseError(f"{path}: no [project] table")
    return cast("dict[str, Any]", project)


def changelog_section(root: Path, version: str) -> str | None:
    """The text of CHANGELOG.md's section for ``version`` (``## [26.12.0] - …`` or ``## 26.12.0``), or None.

    The same headings dev release reads for the notes of the GitHub release it creates.
    """
    path = root / CHANGELOG
    if not path.is_file():
        return None
    lines = path.read_text(encoding="utf-8").split("\n")
    heading = re.compile(r"^(#{1,3})\s*\[?v?" + re.escape(version) + r"\]?(\s|$|\s*[-—(])")
    for index, line in enumerate(lines):
        found = heading.match(line)
        if found is None:
            continue
        same_or_higher = re.compile(rf"^#{{1,{len(found.group(1))}}}\s")
        end = next((later for later in range(index + 1, len(lines)) if same_or_higher.match(lines[later])), len(lines))
        return "\n".join(lines[index + 1 : end]).strip() or None
    return None


def problems(root: Path, release: Release) -> list[str]:
    """Every way the checkout under ``root`` differs from what the release's tag must publish."""
    found: list[str] = []
    paths = pyprojects(root)
    if not paths:
        found.append(f"{PACKAGES}/: no distributions (packages/*/pyproject.toml); run this in the repository's root")
    fix = f"run `uv run python tools/release_version.py set {release.version}` on the release branch"
    for path in paths:
        relative = path.relative_to(root).as_posix()
        try:
            project = _project(path)
        except (OSError, tomllib.TOMLDecodeError, ReleaseError) as error:
            found.append(f"{relative}: cannot read its version ({error}); restore the file from git")
            continue
        version = project.get("version")
        if version != release.version:
            found.append(f"{relative}: {project.get('name')} is {version!r}, not {release.version!r}; {fix}")
    if changelog_section(root, release.version) is None:
        found.append(
            f"{CHANGELOG}: no section `## [{release.version}] - <date>` with text, which becomes the release notes; "
            "move the Unreleased entries under it on the release branch"
        )
    return found


def set_version(root: Path, release: Release) -> list[str]:
    """Write the release's version into every distribution and every ``==`` pin between them.

    Returns the files it changed, relative to ``root``. A second run changes nothing.
    """
    paths = pyprojects(root)
    names = {str(_project(path).get("name")) for path in paths}
    pin = re.compile(r'"(?P<name>' + "|".join(map(re.escape, sorted(names))) + r')==[^"\s;\[]+')
    changed: list[str] = []
    for path in paths:
        text = path.read_text(encoding="utf-8")
        if _PROJECT_VERSION.search(text) is None:
            raise ReleaseError(f'{path.relative_to(root).as_posix()}: no `version = "…"` line to set')
        new = _PROJECT_VERSION.sub(f'version = "{release.version}"', text, count=1)
        new = pin.sub(lambda found: f'"{found["name"]}=={release.version}', new)
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed.append(path.relative_to(root).as_posix())
    return changed


def _check(root: Path, tag: str, github_output: Path | None) -> int:
    release = parse_tag(tag)
    found = problems(root, release)
    for problem in found:
        print(problem)
    if found:
        print(f"release_version: {len(found)} problem(s); {release.tag} must not be published from this commit")
        return 1
    if github_output is not None:
        with github_output.open("a", encoding="utf-8") as output:
            output.write(f"version={release.version}\ntag={release.tag}\n")
    print(f"release_version: {tag} publishes {release.version} ({len(pyprojects(root))} distributions)")
    return 0


def _set(root: Path, version: str) -> int:
    release = parse_version(version)
    changed = set_version(root, release)
    for path in changed:
        print(f"  {path}")
    print(f"release_version: {release.version} in {len(changed)} file(s); then run:")
    print("  uv lock")
    print("  uv run python tools/build_integrations.py")
    print(f"  and give CHANGELOG.md its `## [{release.version}] - <date>` section")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT, help="the repository root (default: this checkout)")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="check that this checkout publishes exactly the tag's version")
    check.add_argument("tag", help="the release tag, such as v26.12.0")
    check.add_argument("--github-output", type=Path, help="append version= and tag= to this file ($GITHUB_OUTPUT)")
    write = commands.add_parser("set", help="write a version into every distribution and pin, on the release branch")
    write.add_argument("version", help="the release version, such as 26.12.0")
    arguments = parser.parse_args(argv)
    root: Path = arguments.root.resolve()
    try:
        if arguments.command == "check":
            return _check(root, arguments.tag, arguments.github_output)
        return _set(root, arguments.version)
    except ReleaseError as error:
        print(f"release_version: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
