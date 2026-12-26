"""The image SBOM with the console's npm packages: what tools/release_sbom.py adds, keeps and refuses.

The tests merge a small lockfile into a small syft-like SPDX document and assert the packages, their fields and their
relationships; then they merge the console's own lockfile, whose production packages must be package.json's
dependencies and never its development tools.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from tools.release_sbom import CREATOR, LOCKFILE, SbomError, main, merge, problems

IMAGE_ROOT = "SPDXRef-DocumentRoot-Image-server-image.tar"
B_TARBALL = b"the tarball of @scope/b 2.0.0"
B_INTEGRITY = "sha512-" + base64.b64encode(hashlib.sha512(B_TARBALL).digest()).decode()


def _image() -> dict[str, Any]:
    return {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": "server-image.tar",
        "documentNamespace": "https://anchore.com/syft/file/server-image.tar-5f0c",
        "creationInfo": {
            "creators": ["Organization: Anchore, Inc", "Tool: syft-1.57.2"],
            "created": "2026-12-22T00:00Z",
        },
        "packages": [
            {"name": "server-image.tar", "SPDXID": IMAGE_ROOT, "downloadLocation": "NOASSERTION"},
            {"name": "pyyaml", "SPDXID": "SPDXRef-Package-python-pyyaml-1", "versionInfo": "6.0.3"},
            # syft's id for another package that the console's c 1.0.0 would get: the merge must not reuse it.
            {"name": "c", "SPDXID": "SPDXRef-Package-npm-c-1.0.0", "versionInfo": "1.0.0"},
        ],
        "relationships": [
            {"spdxElementId": "SPDXRef-DOCUMENT", "relatedSpdxElement": IMAGE_ROOT, "relationshipType": "DESCRIBES"},
            {
                "spdxElementId": IMAGE_ROOT,
                "relatedSpdxElement": "SPDXRef-Package-python-pyyaml-1",
                "relationshipType": "CONTAINS",
            },
        ],
    }


def _lockfile() -> dict[str, Any]:
    return {
        "name": "console",
        "version": "0.0.0",
        "lockfileVersion": 3,
        "packages": {
            "": {
                "name": "console",
                "version": "0.0.0",
                "dependencies": {"a": "^1.0.0", "@scope/b": "^2.0.0"},
                "devDependencies": {"builder": "^9.0.0"},
            },
            "node_modules/a": {
                "version": "1.4.0",
                "resolved": "https://registry.npmjs.org/a/-/a-1.4.0.tgz",
                "license": "(MIT OR Apache-2.0)",
                "dependencies": {"c": "^2.0.0"},
                "peerDependencies": {"@scope/b": "^2.0.0"},
                "optionalDependencies": {"fsevents": "^2.0.0"},
            },
            "node_modules/a/node_modules/c": {"version": "2.1.0", "license": "ISC"},
            "node_modules/c": {"version": "1.0.0", "license": "SEE LICENSE IN LICENSE.md"},
            "node_modules/@scope/b": {
                "version": "2.0.0",
                "resolved": "https://registry.npmjs.org/@scope/b/-/b-2.0.0.tgz",
                "integrity": B_INTEGRITY,
                "license": "MIT",
                "dependencies": {"c": "^1.0.0"},
            },
            "node_modules/builder": {"version": "9.0.0", "dev": True, "license": "MIT", "dependencies": {"d": "*"}},
            "node_modules/d": {"version": "3.0.0", "devOptional": True, "license": "MIT"},
        },
    }


def _added(merged: dict[str, Any]) -> dict[str, dict[str, Any]]:
    kept = {package["SPDXID"] for package in _image()["packages"]}
    return {f"{p['name']}@{p['versionInfo']}": p for p in merged["packages"] if p["SPDXID"] not in kept}


def _edges(merged: dict[str, Any], kind: str) -> set[tuple[str, str]]:
    names = {p["SPDXID"]: f"{p['name']}@{p.get('versionInfo', '')}" for p in merged["packages"]}
    return {
        (names[r["spdxElementId"]], names[r["relatedSpdxElement"]])
        for r in merged["relationships"]
        if r["relationshipType"] == kind and r["spdxElementId"] in names
    }


def test_the_production_packages_of_the_lockfile_join_the_image_and_the_development_ones_do_not() -> None:
    merged = merge(_image(), _lockfile())

    assert sorted(_added(merged)) == ["@scope/b@2.0.0", "a@1.4.0", "c@1.0.0", "c@2.1.0", "console@0.0.0"]
    assert merged["creationInfo"]["creators"][-1] == CREATOR


def test_each_npm_package_carries_its_purl_download_checksum_and_declared_license() -> None:
    added = _added(merge(_image(), _lockfile()))

    b = added["@scope/b@2.0.0"]
    assert b["externalRefs"] == [
        {
            "referenceCategory": "PACKAGE-MANAGER",
            "referenceType": "purl",
            "referenceLocator": "pkg:npm/%40scope/b@2.0.0",
        }
    ]
    assert b["downloadLocation"] == "https://registry.npmjs.org/@scope/b/-/b-2.0.0.tgz"
    assert b["checksums"] == [{"algorithm": "SHA512", "checksumValue": hashlib.sha512(B_TARBALL).hexdigest()}]
    assert b["licenseDeclared"] == "MIT"
    assert added["a@1.4.0"]["licenseDeclared"] == "(MIT OR Apache-2.0)"
    assert added["c@1.0.0"]["licenseDeclared"] == "NOASSERTION"  # not an SPDX expression
    assert added["c@2.1.0"]["downloadLocation"] == "NOASSERTION"
    assert "checksums" not in added["c@2.1.0"]
    assert added["console@0.0.0"]["primaryPackagePurpose"] == "APPLICATION"


def test_the_image_contains_the_console_whose_packages_resolve_as_node_resolves_them() -> None:
    merged = merge(_image(), _lockfile())

    assert _edges(merged, "CONTAINS") == {
        ("server-image.tar@", "pyyaml@6.0.3"),
        ("server-image.tar@", "console@0.0.0"),
    }
    assert _edges(merged, "DEPENDS_ON") == {
        ("console@0.0.0", "a@1.4.0"),
        ("console@0.0.0", "@scope/b@2.0.0"),
        ("a@1.4.0", "c@2.1.0"),  # its own node_modules first
        ("a@1.4.0", "@scope/b@2.0.0"),  # a peer, found at the top; the absent optional fsevents is left out
        ("@scope/b@2.0.0", "c@1.0.0"),
    }


def test_the_images_own_packages_and_relationships_are_kept_and_its_ids_are_not_reused() -> None:
    image = _image()
    merged = merge(image, _lockfile())

    assert merged["packages"][: len(image["packages"])] == image["packages"]
    assert merged["relationships"][: len(image["relationships"])] == image["relationships"]
    assert _added(merged)["c@1.0.0"]["SPDXID"] != "SPDXRef-Package-npm-c-1.0.0"
    assert problems(merged) == []
    assert image == _image()  # the input document is not changed


def test_a_relationship_to_an_element_the_document_lacks_or_a_repeated_id_is_a_problem() -> None:
    image = _image()
    image["packages"].append({"name": "again", "SPDXID": IMAGE_ROOT})
    image["relationships"].append(
        {"spdxElementId": IMAGE_ROOT, "relatedSpdxElement": "SPDXRef-gone", "relationshipType": "CONTAINS"}
    )

    assert problems(image) == [
        f"the SPDX id {IMAGE_ROOT} is used twice",
        "a CONTAINS relationship names SPDXRef-gone, which is not here",
    ]


def test_an_image_sbom_that_is_not_spdx_describes_nothing_or_holds_the_console_already_is_refused() -> None:
    with pytest.raises(SbomError, match="not an SPDX 2 JSON document"):
        merge({"bomFormat": "CycloneDX", "components": []}, _lockfile())
    nothing = _image()
    nothing["relationships"] = nothing["relationships"][1:]
    with pytest.raises(SbomError, match="describes no element"):
        merge(nothing, _lockfile())
    with pytest.raises(SbomError, match="already holds the console"):
        merge(merge(_image(), _lockfile()), _lockfile())


def test_a_lockfile_without_its_packages_table_or_missing_a_required_package_is_refused() -> None:
    with pytest.raises(SbomError, match="lockfileVersion 1"):
        merge(_image(), {"lockfileVersion": 1, "dependencies": {}})
    broken = _lockfile()
    del broken["packages"]["node_modules/c"]
    with pytest.raises(SbomError, match="node_modules/@scope/b needs c, which the lockfile does not install"):
        merge(_image(), broken)


def test_the_consoles_lockfile_adds_the_runtime_dependencies_of_package_json_and_no_development_tool() -> None:
    manifest = json.loads((LOCKFILE.parent / "package.json").read_text(encoding="utf-8"))
    merged = merge(_image(), json.loads(LOCKFILE.read_text(encoding="utf-8")))
    names = {package["name"] for package in _added(merged).values()}

    assert set(manifest["dependencies"]) <= names
    assert not (set(manifest["devDependencies"]) - set(manifest["dependencies"])) & names


def test_the_command_writes_the_merged_sbom_and_exits_1_on_a_wrong_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "image.spdx.json").write_text(json.dumps(_image()), encoding="utf-8")
    (tmp_path / "package-lock.json").write_text(json.dumps(_lockfile()), encoding="utf-8")
    arguments = [str(tmp_path / "image.spdx.json"), "--lockfile", str(tmp_path / "package-lock.json")]

    assert main([*arguments, "--out", str(tmp_path / "merged.spdx.json")]) == 0
    assert "the console and 4 npm packages added" in capsys.readouterr().out
    written = json.loads((tmp_path / "merged.spdx.json").read_text(encoding="utf-8"))
    assert written == merge(_image(), _lockfile())

    (tmp_path / "image.spdx.json").write_text(json.dumps(copy.deepcopy(_lockfile())), encoding="utf-8")
    assert main([*arguments, "--out", str(tmp_path / "again.spdx.json")]) == 1
    assert "not an SPDX 2 JSON document" in capsys.readouterr().err
    assert not (tmp_path / "again.spdx.json").exists()
