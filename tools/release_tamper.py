"""Write the CLI's requirements file with every hash of one package changed, for the release's refusal checks.

The release's install scripts install the CLI with ``uv pip install --require-hashes --only-binary :all:`` from the
requirements file tools/export_requirements.py writes (ADR 0054). The installer tests prove that a file whose hash
differs stops the install and keeps the current one: their input is this tool's output, the same file, byte for
byte, except that every SHA-256 of one package is zeros. The tests change the CLI's own wheel, which the file names
by the release's URL, and httpx, which comes from PyPI, so both sources are checked.

Package names compare as pip compares them (``Firefly_Baton.CLI`` is ``firefly-baton-cli``); a pin whose name only
starts with the package's (``httpx-sse`` for ``httpx``) stays as it is.

Usage:
  python3 tools/release_tamper.py REQUIREMENTS PACKAGE --out FILE
  It prints the pins it changed, such as ``httpx==0.29.0`` or ``firefly-baton-cli @ <its wheel's URL>``.
Exit codes: 0 written; 1 refused (REQUIREMENTS pins no hash of PACKAGE, so the check would prove nothing; nothing is
written); 2 a wrong argument.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ZERO = "0" * 64
"""The hash every file of the package gets: no file has it, so an installer that checks hashes refuses each one."""

_PIN = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(?:==(?P<version>[^\s;\\]+)| @ (?P<url>[^\s;\\]+))")
_HASH = re.compile(r"(?<=--hash=sha256:)[0-9a-f]{64}")


class TamperError(Exception):
    """A reason the file cannot be written; the message says what is wrong."""


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def tamper(text: str, package: str) -> tuple[str, list[str]]:
    """``text`` with every hash of ``package``'s pins set to zeros, and those pins (``name==version``)."""
    lines: list[str] = []
    pins: list[str] = []
    changed = 0
    inside = False
    for line in text.splitlines(keepends=True):
        if not line[:1].isspace():  # a pin or a comment starts at the first column; its hashes and notes are indented
            found = _PIN.match(line)
            inside = found is not None and _canonical(found["name"]) == _canonical(package)
            if found is not None and inside:
                pins.append(
                    f"{found['name']} @ {found['url']}" if found["url"] else f"{found['name']}=={found['version']}"
                )
        if inside:
            line, count = _HASH.subn(ZERO, line)
            changed += count
        lines.append(line)
    if changed == 0:
        raise TamperError(f"the file pins no hash of {package}: name a package it pins with its hashes")
    return "".join(lines), pins


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("requirements", type=Path, help="the file tools/export_requirements.py wrote")
    parser.add_argument("package", help="the package whose hashes change, such as firefly-baton-cli or httpx")
    parser.add_argument("--out", type=Path, required=True, help="the file to write")
    arguments = parser.parse_args(argv)
    try:
        text, pins = tamper(arguments.requirements.read_text(encoding="utf-8"), arguments.package)
    except TamperError as error:
        print(f"release_tamper: {error}", file=sys.stderr)
        return 1
    arguments.out.write_text(text, encoding="utf-8", newline="\n")
    print(f"release_tamper: wrote {arguments.out}: every hash of {', '.join(pins)} is zeros")
    return 0


if __name__ == "__main__":
    sys.exit(main())
