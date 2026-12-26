"""Check what each wheel and sdist of a release holds, and the metadata it carries, before anything is published.

tools/release_dists.py checks that a release's folder holds exactly its eight files, with their pins. This checks
what is inside each of them, because a file of a published release can never be replaced (immutable releases,
ADR 0054): a wrong file is followed by a new patch release.

1. **The license and the notice:** a wheel carries ``<name>-<version>.dist-info/licenses/LICENSE`` and
   ``…/licenses/NOTICE``, an sdist ``LICENSE`` and ``NOTICE`` at its top: the copies of the root files that
   tools/build_integrations.py writes beside each package's ``pyproject.toml``, whose ``license-files`` name both.
2. **No tests and no caches in a wheel:** no ``tests`` or ``test`` folder, ``test_*.py``, ``*_test.py`` or
   ``conftest.py``; no ``__pycache__`` or ``.pyc`` file.
3. **No secrets, in a wheel or an sdist:** no file of a secret's kind (``.env``, ``.pypirc``, ``.netrc``, ``*.pem``,
   ``*.key``, an SSH private key such as ``id_ed25519``), and no file whose text holds a private key or a token:
   baton's, GitHub's, PyPI's, AWS's, Anthropic's or OpenAI's. A pattern that only describes a token, such as the
   regular expressions the CLI redacts with, is not one.
4. **The version is the tag's:** the metadata's ``Version`` is the release the tag names (``v26.12.0`` → ``26.12.0``).
5. **The metadata installers and people read:** a summary, the license expression, ``Requires-Python``
   ``>=3.11`` (ADR 0022), project URLs, the classifiers for macOS, Windows, Linux and Python 3.11, and a Markdown
   description (the README) with no relative link: the description travels inside the file, without the repository
   around it, so such a link leads nowhere.

Each problem is one line that names the file and the fix. The release workflow runs it after
``tools/release_dists.py check``, with the runner's python3: it needs the standard library only.

Usage:
  python3 tools/check_packaging.py DIST v26.12.0
Exit codes: 0 every file is fit to publish; 1 a problem (each is printed with its fix); 2 a wrong argument: DIST is
not a folder of distributions, or the tag names no release.
"""

from __future__ import annotations

import argparse
import email.message
import email.parser
import re
import sys
import tarfile
import zipfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

if __package__ in (None, ""):  # run as a script: put the repository root on the path, for `tools.*`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.release_version import ReleaseError, parse_tag

ROOT = Path(__file__).resolve().parents[1]
LICENSE = "LICENSE"
NOTICE = "NOTICE"
# What every wheel and sdist carries as its license files (Apache-2.0 section 4(d) has a NOTICE travel with the work).
LICENSE_FILES = (LICENSE, NOTICE)
PYTHON_FLOOR = ">=3.11"
CLASSIFIERS = (
    "Operating System :: MacOS",
    "Operating System :: Microsoft :: Windows",
    "Operating System :: POSIX :: Linux",
    "Programming Language :: Python :: 3.11",
)
LICENSE_FIX = (
    f'add license-files = ["{LICENSE}", "{NOTICE}"] to pyproject.toml and run tools/build_integrations.py, which '
    "copies both beside it"
)
# Files larger than this are not read for tokens: no file of the client packages comes near it.
TEXT_LIMIT = 4 * 1024 * 1024

_SECRET_NAMES = frozenset({".env", ".pypirc", ".netrc", ".npmrc", ".git-credentials", "credentials.json"})
_SECRET_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"})
_SSH_KEY = re.compile(r"^id_(?:rsa|dsa|ecdsa|ed25519)(?:_sk)?$")
# Each pattern needs the token's own characters where a describing pattern has a ``[`` or a ``{``, so the source of
# a redaction rule never matches; a private key needs its base64 body after the header line. A line break is a real
# one, or the two characters backslash and n of a key inside a JSON or Python string; an encrypted PEM key has its
# headers (``Proc-Type: 4,ENCRYPTED``, ``DEK-Info: …``) and a blank line before the body.
_BREAK = r"(?:\r?\n|(?:\\r)?\\n)"
_PEM_HEADER = rf"[A-Za-z][A-Za-z-]*: [^\r\n\\]*{_BREAK}"
_TOKENS = (
    (
        "a private key",
        re.compile(
            rf"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----{_BREAK}(?:{_PEM_HEADER})*(?:{_BREAK})?[A-Za-z0-9+/=]{{16,}}"
        ),
    ),
    ("a baton token", re.compile(r"\bbtn_[a-z]{3}_[0-9A-Za-z]{43}_[0-9A-Za-z]{6}\b")),
    ("a GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{80,})")),
    ("a PyPI token", re.compile(r"\bpypi-AgE[A-Za-z0-9_-]{50,}")),
    ("an AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("an Anthropic key", re.compile(r"\bsk-ant-[a-z]+\d{2}-[A-Za-z0-9_-]{80,}")),
    # A project, service account or admin key, or a legacy key, whose middle is T3BlbkFJ ("OpenAI" in base64).
    (
        "an OpenAI key",
        re.compile(r"\bsk-(?:(?:proj|svcacct|admin)-[A-Za-z0-9_-]{40,}|[A-Za-z0-9]{16,}T3BlbkFJ[A-Za-z0-9]{16,})"),
    ),
)
# Markdown links and images, and the src, srcset and href of raw HTML such as a <picture>.
_LINKS = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)|\b(?:src|srcset|href)=\"([^\"\s]+)")
_FOLLOWED = ("https://", "http://", "mailto:", "#")


def _members_of_wheel(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as wheel:
        return {info.filename: wheel.read(info) for info in wheel.infolist() if not info.is_dir()}


def _members_of_sdist(path: Path) -> dict[str, bytes]:
    """The sdist's files, named below its top folder (``src/baton_cli/main.py``); never extracted to disk."""
    members: dict[str, bytes] = {}
    with tarfile.open(path) as sdist:
        for member in sdist.getmembers():
            if not member.isfile():
                continue
            handle = sdist.extractfile(member)
            if handle is not None:
                parts = PurePosixPath(member.name).parts
                members["/".join(parts[1:]) if len(parts) > 1 else member.name] = handle.read()
    return members


def _is_test(name: str) -> bool:
    path = PurePosixPath(name)
    return (
        bool({"tests", "test"} & set(path.parts[:-1]))
        or path.name == "conftest.py"
        or (path.suffix == ".py" and (path.name.startswith("test_") or path.stem.endswith("_test")))
    )


def _is_cache(name: str) -> bool:
    path = PurePosixPath(name)
    return "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo")


def _is_secret_file(name: str) -> bool:
    path = PurePosixPath(name)
    return (
        path.name in _SECRET_NAMES
        or path.name.startswith(".env.")
        or path.suffix in _SECRET_SUFFIXES
        or bool(_SSH_KEY.match(path.name))
    )


def _tokens(data: bytes) -> Iterator[str]:
    if len(data) > TEXT_LIMIT or b"\x00" in data:
        return
    text = data.decode("utf-8", errors="replace")
    for kind, pattern in _TOKENS:
        if pattern.search(text):
            yield kind


def _content_problems(file: str, members: dict[str, bytes]) -> list[str]:
    found: list[str] = []
    for name, data in sorted(members.items()):
        if _is_secret_file(name):
            found.append(f"{file}: {name} is a secret's kind of file; remove it and rotate it if it was ever real")
            continue
        found += [f"{file}: {name} holds {kind}; remove it, rotate it, and build again" for kind in _tokens(data)]
    return found


def _metadata_problems(file: str, metadata: email.message.Message, version: str) -> list[str]:
    found: list[str] = []
    stated = metadata.get("Version")
    if stated != version:
        found.append(
            f"{file}: its metadata says version {stated}, the tag says {version}; run "
            f"tools/release_version.py set {version} and build again"
        )
    if not (metadata.get("Summary") or "").strip():
        found.append(f"{file}: no summary; set description in pyproject.toml")
    if not metadata.get("License-Expression"):
        found.append(f'{file}: no license expression; set license = "Apache-2.0" in pyproject.toml')
    requires = metadata.get("Requires-Python") or ""
    if PYTHON_FLOOR not in (spec.strip() for spec in requires.split(",")):
        found.append(
            f"{file}: requires Python {requires or 'with no floor'}; the clients run on 3.11 and later "
            f'(requires-python = "{PYTHON_FLOOR}")'
        )
    if not metadata.get_all("Project-URL"):
        found.append(f"{file}: no project URLs; add [project.urls] with the repository")
    classifiers = set(metadata.get_all("Classifier") or [])
    found += [f"{file}: no classifier {classifier}" for classifier in CLASSIFIERS if classifier not in classifiers]
    kind = metadata.get("Description-Content-Type") or ""
    description = str(metadata.get_payload() or "")
    if not kind.startswith("text/markdown") or not description.strip():
        found.append(f'{file}: its description is {kind or "missing"}, not Markdown; set readme = "README.md"')
    for match in _LINKS.finditer(description):
        target = match[1] or match[2]
        if not target.startswith(_FOLLOWED):
            found.append(
                f"{file}: its description links to {target}, which leads nowhere outside the repository; link to "
                "the file on GitHub"
            )
    return found


def _wheel_problems(path: Path, version: str) -> list[str]:
    members = _members_of_wheel(path)
    infos = sorted(name.removesuffix("/METADATA") for name in members if re.match(r"^[^/]+\.dist-info/METADATA$", name))
    if not infos:
        return [f"{path.name}: no METADATA in a .dist-info folder; build it with uv build"]
    info = infos[0]
    found: list[str] = []
    found += [
        f"{path.name}: no {info}/licenses/{name}; {LICENSE_FIX}"
        for name in LICENSE_FILES
        if f"{info}/licenses/{name}" not in members
    ]
    found += [
        f"{path.name}: ships tests ({name}); keep tests outside the package's src"
        for name in sorted(members)
        if _is_test(name)
    ]
    found += [
        f"{path.name}: ships compiled caches ({name}); build from a clean checkout"
        for name in sorted(members)
        if _is_cache(name)
    ]
    found += _content_problems(path.name, members)
    metadata = email.parser.BytesParser().parsebytes(members[f"{info}/METADATA"])
    return found + _metadata_problems(path.name, metadata, version)


def _sdist_problems(path: Path, version: str) -> list[str]:
    members = _members_of_sdist(path)
    top = path.name.removesuffix(".tar.gz")
    found: list[str] = []
    found += [f"{path.name}: no {top}/{name}; {LICENSE_FIX}" for name in LICENSE_FILES if name not in members]
    found += _content_problems(path.name, members)
    if "PKG-INFO" not in members:
        return [*found, f"{path.name}: no {top}/PKG-INFO; build it with uv build"]
    metadata = email.parser.BytesParser().parsebytes(members["PKG-INFO"])
    return found + _metadata_problems(path.name, metadata, version)


def distributions(dist: Path) -> list[Path]:
    """The wheels and sdists in ``dist``, by name; other files, such as the ``.gitignore`` uv writes, are not."""
    return sorted(path for path in dist.iterdir() if path.is_file() and path.name.endswith((".whl", ".tar.gz")))


def problems(dist: Path, version: str) -> list[str]:
    """Every reason a wheel or sdist in ``dist`` is not fit to publish as ``version``."""
    found: list[str] = []
    for path in distributions(dist):
        found += _wheel_problems(path, version) if path.name.endswith(".whl") else _sdist_problems(path, version)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dist", type=Path, metavar="DIST", help="the folder tools/release_dists.py build wrote")
    parser.add_argument("tag", help="the release tag, such as v26.12.0")
    arguments = parser.parse_args(argv)
    dist: Path = arguments.dist.resolve()
    try:
        version = parse_tag(arguments.tag).version
    except ReleaseError as error:
        print(f"check_packaging: {error}", file=sys.stderr)
        return 2
    if not dist.is_dir() or not distributions(dist):
        state = "holds no wheel or sdist" if dist.is_dir() else "is not a folder"
        print(f"check_packaging: {dist} {state}; build them with tools/release_dists.py build", file=sys.stderr)
        return 2
    found = problems(dist, version)
    for problem in found:
        print(problem)
    if found:
        counted = f"{len(found)} problem{'' if len(found) == 1 else 's'}"
        print(f"check_packaging: {counted} in {dist}; nothing of it may be published")
        return 1
    count = len(distributions(dist))
    print(f"check_packaging: the {count} file{'' if count == 1 else 's'} in {dist} are fit to publish as {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
