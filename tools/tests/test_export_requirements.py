"""The CLI's hashed requirements file: what uv.lock pins for the CLI and its extras, each package with its hashes.

The tests run the real export (``uv export --frozen`` reads uv.lock and nothing else) with wheels written here, and
compare the file with uv.lock read on its own: the same packages at the same versions with the same hashes, so the
file a release publishes lets an installer take exactly the files the release was tested with.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest

from tools.export_requirements import FILE, ExportError, main, parse
from tools.release_dists import PUBLISHED, ROOT, release_base, wheel_name

LOCK = ROOT / "uv.lock"
CLI = "firefly-baton-cli"


def _lock() -> dict[str, list[dict[str, Any]]]:
    packages: dict[str, list[dict[str, Any]]] = {}
    for entry in cast("list[dict[str, Any]]", tomllib.loads(LOCK.read_text(encoding="utf-8"))["package"]):
        packages.setdefault(str(entry["name"]), []).append(entry)
    return packages


def _find(packages: dict[str, list[dict[str, Any]]], dependency: dict[str, Any]) -> dict[str, Any]:
    entries = [e for e in packages[dependency["name"]] if dependency.get("version", e["version"]) == e["version"]]
    assert len(entries) == 1, f"uv.lock has {len(entries)} entries for {dependency}"
    return entries[0]


def _locked_closure() -> list[dict[str, Any]]:
    """Every uv.lock entry the CLI with all its extras reaches, on any system (markers are not decided)."""
    packages = _lock()
    cli = _find(packages, {"name": CLI})
    pending = [(cli, tuple(cli.get("optional-dependencies", {})))]
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    done: set[tuple[str, str, str]] = set()
    while pending:
        entry, extras = pending.pop()
        seen[(entry["name"], entry["version"])] = entry
        groups = [("", entry.get("dependencies", []))]
        groups += [(extra, entry.get("optional-dependencies", {}).get(extra, [])) for extra in extras]
        for extra, dependencies in groups:
            if (entry["name"], entry["version"], extra) in done:
                continue
            done.add((entry["name"], entry["version"], extra))
            for dependency in dependencies:
                pending.append((_find(packages, dependency), tuple(dependency.get("extra", ()))))
    return list(seen.values())


def _read(path: Path) -> dict[tuple[str, str], set[str]]:
    """The file's pins, read without the exporter's parser: (name, version) → the SHA-256 hashes listed."""
    pins: dict[tuple[str, str], set[str]] = {}
    for line in path.read_text(encoding="utf-8").replace("\\\n", " ").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        requirement = line.split("--hash")[0].split(" ; ")[0].strip()
        if " @ " in requirement:  # one of baton's four, by its wheel's URL: the version is the wheel's
            name, _, url = requirement.partition(" @ ")
            version = url.rsplit("/", 1)[1].split("-")[1]
        else:
            name, _, version = requirement.partition("==")
        pins[(name, version)] = set(re.findall(r"--hash=sha256:([0-9a-f]{64})", line))
    return pins


def _dist(folder: Path, versions: dict[str, str]) -> dict[str, str]:
    """Write a stand-in wheel per distribution; returns each one's SHA-256."""
    folder.mkdir(parents=True, exist_ok=True)
    digests: dict[str, str] = {}
    for name, version in versions.items():
        data = f"the {name} wheel of {version}".encode()
        (folder / f"{name.replace('-', '_')}-{version}-py3-none-any.whl").write_bytes(data)
        digests[name] = hashlib.sha256(data).hexdigest()
    return digests


@pytest.fixture(scope="module")
def version() -> str:
    return str(_find(_lock(), {"name": CLI})["version"])


@pytest.fixture(scope="module")
def exported(tmp_path_factory: pytest.TempPathFactory, version: str) -> tuple[Path, dict[str, str]]:
    folder = tmp_path_factory.mktemp("export")
    digests = _dist(folder / "dist", dict.fromkeys(PUBLISHED, version))
    assert main(["--dist", str(folder / "dist"), "--out", str(folder / "out")]) == 0
    return folder / "out" / FILE, digests


def test_the_file_pins_what_uv_lock_pins_for_the_cli_and_its_extras_with_every_hash(
    exported: tuple[Path, dict[str, str]],
) -> None:
    path, digests = exported
    expected: dict[tuple[str, str], set[str]] = {}
    for entry in _locked_closure():
        key = (str(entry["name"]), str(entry["version"]))
        if "editable" in entry["source"] or "virtual" in entry["source"]:
            expected[key] = {digests[key[0]]}
            continue
        files = [*entry.get("wheels", []), *([entry["sdist"]] if "sdist" in entry else [])]
        expected[key] = {str(file["hash"]).removeprefix("sha256:") for file in files}

    assert _read(path) == expected
    assert {"httpx", "keyring", "platformdirs", "watchfiles", "firefly-baton-devkit-import"} <= {n for n, _ in expected}


def test_every_line_is_an_exact_pin_or_a_baton_wheel_url_with_at_least_one_hash(
    exported: tuple[Path, dict[str, str]], version: str
) -> None:
    path, _ = exported
    base = re.escape(release_base(version))
    line = re.compile(
        rf"^(?:[a-z0-9][a-z0-9._-]*==[^\s;]+|firefly-baton-[a-z-]+ @ {base}/firefly_baton_[a-z_]+-[^/\s]+\.whl)"
        r"( ; [^-][^\n]*?)? +(--hash=sha256:[0-9a-f]{64} *)+$"
    )
    requirements = [
        text
        for text in path.read_text(encoding="utf-8").replace(" \\\n", " ").splitlines()
        if text and not text.startswith("#")
    ]

    assert requirements
    assert [text for text in requirements if not line.match(text)] == []


def test_a_package_only_one_system_needs_keeps_its_marker(exported: tuple[Path, dict[str, str]]) -> None:
    path, _ = exported
    lines = path.read_text(encoding="utf-8").splitlines()

    # keyring needs pywin32-ctypes on Windows only; without the marker `pip install -r` would put it everywhere
    assert [line for line in lines if line.startswith("pywin32-ctypes==")] == [
        "pywin32-ctypes==0.2.3 ; sys_platform == 'win32' \\"
    ]


@pytest.mark.parametrize(
    "exported_line",
    [
        "pyfly @ git+https://github.com/fireflyframework/pyfly@v26.11.08",
        f"keyring>=25.7.0 \\\n    --hash=sha256:{'a' * 64}",
        "platformdirs==4.16.0",
    ],
    ids=["a git source", "a range", "no hash"],
)
def test_an_exported_line_that_cannot_be_pinned_by_hash_is_refused(exported_line: str) -> None:
    with pytest.raises(ExportError, match="not an exact version with its hashes"):
        parse(f"anyio==4.16.0 \\\n    --hash=sha256:{'b' * 64}\n{exported_line}\n")


@pytest.mark.parametrize(
    ("versions", "reason"),
    [
        ({name: "26.12.0" for name in PUBLISHED if name != "firefly-baton-sdk"}, "none for firefly-baton-sdk"),
        ({**dict.fromkeys(PUBLISHED, "26.12.0"), CLI: "26.12.1"}, "baton wheels of 26.12.0, 26.12.1"),
    ],
    ids=["a missing wheel", "two releases"],
)
def test_a_dist_that_is_not_one_releases_wheels_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], versions: dict[str, str], reason: str
) -> None:
    _dist(tmp_path / "dist", versions)

    assert main(["--dist", str(tmp_path / "dist"), "--out", str(tmp_path / "out")]) == 1
    assert reason in capsys.readouterr().err
    assert not (tmp_path / "out" / FILE).exists()


def _baton_lines(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8").replace(" \\\n    ", " ")
    return [line for line in text.splitlines() if line.startswith("firefly-baton-")]


def test_requirements_list_the_four_by_url_with_the_wheel_hash(
    exported: tuple[Path, dict[str, str]], version: str
) -> None:
    path, digests = exported
    base = release_base(version)

    # never `firefly-baton-sdk==…`: an installer would ask an index for a name anyone can register there
    assert _baton_lines(path) == [
        f"{name} @ {base}/{wheel_name(name, version)} --hash=sha256:{digests[name]}" for name in sorted(PUBLISHED)
    ]


def test_a_url_base_names_the_local_copy_of_the_release(tmp_path: Path, version: str) -> None:
    digests = _dist(tmp_path / "dist", dict.fromkeys(PUBLISHED, version))
    local = "http://127.0.0.1:8123/release/"

    assert main(["--dist", str(tmp_path / "dist"), "--out", str(tmp_path / "out"), "--url-base", local]) == 0
    assert _baton_lines(tmp_path / "out" / FILE) == [
        f"{name} @ http://127.0.0.1:8123/release/{wheel_name(name, version)} --hash=sha256:{digests[name]}"
        for name in sorted(PUBLISHED)
    ]


def test_the_header_gives_only_the_hashed_install(exported: tuple[Path, dict[str, str]]) -> None:
    path, _ = exported
    text = path.read_text(encoding="utf-8")
    commands = [line for line in text.splitlines() if line.startswith("#   ")]

    assert commands == [f"#   uv pip install --require-hashes --only-binary :all: -r {FILE}"]
    # uv tool install checks no hash, and pip in hash mode refuses the CLI's URL beside a constraints file
    assert "pipx" not in text
    assert "uv tool" not in text


def test_help_prints_the_usage_and_exits_0() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "export_requirements.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "usage: export_requirements.py" in result.stdout
    assert "--require-hashes" in result.stdout
