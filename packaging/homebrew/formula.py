# pyright: strict
"""Write the Homebrew formula ``firefly-baton-cli`` from a release's wheels and uv.lock.

ADR 0054 decision 8 ships the CLI through a Homebrew tap beside the release's install scripts. A Python formula
installs every package into a virtualenv from a pinned file (a ``resource``), each by URL and SHA-256 with pip's
``--no-deps``, so the formula never asks an index for a name and each release must name every file again. This
writes them all:

1. **baton's own distributions** (the CLI, the SDK, the protocol) install from their pure-Python wheels on the
   release's GitHub URL, ``https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v<version>/``:
   baton is never published on an index. Homebrew runs pip with ``--no-binary=:all:``, so from an sdist it would
   build their build backend, uv_build, from source with a Rust toolchain it downloads first (about 3.5 minutes on an
   M-series Mac). The URLs follow from the version, so the formula can be written from the files before they are
   published, without the network.
2. **Every other package** at the version uv.lock pins, from its py3-none-any wheel when it has one and from its
   sdist otherwise. An sdist's build backend is built from source too, and some need a compiler: platformdirs 4.16.0
   builds with python-sbom-backend, which builds with uv_build. They are chosen as
   macOS and the formula's Python need them: the dependency markers are evaluated for macOS and Python 3.14, so
   Windows-only and Linux-only packages, and what only they need, stay out. A marker that cannot be decided for every
   Mac (the machine, the macOS release) stops the run instead of guessing.

The formula is for macOS only, and its jobs stay off until the ``HOMEBREW_TAP`` variable names a tap. Everywhere
people install with the release's install.sh or install.ps1, which install the release's
``firefly-baton-cli-requirements.txt`` (tools/export_requirements.py): the same versions from uv.lock, with the
hashes of every file, these among them.

Usage:
  uv run python packaging/homebrew/formula.py --dist DIST --out FILE [--lock uv.lock] [--url-base URL]
  ``DIST`` is what ``tools/release_dists.py build`` wrote. ``FILE`` is where the formula goes: the release workflow
  writes it for the tap, a test install outside the repository; the repository keeps no copy, which would go stale.
  ``--url-base`` is the release's GitHub URL by default; ``--url-base file:///…/dist`` points baton's wheels at
  local files, for a test install before anything is published. Running it again with the same files changes
  nothing.
Exit codes: 0 written or current; 1 refused (the reason is printed: a missing wheel, a marker or a package the
formula cannot take); 2 a wrong argument.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CLI = "firefly-baton-cli"
CLI_EXTRAS = ("watch",)
"""The CLI's extras a Homebrew install carries: ``baton watch`` (ADR 0039), whose first users are people on macOS with
synced folders (D448). The ``devkit`` extra stays out: the release's install scripts install the devkit importer
with the CLI (ADR 0054)."""
MAC_WHEELS = {
    "arm": re.compile(r"-abi3-macosx_\d+_\d+_arm64\.whl$"),
    "intel": re.compile(r"-abi3-macosx_\d+_\d+_x86_64\.whl$"),
}
"""A package without a pure-Python wheel and with an abi3 wheel for each Mac architecture installs from those, as
watchfiles does: its sdist builds with Rust, which Homebrew would download and run for minutes on every install."""
PYTHON = "3.14"  # Homebrew's python@3.14; the clients run on 3.11 and later
RELEASES = "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download"

# What a marker sees on the Macs the formula serves. The machine (arm64 or x86_64) and the macOS release differ
# between them, so a marker on those is refused (see `evaluate`).
ENVIRONMENT: Mapping[str, str] = {
    "os_name": "posix",
    "sys_platform": "darwin",
    "platform_system": "Darwin",
    "platform_python_implementation": "CPython",
    "implementation_name": "cpython",
    "python_version": PYTHON,
    "python_full_version": f"{PYTHON}.0",
    "implementation_version": f"{PYTHON}.0",
}
_VERSIONS = frozenset({"python_version", "python_full_version", "implementation_version"})


class FormulaError(Exception):
    """A reason the formula cannot be written; the message says what to do."""


# --- dependency markers (PEP 508), decided for macOS and the formula's Python --------------------------------------

_TOKEN = re.compile(r"\s*(?:(?P<string>'[^']*'|\"[^\"]*\")|(?P<op>===|==|!=|<=|>=|~=|<|>|\(|\))|(?P<word>[A-Za-z_]+))")


def _tokens(marker: str) -> list[str]:
    tokens: list[str] = []
    position = 0
    text = marker.rstrip()
    while position < len(text):
        found = _TOKEN.match(text, position)
        if found is None:
            raise FormulaError(f'cannot evaluate the marker "{marker}": unexpected text at {text[position:]!r}')
        tokens.append(found["string"] or found["op"] or found["word"])
        position = found.end()
    return tokens


def _release(version: str, marker: str) -> tuple[int, ...]:
    if not re.fullmatch(r"\d+(?:\.\d+)*", version):
        raise FormulaError(f'cannot evaluate the marker "{marker}": {version!r} is not a plain release number')
    return tuple(int(part) for part in version.split("."))


def _compare(left: str, op: str, right: str, versions: bool, marker: str) -> bool:
    if op in ("in", "not in"):
        return (left in right) is (op == "in")
    if op == "===":
        return left == right
    if not versions:
        if op in ("==", "!="):
            return (left == right) is (op == "==")
        raise FormulaError(f'cannot evaluate the marker "{marker}": {op} compares versions, not names')
    a, b = _release(left, marker), _release(right, marker)
    width = max(len(a), len(b))
    a, b = a + (0,) * (width - len(a)), b + (0,) * (width - len(b))
    if op == "~=":
        stem = len(_release(right, marker)) - 1
        return stem > 0 and a >= b and a[:stem] == b[:stem]
    results = {"==": a == b, "!=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}
    return results[op]


class _Parser:
    def __init__(self, marker: str) -> None:
        self.marker = marker
        self.tokens = _tokens(marker)
        self.position = 0

    def _peek(self) -> str | None:
        return self.tokens[self.position] if self.position < len(self.tokens) else None

    def _take(self) -> str:
        token = self._peek()
        if token is None:
            raise FormulaError(f'cannot evaluate the marker "{self.marker}": it ends too early')
        self.position += 1
        return token

    def _value(self) -> tuple[str, bool]:
        """A value and whether a version comparison applies to it."""
        token = self._take()
        if token[0] in "'\"":
            return token[1:-1], False
        if token not in ENVIRONMENT:
            raise FormulaError(
                f'cannot evaluate the marker "{self.marker}": {token} differs between the Macs one formula serves'
            )
        return ENVIRONMENT[token], token in _VERSIONS

    def _comparison(self) -> bool:
        if self._peek() == "(":
            self._take()
            result = self.expression()
            if self._take() != ")":
                raise FormulaError(f'cannot evaluate the marker "{self.marker}": a parenthesis is not closed')
            return result
        left, left_version = self._value()
        op = self._take()
        if op == "not":
            op = f"not {self._take()}"
        right, right_version = self._value()
        return _compare(left, op, right, left_version or right_version, self.marker)

    def _conjunction(self) -> bool:
        result = self._comparison()
        while self._peek() == "and":
            self._take()
            result = self._comparison() and result
        return result

    def expression(self) -> bool:
        result = self._conjunction()
        while self._peek() == "or":
            self._take()
            result = self._conjunction() or result
        return result


def evaluate(marker: str) -> bool:
    """Whether a dependency marker holds for macOS and Python 3.14, the formula's environment."""
    parser = _Parser(marker)
    result = parser.expression()
    if parser.position != len(parser.tokens):
        raise FormulaError(f'cannot evaluate the marker "{marker}": unexpected {parser.tokens[parser.position]!r}')
    return result


# --- uv.lock -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Resource:
    """A file the formula installs: its distribution name, URL and SHA-256; a wheel is kept unzipped for pip."""

    name: str
    url: str
    sha256: str
    machine: str | None = None
    """``arm`` or ``intel`` for a wheel built for one Mac architecture, installed only on it; None for every Mac."""

    @property
    def wheel(self) -> bool:
        return self.url.endswith(".whl")


def _packages(lock: Path) -> dict[str, list[dict[str, Any]]]:
    data = tomllib.loads(lock.read_text(encoding="utf-8"))
    packages: dict[str, list[dict[str, Any]]] = {}
    for entry in cast("list[dict[str, Any]]", data.get("package", [])):
        packages.setdefault(str(entry["name"]), []).append(entry)
    return packages


def _entry(packages: Mapping[str, list[dict[str, Any]]], dependency: Mapping[str, Any]) -> dict[str, Any]:
    name = str(dependency["name"])
    entries = [
        e for e in packages.get(name, []) if "version" not in dependency or e["version"] == dependency["version"]
    ]
    if len(entries) != 1:
        raise FormulaError(f"uv.lock has {len(entries)} entries of {name} for this dependency; run uv lock")
    return entries[0]


def _needed(packages: Mapping[str, list[dict[str, Any]]]) -> Iterator[dict[str, Any]]:
    """Every package the CLI needs on macOS, the CLI's own entry first: its dependencies, theirs, and the extras
    each one asks for, leaving out those whose marker does not hold."""
    start = _entry(packages, {"name": CLI})
    pending: list[tuple[dict[str, Any], tuple[str, ...]]] = [(start, CLI_EXTRAS)]
    seen: set[tuple[str, str]] = set()
    named: set[str] = set()
    while pending:
        entry, extras = pending.pop()
        if entry["name"] not in named:
            named.add(entry["name"])
            yield entry
        groups = [("", entry.get("dependencies", []))]
        groups += [(extra, entry.get("optional-dependencies", {}).get(extra, [])) for extra in extras]
        for extra, dependencies in groups:
            if (entry["name"], extra) in seen:
                continue
            seen.add((entry["name"], extra))
            for dependency in cast("list[dict[str, Any]]", dependencies):
                if "marker" in dependency and not evaluate(str(dependency["marker"])):
                    continue
                pending.append((_entry(packages, dependency), tuple(dependency.get("extra", ()))))


def _locked_files(entry: Mapping[str, Any]) -> list[Resource]:
    """The file a package installs from on every Mac, or its wheel for each Mac architecture."""
    wheels: list[Mapping[str, Any]] = list(entry.get("wheels", []))
    if not any(str(w["url"]).endswith("-py3-none-any.whl") for w in wheels):
        per_machine = {
            machine: [w for w in wheels if pattern.search(str(w["url"]))] for machine, pattern in MAC_WHEELS.items()
        }
        if all(len(found) == 1 for found in per_machine.values()):
            return [_resource_of(entry, found[0], machine) for machine, found in per_machine.items()]
    return [_locked_file(entry)]


def _resource_of(entry: Mapping[str, Any], file: Mapping[str, Any], machine: str | None) -> Resource:
    name, version = str(entry["name"]), str(entry["version"])
    algorithm, _, digest = str(file["hash"]).partition(":")
    if algorithm != "sha256" or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise FormulaError(f"{name} {version}: uv.lock gives no SHA-256 of {file['url']}")
    return Resource(name, str(file["url"]), digest, machine)


def _locked_file(entry: Mapping[str, Any]) -> Resource:
    name, version = str(entry["name"]), str(entry["version"])
    files: list[Mapping[str, Any]] = [w for w in entry.get("wheels", []) if str(w["url"]).endswith("-py3-none-any.whl")]
    files += [entry["sdist"]] if "sdist" in entry else []
    if not files:
        raise FormulaError(f"{name} {version} has no sdist and no py3-none-any wheel in uv.lock: Homebrew needs one")
    algorithm, _, digest = str(files[0]["hash"]).partition(":")
    if algorithm != "sha256" or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise FormulaError(f"{name} {version}: uv.lock gives no SHA-256 of {files[0]['url']}")
    return Resource(name, str(files[0]["url"]), digest)


def locked_version(lock: Path, name: str) -> str:
    """The version uv.lock pins for ``name``: for baton's own packages, the checkout's version."""
    return str(_entry(_packages(lock), {"name": name})["version"])


# --- the release's wheels ------------------------------------------------------------------------------------------


def _stem(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def _cli_version(dist: Path) -> str:
    versions = sorted({path.name.split("-")[1] for path in dist.glob(f"{_stem(CLI)}-*-py3-none-any.whl")})
    if not versions:
        raise FormulaError(
            f"{dist} holds no {_stem(CLI)} wheel: build the release's files with tools/release_dists.py build"
        )
    if len(versions) > 1:
        raise FormulaError(f"{dist} holds {_stem(CLI)} wheels of {', '.join(versions)}: keep one release's files")
    return versions[0]


def _wheel(dist: Path, name: str, version: str, url_base: str | None) -> Resource:
    file = f"{_stem(name)}-{version}-py3-none-any.whl"
    path = dist / file
    if not path.is_file():
        raise FormulaError(f"{dist} has no {file}: build the release's files with tools/release_dists.py build")
    base = url_base if url_base is not None else f"{RELEASES}/v{version}"
    return Resource(name, f"{base.rstrip('/')}/{file}", hashlib.sha256(path.read_bytes()).hexdigest())


# --- the formula ---------------------------------------------------------------------------------------------------


def _resource(resource: Resource) -> str:
    using = ", using: :nounzip" if resource.wheel else ""
    text = f'  resource "{resource.name}" do\n    url "{resource.url}"{using}\n    sha256 "{resource.sha256}"\n  end\n'
    if resource.machine is None:
        return text
    inner = "".join(f"  {line}\n" for line in text.splitlines())
    return f"  on_{resource.machine} do\n{inner}  end\n"


def _text(cli: Resource, baton: Sequence[Resource], others: Sequence[Resource]) -> str:
    wheel = cli.url.rsplit("/", 1)[1]
    return (
        "# Written by packaging/homebrew/formula.py from the release's wheels and uv.lock: do not edit it by hand.\n"
        "# The release workflow writes the tap's copy from the files it published on its GitHub release.\n"
        "class FireflyBatonCli < Formula\n"
        "  include Language::Python::Virtualenv\n\n"
        '  desc "Plan, claim and hand over shared work with your team and its AI agents"\n'
        '  homepage "https://github.com/fireflysoftwaresolutions/firefly-baton"\n'
        f'  url "{cli.url}", using: :nounzip\n'
        f'  sha256 "{cli.sha256}"\n'
        '  license "Apache-2.0"\n\n'
        "  depends_on :macos\n"
        f'  depends_on "python@{PYTHON}"\n\n'
        "  # baton's distributions install from their pure-Python wheels: from an sdist, Homebrew would build\n"
        "  # their build backend, uv_build, from source with a Rust toolchain it downloads first.\n"
        + "\n".join(_resource(resource) for resource in baton)
        + f"\n  # Every other package at the version uv.lock pins, as macOS and Python {PYTHON} need it: "
        "from its pure-Python\n  # wheel when it has one, as an sdist's build backend can need a compiler too.\n"
        + "\n".join(_resource(resource) for resource in others)
        + "\n  def install\n"
        f'    venv = virtualenv_create(libexec, "python{PYTHON}")\n'
        "    venv.pip_install resources\n"
        f'    venv.pip_install_and_link buildpath/"{wheel}"\n'
        "  end\n\n"
        "  test do\n"
        '    assert_match "usage: baton", shell_output("#{bin}/baton --help")\n'
        '    assert_match "not signed in", shell_output("#{bin}/baton whoami 2>&1", 2)\n'
        "  end\n"
        "end\n"
    )


def _parts(dist: Path, lock: Path, url_base: str | None) -> tuple[Resource, list[Resource], list[Resource]]:
    version = _cli_version(dist)
    needed = list(_needed(_packages(lock)))
    baton = sorted(str(e["name"]) for e in needed[1:] if str(e["name"]).startswith("firefly-baton-"))
    others = [r for e in needed[1:] if not str(e["name"]).startswith("firefly-baton-") for r in _locked_files(e)]
    return (
        _wheel(dist, CLI, version, url_base),
        [_wheel(dist, name, version, url_base) for name in baton],
        sorted(others, key=lambda resource: (resource.name, resource.machine or "")),
    )


def render(dist: Path, lock: Path, url_base: str | None = None) -> str:
    """The formula for the CLI wheel in ``dist``, with the resources ``lock`` pins."""
    return _text(*_parts(dist, lock, url_base))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dist", type=Path, required=True, help="the folder tools/release_dists.py build wrote")
    parser.add_argument("--lock", type=Path, default=ROOT / "uv.lock", help="the lockfile (default: this checkout's)")
    parser.add_argument("--out", type=Path, required=True, help="where to write it, outside the repository")
    parser.add_argument(
        "--url-base", help="the URL of baton's wheels (default: the release's GitHub URL), such as file:///…/dist"
    )
    arguments = parser.parse_args(argv)
    out: Path = arguments.out
    try:
        cli, baton, others = _parts(arguments.dist.resolve(), arguments.lock, arguments.url_base)
    except FormulaError as error:
        sys.stderr.write(f"formula: {error}\n")
        return 1
    text = _text(cli, baton, others)
    if out.is_file() and out.read_text(encoding="utf-8") == text:
        sys.stdout.write(f"formula: {out} is current\n")
        return 0
    out.write_text(text, encoding="utf-8", newline="\n")
    version = cli.url.rsplit("/", 1)[1].split("-")[1]
    sys.stdout.write(
        f"formula: wrote {out}: {CLI} {version}, {len(baton)} baton wheels and {len(others)} packages from uv.lock\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
