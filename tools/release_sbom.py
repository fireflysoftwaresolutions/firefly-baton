"""Add the console's npm packages to the server image's SBOM, so it lists what the console and the live board bundle.

syft reads the image, which holds the console (``/app/console``) and the live board (``/app/mcp-app``) as built
files, not as npm packages: its SBOM lists none of the packages their scripts bundle. This script reads
``console/package-lock.json`` (lockfile version 2 or 3) and takes the packages a production install holds: every
entry not marked ``dev`` or ``devOptional``, which is the ``dependencies`` of package.json and what they need. It
writes them into the image's SPDX 2 document:

- one package for the console, which every element the document describes (the image) ``CONTAINS``;
- one package per npm package, with its version, purl, download location, checksum (from the lockfile's integrity)
  and declared license, which the console or the package that needs it ``DEPENDS_ON``, resolved as Node resolves a
  name (the nearest ``node_modules`` first);
- ``Tool: firefly-baton-release-sbom`` among the document's creators.

The image's own packages and relationships are kept as they are. The script refuses an image SBOM that is not SPDX
2, describes nothing, or already holds the console, and a lockfile without its ``packages`` table; it checks that
every SPDX id of the result is unique and that every relationship names an element of the document.

Usage: python3 tools/release_sbom.py IMAGE_SBOM --out MERGED [--lockfile console/package-lock.json]
Exit codes: 0 written, 1 an input is wrong (the message says which), 2 a wrong argument.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
LOCKFILE = ROOT / "console" / "package-lock.json"
CREATOR = "Tool: firefly-baton-release-sbom"
NOASSERTION = "NOASSERTION"
CONSOLE_COMMENT = (
    "The console and the live board the image serves from /app/console and /app/mcp-app, built from "
    "console/package-lock.json; its packages are the lockfile's production entries."
)
# The lockfile's integrity algorithms, as SPDX names them.
_ALGORITHMS = {"sha1": "SHA1", "sha256": "SHA256", "sha384": "SHA384", "sha512": "SHA512"}
# A license expression of SPDX identifiers (``MIT``, ``(MIT OR Apache-2.0)``, ``GPL-2.0-only WITH x``); anything
# else (``SEE LICENSE IN …``, ``UNLICENSED``) is declared NOASSERTION.
_LICENSE_ID = r"(?:LicenseRef-)?[A-Za-z0-9][A-Za-z0-9.+-]*"
_LICENSE = re.compile(rf"^\(*{_LICENSE_ID}\)*(?:\s+(?:AND|OR|WITH)\s+\(*{_LICENSE_ID}\)*)*$")
_NOT_LICENSES = {"UNLICENSED", "UNKNOWN", "NONE"}
_ID_CHARACTERS = re.compile(r"[^A-Za-z0-9.-]+")


class SbomError(Exception):
    """An input of the merge is wrong; the message says which and how to fix it."""


@dataclass(frozen=True)
class NpmPackage:
    """One production entry of the lockfile: where it is installed, what it is, and what it needs."""

    path: str
    name: str
    version: str
    resolved: str | None
    integrity: str | None
    license: str | None
    needs: tuple[tuple[str, bool], ...]  # (name, required): optional and peer dependencies may be absent

    @property
    def purl(self) -> str:
        return f"pkg:npm/{quote(self.name, safe='/')}@{quote(self.version, safe='')}"


def _entries(lockfile: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    packages = lockfile.get("packages")
    if not isinstance(packages, dict) or "" not in packages:
        version = lockfile.get("lockfileVersion")
        raise SbomError(
            f"the lockfile (lockfileVersion {version!r}) has no packages table with its root entry; "
            "write it again with npm 7 or later (npm install --package-lock-only)"
        )
    return cast(dict[str, dict[str, Any]], packages)


def _needs(entry: Mapping[str, Any]) -> tuple[tuple[str, bool], ...]:
    needs = [(name, True) for name in sorted(entry.get("dependencies") or {})]
    needs += [(name, False) for name in sorted(entry.get("optionalDependencies") or {})]
    needs += [(name, False) for name in sorted(entry.get("peerDependencies") or {})]
    return tuple(needs)


def npm_packages(lockfile: Mapping[str, Any]) -> list[NpmPackage]:
    """The lockfile's production packages, in install path order."""
    found: list[NpmPackage] = []
    for path, entry in sorted(_entries(lockfile).items()):
        if not path or entry.get("dev") or entry.get("devOptional") or entry.get("link"):
            continue
        name = entry.get("name") or path.rsplit("node_modules/", 1)[-1]
        version = entry.get("version")
        if not isinstance(version, str) or not version:
            raise SbomError(f"the lockfile entry {path} has no version; write the lockfile again")
        found.append(
            NpmPackage(
                path=path,
                name=str(name),
                version=version,
                resolved=entry.get("resolved"),
                integrity=entry.get("integrity"),
                license=entry.get("license") if isinstance(entry.get("license"), str) else None,
                needs=_needs(entry),
            )
        )
    return found


def resolve(path: str, name: str, installed: Iterable[str]) -> str | None:
    """Where Node finds ``name`` required from the package at ``path`` (``""``, the root): the nearest node_modules."""
    paths = set(installed)
    base = path
    while True:
        candidate = f"{base}/node_modules/{name}" if base else f"node_modules/{name}"
        if candidate in paths:
            return candidate
        if not base:
            return None
        cut = base.rfind("/node_modules/")
        base = base[:cut] if cut >= 0 else ""


def checksums(integrity: str | None) -> list[dict[str, str]]:
    """The SPDX checksums of a Subresource Integrity value (``sha512-<base64>``, several separated by spaces)."""
    found: list[dict[str, str]] = []
    for token in (integrity or "").split():
        algorithm, _, digest = token.partition("-")
        name = _ALGORITHMS.get(algorithm.lower())
        if name is None:
            continue
        try:
            value = base64.b64decode(digest, validate=True).hex()
        except (binascii.Error, ValueError) as error:
            raise SbomError(f"the lockfile integrity {token!r} is not base64; write the lockfile again") from error
        found.append({"algorithm": name, "checksumValue": value})
    return found


def declared_license(value: str | None) -> str:
    """The license the package declares as an SPDX expression, or NOASSERTION."""
    text = (value or "").strip()
    if not text or text.upper() in _NOT_LICENSES or not _LICENSE.match(text):
        return NOASSERTION
    return text


def _id_part(text: str) -> str:
    return _ID_CHARACTERS.sub("-", text).strip("-") or "x"


def _unique_id(base: str, taken: set[str]) -> str:
    candidate, number = base, 1
    while candidate in taken:
        number += 1
        candidate = f"{base}-{number}"
    taken.add(candidate)
    return candidate


def _spdx_package(package: NpmPackage, spdx_id: str) -> dict[str, Any]:
    document: dict[str, Any] = {
        "name": package.name,
        "SPDXID": spdx_id,
        "versionInfo": package.version,
        "downloadLocation": package.resolved or NOASSERTION,
        "filesAnalyzed": False,
        "licenseConcluded": NOASSERTION,
        "licenseDeclared": declared_license(package.license),
        "copyrightText": NOASSERTION,
        "primaryPackagePurpose": "LIBRARY",
        "externalRefs": [
            {"referenceCategory": "PACKAGE-MANAGER", "referenceType": "purl", "referenceLocator": package.purl}
        ],
    }
    sums = checksums(package.integrity)
    if sums:
        document["checksums"] = sums
    return document


def _elements(document: Mapping[str, Any], section: str) -> list[dict[str, Any]]:
    """A list section of an SPDX document (packages, files, snippets, relationships); empty when it has none."""
    found = document.get(section)
    return cast(list[dict[str, Any]], found) if isinstance(found, list) else []


def _ids(document: Mapping[str, Any]) -> list[str]:
    ids = [str(document.get("SPDXID", ""))]
    for section in ("packages", "files", "snippets"):
        ids += [str(element.get("SPDXID", "")) for element in _elements(document, section)]
    return ids


def described(document: Mapping[str, Any]) -> list[str]:
    """The elements the document describes: its documentDescribes and its DESCRIBES relationships."""
    own = document.get("SPDXID")
    found = [str(element) for element in cast(list[Any], document.get("documentDescribes") or [])]
    found += [
        str(relationship.get("relatedSpdxElement"))
        for relationship in _elements(document, "relationships")
        if relationship.get("spdxElementId") == own and relationship.get("relationshipType") == "DESCRIBES"
    ]
    return list(dict.fromkeys(found))


def problems(document: Mapping[str, Any]) -> list[str]:
    """What breaks the document: a repeated SPDX id, or a relationship naming no element of it."""
    ids = _ids(document)
    found = [f"the SPDX id {spdx_id} is used twice" for spdx_id in sorted({i for i in ids if ids.count(i) > 1})]
    known = set(ids) | {NOASSERTION, "NONE"}
    for relationship in _elements(document, "relationships"):
        for end in (relationship.get("spdxElementId"), relationship.get("relatedSpdxElement")):
            if end not in known and not str(end).startswith("DocumentRef-"):
                found.append(f"a {relationship.get('relationshipType')} relationship names {end}, which is not here")
    return found


def merge(image: Mapping[str, Any], lockfile: Mapping[str, Any]) -> dict[str, Any]:
    """The image SBOM with the console and its production npm packages added."""
    if not str(image.get("spdxVersion", "")).startswith("SPDX-2.") or not isinstance(image.get("packages"), list):
        raise SbomError("the image SBOM is not an SPDX 2 JSON document with packages; write it with syft -o spdx-json")
    roots = described(image)
    if not roots:
        raise SbomError("the image SBOM describes no element (no DESCRIBES relationship); write it with syft again")
    if any(package.get("comment") == CONSOLE_COMMENT for package in image["packages"]):
        raise SbomError("the image SBOM already holds the console's packages; merge into syft's own output")
    entries = _entries(lockfile)
    packages = npm_packages(lockfile)
    if not packages:
        raise SbomError("the lockfile has no production package; check console/package.json's dependencies")
    root = entries[""]
    taken = set(_ids(image))
    console = NpmPackage(
        path="",
        name=str(root.get("name") or lockfile.get("name") or "console"),
        version=str(root.get("version") or lockfile.get("version") or NOASSERTION),
        resolved=None,
        integrity=None,
        license=root.get("license") if isinstance(root.get("license"), str) else None,
        needs=_needs(root),
    )
    ids = {"": _unique_id(f"SPDXRef-Package-npm-{_id_part(console.name)}-{_id_part(console.version)}", taken)}
    for package in packages:
        ids[package.path] = _unique_id(
            f"SPDXRef-Package-npm-{_id_part(package.name)}-{_id_part(package.version)}", taken
        )
    console_package = {
        **_spdx_package(console, ids[""]),
        "primaryPackagePurpose": "APPLICATION",
        "comment": CONSOLE_COMMENT,
    }
    relationships = [
        {"spdxElementId": element, "relatedSpdxElement": ids[""], "relationshipType": "CONTAINS"} for element in roots
    ]
    for package in (console, *packages):
        for name, required in package.needs:
            target = resolve(package.path, name, ids)
            if target is None:
                if required:
                    raise SbomError(
                        f"{package.path or 'the console'} needs {name}, which the lockfile does not install"
                    )
                continue
            relationships.append(
                {
                    "spdxElementId": ids[package.path],
                    "relatedSpdxElement": ids[target],
                    "relationshipType": "DEPENDS_ON",
                }
            )
    merged = dict(image)
    merged["packages"] = [*image["packages"], console_package, *(_spdx_package(p, ids[p.path]) for p in packages)]
    merged["relationships"] = [*(image.get("relationships") or []), *relationships]
    creation = dict(cast(Mapping[str, Any], image.get("creationInfo") or {}))
    creation["creators"] = [*(creation.get("creators") or []), CREATOR]
    merged["creationInfo"] = creation
    broken = problems(merged)
    if broken:
        raise SbomError("the merged SBOM is not consistent: " + "; ".join(broken))
    return merged


def _read_json(path: Path, what: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise SbomError(f"{what} {path} does not exist") from error
    except (OSError, json.JSONDecodeError) as error:
        raise SbomError(f"{what} {path} is not readable JSON ({error})") from error
    if not isinstance(value, dict):
        raise SbomError(f"{what} {path} is not a JSON object")
    return cast(dict[str, Any], value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("image", type=Path, metavar="IMAGE_SBOM", help="syft's SPDX JSON of the server image")
    parser.add_argument("--out", type=Path, required=True, help="where the merged SPDX JSON goes")
    parser.add_argument("--lockfile", type=Path, default=LOCKFILE, help="the console's package-lock.json")
    arguments = parser.parse_args(argv)
    try:
        image = _read_json(arguments.image, "the image SBOM")
        merged = merge(image, _read_json(arguments.lockfile, "the lockfile"))
    except SbomError as error:
        print(f"release_sbom: {error}", file=sys.stderr)
        return 1
    arguments.out.write_text(json.dumps(merged) + "\n", encoding="utf-8")
    added = len(merged["packages"]) - len(image["packages"])
    print(f"release_sbom: {arguments.out}: the console and {added - 1} npm packages added to the image's SBOM")
    return 0


if __name__ == "__main__":
    sys.exit(main())
