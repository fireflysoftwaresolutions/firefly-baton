"""The CLI's install scripts: what tools/release_installers.py embeds, and what install.sh and install.ps1 do.

The generator tests read the written text. The behavior tests run the script of this system (``sh`` reading
install.sh from its standard input, as ``curl … | sh`` gives it, or Windows PowerShell running install.ps1) against a
local copy of a release on 127.0.0.1: the four wheels built from this checkout for that base, its requirements file
and scripts written for it (contracts/packaging.md, "Verification of a release"). A full install downloads uv 0.13.7
from github.com, CPython 3.13 and the third-party wheels from PyPI, as a person's install does; the refusals that
come before any download run without the network, against a stand-in uv archive.

Every run has a home folder of its own, so the person's hooks, git configuration and uv settings stay as they are.
The release workflow and CI run this file on Linux, macOS and Windows before anything is published.
"""

from __future__ import annotations

import functools
import hashlib
import http.server
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from tools.export_requirements import FILE
from tools.export_requirements import main as export_requirements
from tools.release_dists import PUBLISHED, ROOT, build, folder, package_version, release_base, wheel_name
from tools.release_installers import PLATFORMS, UV_MANIFEST, InstallerError, main, read_uv, values
from tools.release_tamper import ZERO
from tools.release_tamper import main as tamper
from tools.release_tamper import tamper as tampered

POSIX = os.name != "nt"
SCRIPT = "install.sh" if POSIX else "install.ps1"
EXE = "" if POSIX else ".exe"
BIN = "bin" if POSIX else "Scripts"


# --- the generator --------------------------------------------------------------------------------------------------


def _write(tmp_path: Path, *arguments: str, version: str = "26.12.0") -> tuple[str, str, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    requirements = tmp_path / FILE
    requirements.write_text("the requirements\n", encoding="utf-8")
    out = tmp_path / "out"
    assert main(["--version", version, "--requirements", str(requirements), "--out", str(out), *arguments]) == 0
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
    return (out / "install.sh").read_text(encoding="utf-8"), (out / "install.ps1").read_text(encoding="utf-8"), digest


def test_installer_embeds_version_requirements_hash_and_uv_hashes(tmp_path: Path) -> None:
    sh, ps1, digest = _write(tmp_path)
    uv = json.loads(UV_MANIFEST.read_text(encoding="utf-8"))
    base = release_base("26.12.0")

    for text in (sh, ps1):
        assert "@@" not in text
        assert text.isascii()
    assert 'version="26.12.0"' in sh
    assert "$version = '26.12.0'" in ps1
    assert f'base="{base}"' in sh
    assert f"$base = '{base}'" in ps1
    assert f'requirements_sha256="{digest}"' in sh
    assert f"$requirementsSha256 = '{digest}'" in ps1
    assert f'uv_base="{uv["base"]}"' in sh
    assert f"$uvBase = '{uv['base']}'" in ps1
    for platform, archive in uv["archives"].items():
        text = ps1 if platform.startswith("windows") else sh
        assert f"{archive['file']}" in text, platform
        assert archive["sha256"] in text, platform
    assert os.access(tmp_path / "out" / "install.sh", os.X_OK) or not POSIX


def test_the_shipped_script_downloads_over_https_only_and_a_test_script_may_use_a_loopback_base(
    tmp_path: Path,
) -> None:
    shipped, _, _ = _write(tmp_path / "shipped")
    local, _, _ = _write(tmp_path / "local", "--url-base", "http://127.0.0.1:8123/v1")

    assert 'proto="=https"' in shipped
    assert 'proto="=http,https"' in local
    assert 'base="http://127.0.0.1:8123/v1"' in local
    uv = read_uv(UV_MANIFEST)
    for base in ("http://example.org/release", "https://example.org/a release", "https://example.org/$(id)"):
        with pytest.raises(InstallerError, match="neither https:// nor a loopback"):
            values("26.12.0", "a" * 64, base, uv)


@pytest.mark.parametrize("version", ["26.13.0", "v26.12.0", "26.12.0; rm -rf ~", "26.12"])
def test_a_version_that_is_not_calver_is_refused(version: str) -> None:
    with pytest.raises(InstallerError, match="not CalVer"):
        values(version, "a" * 64, release_base("26.12.0"), read_uv(UV_MANIFEST))


def test_a_uv_manifest_without_every_platform_is_refused(tmp_path: Path) -> None:
    manifest = json.loads(UV_MANIFEST.read_text(encoding="utf-8"))
    del manifest["archives"]["windows-arm64"]
    (tmp_path / "uv.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(InstallerError, match="exactly the platforms"):
        read_uv(tmp_path / "uv.json")


def test_a_uv_manifest_whose_base_is_neither_https_nor_loopback_is_refused(tmp_path: Path) -> None:
    manifest = json.loads(UV_MANIFEST.read_text(encoding="utf-8"))
    manifest["base"] = "http://example.org/uv"
    (tmp_path / "uv.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(InstallerError, match=re.escape("base 'http://example.org/uv' is not an https:// URL")):
        read_uv(tmp_path / "uv.json")


def test_check_passes_the_scripts_written_for_the_tags_url_with_the_pinned_uv(tmp_path: Path) -> None:
    _write(tmp_path)

    assert main(["--version", "26.12.0", "--requirements", str(tmp_path / FILE), "--check", str(tmp_path / "out")]) == 0


@pytest.mark.parametrize(
    "arguments",
    [["--url-base", "http://127.0.0.1:8123/v1"], ["--url-base", "https://example.org/release"], ["--uv-manifest"]],
    ids=["a local base", "another https base", "another uv"],
)
def test_check_refuses_a_script_for_another_base_or_another_uv(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    if arguments == ["--uv-manifest"]:
        manifest = json.loads(UV_MANIFEST.read_text(encoding="utf-8"))
        manifest["archives"]["linux-x86_64"]["sha256"] = "f" * 64
        (tmp_path / "uv.json").write_text(json.dumps(manifest), encoding="utf-8")
        arguments = ["--uv-manifest", str(tmp_path / "uv.json")]
    _write(tmp_path, *arguments)

    checked = main(["--version", "26.12.0", "--requirements", str(tmp_path / FILE), "--check", str(tmp_path / "out")])

    assert checked == 1
    assert "install.sh differs from the script written for 26.12.0 at" in capsys.readouterr().err


@pytest.mark.parametrize("option", ["--url-base", "--uv-manifest"])
def test_check_takes_neither_a_url_base_nor_a_uv_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], option: str
) -> None:
    _write(tmp_path)  # the release's own scripts, which --check alone passes
    copy = tmp_path / "uv.json"
    copy.write_text(UV_MANIFEST.read_text(encoding="utf-8"), encoding="utf-8")
    value = "http://127.0.0.1:8123/v1" if option == "--url-base" else str(copy)
    command = ["--version", "26.12.0", "--requirements", str(tmp_path / FILE), "--check", str(tmp_path / "out")]

    with pytest.raises(SystemExit) as stopped:
        main([*command, option, value])

    assert stopped.value.code == 2
    assert "--check compares with the scripts for the release's GitHub URL: drop --url-base and --uv-manifest" in (
        capsys.readouterr().err
    )


def test_the_body_is_one_function_called_on_the_last_line(tmp_path: Path) -> None:
    sh, ps1, _ = _write(tmp_path)
    for text, opening, call in (
        (sh, "baton_install() {", 'baton_install "$@"'),
        (ps1, "function Install-FireflyBaton {", "Install-FireflyBaton -AsFile ([bool] $PSCommandPath)"),
    ):
        lines = text.rstrip("\n").splitlines()
        start = lines.index(opening)
        assert lines[-1] == call
        assert lines[-3] == "}"
        assert lines[-2] == ""
        # before the function only comments and blank lines; between its end and the call nothing
        assert all(not line or line.startswith("#") for line in lines[:start])


# --- a local copy of the release ------------------------------------------------------------------------------------


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


@dataclass(frozen=True)
class Release:
    """A local copy of a release: its version and base, its folder, and the folder of its scripts."""

    version: str
    base: str
    files: Path
    scripts: Path


@dataclass(frozen=True)
class Site:
    """The local server's folder and address, and the releases it serves."""

    folder: Path
    address: str
    first: Release
    second: Release
    fake_uv: bytes


def _bumped(version: str) -> str:
    """The next patch of ``version``, its suffix kept: ``26.12.0.dev0`` → ``26.12.1.dev0``."""
    found = re.match(r"^(\d+\.\d+\.)(\d+)(.*)$", version)
    assert found is not None, version
    return f"{found[1]}{int(found[2]) + 1}{found[3]}"


def _source_at(version: str, target: Path) -> Path:
    """A copy of the four packages with their versions and pins set to ``version``, for a second release."""
    current = package_version(ROOT, PUBLISHED[0])
    for name in PUBLISHED:
        copy = target / folder(name)
        shutil.copytree(ROOT / folder(name), copy, ignore=shutil.ignore_patterns("__pycache__", "tests", ".venv"))
        pyproject = copy / "pyproject.toml"
        text = pyproject.read_text(encoding="utf-8")
        text = text.replace(f'version = "{current}"', f'version = "{version}"').replace(
            f'=={current}"', f'=={version}"'
        )
        pyproject.write_text(text, encoding="utf-8")
    return target


def _release(root: Path, site: Path, address: str, name: str) -> Release:
    files = site / name
    base = f"{address}/{name}"
    assert build(root, files, base) == 0
    assert export_requirements(["--dist", str(files), "--out", str(files), "--url-base", base]) == 0
    version = package_version(root, PUBLISHED[0])
    scripts = site / f"{name}-scripts"
    requirements = str(files / FILE)
    assert main(["--version", version, "--requirements", requirements, "--out", str(scripts), "--url-base", base]) == 0
    return Release(version, base, files, scripts)


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Site]:
    folder_ = tmp_path_factory.mktemp("site")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(folder_)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    address = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        first = _release(ROOT, folder_, address, "first")
        source = _source_at(_bumped(first.version), tmp_path_factory.mktemp("second-source"))
        second = _release(source, folder_, address, "second")
        fake_uv = b"a stand-in for uv's archive: the refusals stop before it is unpacked\n"
        (folder_ / "uv").mkdir()
        for file, _ in read_uv(UV_MANIFEST).archives.values():
            (folder_ / "uv" / file).write_bytes(fake_uv)
        yield Site(folder_, address, first, second, fake_uv)
    finally:
        server.shutdown()
        server.server_close()


def _scripts(site: Site, name: str, release: Release, requirements: Path, *, uv_sha256: str | None = None) -> Path:
    """Scripts for ``release`` that check ``requirements``' hash and download it from ``<address>/<name>``; with
    ``uv_sha256``, uv comes from the stand-in archive on the local server instead, with that hash."""
    served = site.folder / name
    served.mkdir(exist_ok=True)
    shutil.copyfile(requirements, served / FILE)
    arguments = [
        "--version",
        release.version,
        "--requirements",
        str(served / FILE),
        "--out",
        str(site.folder / f"{name}-scripts"),
    ]
    arguments += ["--url-base", f"{site.address}/{name}"]
    if uv_sha256 is not None:
        manifest = json.loads(UV_MANIFEST.read_text(encoding="utf-8"))
        manifest["base"] = f"{site.address}/uv"
        for platform in PLATFORMS:
            manifest["archives"][platform]["sha256"] = uv_sha256
        (site.folder / f"{name}-uv.json").write_text(json.dumps(manifest), encoding="utf-8")
        arguments += ["--uv-manifest", str(site.folder / f"{name}-uv.json")]
    assert main(arguments) == 0
    return site.folder / f"{name}-scripts"


@dataclass(frozen=True)
class Place:
    """Where one person's install goes: their home, the installation's root and the launcher's folder."""

    home: Path
    root: Path
    bin: Path

    @property
    def launcher(self) -> Path:
        return self.bin / f"baton{EXE}"

    def python(self, version: str) -> Path:
        return self.root / "cli" / version / BIN / f"python{EXE}"


@pytest.fixture
def place(tmp_path: Path) -> Place:
    # a space and a letter outside ASCII, as in C:\Users\Ana María
    home = tmp_path / "Ana María"
    home.mkdir()
    return Place(home, home / "baton root", home / "baton bin")


def _environment(place: Place, **settings: str) -> dict[str, str]:
    environment = {key: value for key, value in os.environ.items() if not key.startswith(("BATON_", "UV_", "PIP_"))}
    environment.update(HOME=str(place.home), XDG_CONFIG_HOME=str(place.home / ".config"))
    environment.update(BATON_INSTALL_DIR=str(place.root), BATON_BIN_DIR=str(place.bin), BATON_NO_MODIFY_PATH="1")
    if not POSIX:
        environment["USERPROFILE"] = str(place.home)
    environment.update(settings)
    return {key: value for key, value in environment.items() if value != ""}


def _install(scripts: Path, place: Place, **settings: str) -> subprocess.CompletedProcess[str]:
    """Run this system's script as a person's paste command runs it: install.sh on sh's standard input."""
    environment = _environment(place, **settings)
    if POSIX:
        text = (scripts / "install.sh").read_text(encoding="utf-8")
        return subprocess.run(
            ["sh"], input=text, env=environment, capture_output=True, text=True, timeout=900, check=False
        )
    command = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(scripts / SCRIPT),
    ]
    return subprocess.run(command, env=environment, capture_output=True, text=True, timeout=900, check=False)


def _version_of(python: Path) -> str:
    code = "import importlib.metadata as m; print(m.version('firefly-baton-cli'))"
    return subprocess.run([str(python), "-I", "-c", code], capture_output=True, text=True, check=True).stdout.strip()


def _current(place: Place) -> str:
    current = place.root / "cli" / "current"
    return Path(os.readlink(current)).name if current.is_symlink() or current.is_junction() else ""


# --- refusals before anything is downloaded or written --------------------------------------------------------------


# A folder setting goes into the line the installer adds to a shell profile (the user's Path on Windows): a character
# a shell reads as code there would run in every new terminal.
_UNSAFE = (
    [
        ("BATON_BIN_DIR", "{home}/bin$(touch {home}/ran)"),
        ("BATON_INSTALL_DIR", '{home}/root"x'),
        ("BATON_BIN_DIR", "{home}/b`id`"),
    ]
    if POSIX
    else [("BATON_BIN_DIR", "{home}\\bin;C:\\elsewhere"), ("BATON_INSTALL_DIR", '{home}\\root"x')]
)


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"BATON_PYPI_MIRROR": "http://mirror.example.org/simple"}, "BATON_PYPI_MIRROR must be an https:// index URL"),
        ({"BATON_ACTION": "upgrade"}, "BATON_ACTION is 'upgrade'"),
        ({"BATON_NO_MODIFY_PATH": "yes"}, "BATON_NO_MODIFY_PATH is 'yes'"),
        ({"BATON_INSTALL_DIR": "relative"}, "BATON_INSTALL_DIR must be an absolute path"),
        *(({name: value}, f"{name} may not hold") for name, value in _UNSAFE),
    ],
    ids=[
        "a mirror over http",
        "an unknown action",
        "a wrong no-modify value",
        "a relative root",
        *(f"{name} {value.split('}', 1)[1]}" for name, value in _UNSAFE),
    ],
)
def test_a_setting_with_a_wrong_value_stops_it_with_exit_2(
    site: Site, place: Place, settings: dict[str, str], message: str
) -> None:
    settings = {name: value.format(home=place.home) for name, value in settings.items()}

    result = _install(site.first.scripts, place, **settings)

    assert result.returncode == 2, result.stdout + result.stderr
    assert message in result.stderr
    assert not place.root.exists()
    assert not place.bin.exists()
    assert not (place.home / "ran").exists()


def test_a_baton_the_installer_did_not_write_stops_it_with_exit_6(site: Site, place: Place) -> None:
    place.bin.mkdir()
    if POSIX:
        place.launcher.symlink_to(
            place.home / ".local" / "share" / "uv" / "tools" / "firefly-baton-cli" / "bin" / "baton"
        )
    else:
        place.launcher.write_bytes(b"MZ a baton.exe that uv tool wrote")
    before = os.readlink(place.launcher) if POSIX else place.launcher.read_bytes()

    result = _install(site.first.scripts, place)

    assert result.returncode == 6, result.stdout + result.stderr
    assert "uv tool uninstall firefly-baton-cli" in result.stderr
    assert (os.readlink(place.launcher) if POSIX else place.launcher.read_bytes()) == before
    assert not place.root.exists()


def test_uninstall_of_a_folder_the_installer_did_not_write_stops_with_exit_2_and_removes_nothing(
    site: Site, place: Place
) -> None:
    # BATON_INSTALL_DIR set to the home folder, which holds the person's own cli, uv and python folders
    for name in ("cli", "uv", "python"):
        (place.home / name).mkdir()
        (place.home / name / "theirs.txt").write_text("the person's file\n", encoding="utf-8")

    result = _install(site.first.scripts, place, BATON_ACTION="uninstall", BATON_INSTALL_DIR=str(place.home))

    assert result.returncode == 2, result.stdout + result.stderr
    refusal = (
        "is not a folder this installer wrote (it holds neither cli/current nor .baton-install): check "
        "BATON_INSTALL_DIR; nothing was removed"
    )
    assert refusal in result.stderr
    if POSIX:  # Windows PowerShell writes the error in the console's code page, which may not hold "í"
        assert f"baton install: {place.home} {refusal}" in result.stderr
    for name in ("cli", "uv", "python"):
        assert (place.home / name / "theirs.txt").is_file()


@pytest.mark.parametrize(
    "theirs",
    [("cli/theirs.txt", "uv/theirs.txt", "python/theirs.txt"), (".zshrc",)],
    ids=["the person's own cli, uv and python", "one hidden file"],
)
def test_install_into_a_folder_with_other_files_stops_with_exit_2_and_writes_nothing(
    site: Site, place: Place, theirs: tuple[str, ...]
) -> None:
    # BATON_INSTALL_DIR set to the home folder: a marker written there would let a later uninstall remove its own
    # cli, uv and python
    for name in theirs:
        (place.home / name).parent.mkdir(parents=True, exist_ok=True)
        (place.home / name).write_text("the person's file\n", encoding="utf-8")
    before = sorted(path.relative_to(place.home) for path in place.home.rglob("*"))

    result = _install(site.first.scripts, place, BATON_INSTALL_DIR=str(place.home))

    assert result.returncode == 2, result.stdout + result.stderr
    refusal = (
        "holds files and no baton installation (neither cli/current nor .baton-install): set BATON_INSTALL_DIR to "
        "an empty or new folder; nothing was written"
    )
    assert refusal in result.stderr
    if POSIX:  # Windows PowerShell writes the error in the console's code page, which may not hold "í"
        assert f"baton install: {place.home} {refusal}" in result.stderr
    assert sorted(path.relative_to(place.home) for path in place.home.rglob("*")) == before


@pytest.mark.skipif(
    not POSIX, reason="a stand-in uname is a POSIX script; install.ps1 reads the architecture from .NET"
)
def test_a_system_outside_the_table_stops_it_with_exit_3(site: Site, place: Place) -> None:
    shims = place.home / "shims"
    shims.mkdir()
    uname = shims / "uname"
    uname.write_text('#!/bin/sh\ncase "$1" in -m) echo amd64 ;; *) echo FreeBSD ;; esac\n', encoding="utf-8")
    uname.chmod(0o755)

    result = _install(site.first.scripts, place, PATH=f"{shims}{os.pathsep}{os.environ['PATH']}")

    assert result.returncode == 3, result.stdout + result.stderr
    assert "FreeBSD amd64 is not a system this installer serves" in result.stderr
    assert not place.root.exists()


@pytest.mark.skipif(not POSIX, reason="install.ps1 downloads with Invoke-WebRequest; only install.sh looks for curl")
def test_without_curl_it_stops_with_exit_1_before_any_download_and_never_runs_wget(site: Site, place: Place) -> None:
    # wget would follow a redirect to http:// and take any TLS version; the script downloads with curl only.
    shims = place.home / "shims"
    shims.mkdir()
    for tool in ("sh", "env", "sed", "uname", "sysctl", "getconf", "sha256sum", "shasum", "cut", "mktemp", "rm"):
        found = shutil.which(tool)
        if found is not None:
            (shims / tool).symlink_to(found)
    ran = place.home / "wget ran"
    wget = shims / "wget"
    wget.write_text(f'#!/bin/sh\n: > "{ran}"\nexit 1\n', encoding="utf-8")
    wget.chmod(0o755)

    result = _install(site.first.scripts, place, PATH=str(shims))

    assert result.returncode == 1, result.stdout + result.stderr
    assert "baton install: this system has no curl to download with; install curl, then run this again" in (
        result.stderr
    )
    assert not ran.exists()
    assert not place.root.exists()


def test_a_uv_archive_with_another_hash_stops_it_with_exit_4_and_changes_nothing(site: Site, place: Place) -> None:
    scripts = _scripts(site, "uv-changed", site.first, site.first.files / FILE, uv_sha256="0" * 64)

    result = _install(scripts, place)

    assert result.returncode == 4, result.stdout + result.stderr
    assert f"has SHA-256 {hashlib.sha256(site.fake_uv).hexdigest()}, not {'0' * 64}; nothing changed" in result.stderr
    assert not place.root.exists()
    assert not place.bin.exists()


def test_a_requirements_file_with_another_hash_stops_it_with_exit_4_and_changes_nothing(
    site: Site, place: Place, tmp_path: Path
) -> None:
    uv = hashlib.sha256(site.fake_uv).hexdigest()
    scripts = _scripts(site, "requirements-changed", site.first, site.first.files / FILE, uv_sha256=uv)
    served = site.folder / "requirements-changed" / FILE
    served.write_text(
        served.read_text(encoding="utf-8") + "evil==1.0 --hash=sha256:" + "e" * 64 + "\n", encoding="utf-8"
    )

    result = _install(scripts, place)

    assert result.returncode == 4, result.stdout + result.stderr
    assert f"{FILE} has SHA-256 {hashlib.sha256(served.read_bytes()).hexdigest()}, not " in result.stderr
    assert not place.root.exists()
    assert not place.bin.exists()


@pytest.mark.parametrize("part", [0.25, 0.5, 0.9, "all but the call"])
def test_a_truncated_download_runs_nothing(site: Site, place: Place, tmp_path: Path, part: float | str) -> None:
    text = (site.first.scripts / SCRIPT).read_text(encoding="utf-8")
    cut = (
        text.rstrip("\n").rsplit("\n", 1)[0] + "\n"
        if part == "all but the call"
        else text[: int(len(text) * float(part))]
    )
    truncated = tmp_path / "truncated"
    truncated.mkdir()
    (truncated / SCRIPT).write_text(cut, encoding="utf-8")

    result = _install(truncated, place)

    # a parse error may quote a line of the script, but nothing of it ran
    assert not [line for line in (result.stdout + result.stderr).splitlines() if line.startswith("baton install:")]
    assert not place.root.exists()
    assert not place.bin.exists()


# --- installs, upgrades and the uninstall, with the network ---------------------------------------------------------


def test_the_cli_installs_from_the_release_runs_and_uninstalls(site: Site, place: Place) -> None:
    release = site.first
    # Settings that would turn off hashes or name another index, for the person or an agent: the install ignores them.
    hostile = {
        "UV_INDEX_URL": "http://127.0.0.1:9/simple",
        "UV_DEFAULT_INDEX": "http://127.0.0.1:9/simple",
        "UV_NO_VERIFY_HASHES": "1",
        "UV_OFFLINE": "1",
        "PIP_REQUIRE_VIRTUALENV": "1",
        "PIP_INDEX_URL": "http://127.0.0.1:9/simple",
    }
    if POSIX:
        config = place.home / ".config" / "uv"
        config.mkdir(parents=True)
        (config / "uv.toml").write_text('index-url = "http://127.0.0.1:9/simple"\nno-binary = true\n', encoding="utf-8")

    first = _install(release.scripts, place, **hostile)

    assert first.returncode == 0, first.stdout + first.stderr
    assert first.stdout.splitlines()[-1] == "baton install: next, run: baton doctor"
    assert f"baton install: the launcher is {place.launcher}" in first.stdout
    assert _current(place) == release.version
    assert subprocess.run([str(place.launcher), "--help"], capture_output=True, check=False).returncode == 0
    python = place.python(release.version)
    assert _version_of(python) == release.version
    # installed from the release's file by URL, never by name from an index
    direct = subprocess.run(
        [
            str(python),
            "-I",
            "-c",
            "import importlib.metadata as m; print(m.distribution('firefly-baton-cli').read_text('direct_url.json'))",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert json.loads(direct)["url"] == f"{release.base}/{wheel_name('firefly-baton-cli', release.version)}"
    assert (place.root / ".baton-install").is_file()  # what lets the uninstall tell the folder is baton's

    again = _install(release.scripts, place)

    assert again.returncode == 0, again.stdout + again.stderr
    assert f"baton install: baton {release.version} is installed" in again.stdout

    if POSIX:  # the profile of the login shell gets the launcher's folder once
        for _ in range(2):
            assert _install(release.scripts, place, BATON_NO_MODIFY_PATH="", SHELL="/bin/zsh").returncode == 0
        line = f'export PATH="{place.bin}:$PATH"'
        assert (place.home / ".zshrc").read_text(encoding="utf-8").splitlines().count(line) == 1

    state = place.home / "state of the CLI"
    state.mkdir()
    removed = _install(release.scripts, place, BATON_ACTION="uninstall")

    assert removed.returncode == 0, removed.stdout + removed.stderr
    assert not place.launcher.exists()
    assert not place.launcher.is_symlink()
    assert not place.root.exists()
    assert state.is_dir()


def test_install_into_an_empty_folder_installs(site: Site, place: Place) -> None:
    place.root.mkdir()  # made for it beforehand, as a cloud setup makes /opt/firefly-baton

    result = _install(site.first.scripts, place)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _current(place) == site.first.version
    assert (place.root / ".baton-install").is_file()
    assert subprocess.run([str(place.launcher), "--help"], capture_output=True, check=False).returncode == 0


def test_an_upgrade_keeps_the_current_install_until_the_new_one_runs(site: Site, place: Place, tmp_path: Path) -> None:
    first, second = site.first, site.second
    assert _install(first.scripts, place).returncode == 0
    stale = place.root / "cli" / "26.1.0"
    stale.mkdir()  # an older version than the previous one: the upgrade removes it

    for package in ("firefly-baton-cli", "httpx"):  # the CLI's wheel comes from the release, httpx from PyPI
        changed = tmp_path / f"{package}.txt"
        assert tamper([str(second.files / FILE), package, "--out", str(changed)]) == 0
        _, pins = tampered((second.files / FILE).read_text(encoding="utf-8"), package)
        scripts = _scripts(site, f"second-{package}-changed", second, changed)

        refused = _install(scripts, place, UV_NO_VERIFY_HASHES="1")

        assert refused.returncode == 5, refused.stdout + refused.stderr
        assert f"Hash mismatch for `{pins[0]}`" in refused.stderr
        assert f"sha256:{ZERO}" in refused.stderr  # the hash the tampered file expects
        # uv's blank stderr lines stay blank: PowerShell gives them as error records whose text is their type name.
        assert "System.Management.Automation.RemoteException" not in refused.stderr
        # The last line names what failed, not the hosts: a changed file is no network problem.
        assert refused.stderr.splitlines()[-1] == (
            "baton install: a downloaded file did not match its recorded hash (uv names it above), so nothing was "
            "installed; the current install is kept"
        )
        assert not (place.root / "cli" / second.version).exists()
        assert _current(place) == first.version
        assert subprocess.run([str(place.launcher), "--help"], capture_output=True, check=False).returncode == 0

    # A release before the marker wrote no .baton-install: the current link alone makes the folder baton's, so the
    # upgrade goes on, and writes the marker.
    (place.root / ".baton-install").unlink()
    # A hook that started from the first version while the upgrade runs keeps its files.
    hook = subprocess.Popen(
        [
            str(place.python(first.version)),
            "-I",
            "-c",
            "import sys; sys.stdin.readline(); import baton_cli.cli; print('ok')",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    upgraded = _install(second.scripts, place, BATON_PYPI_MIRROR="https://pypi.org/simple")
    out, _ = hook.communicate("go\n", timeout=60)

    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert (hook.returncode, out.strip()) == (0, "ok")
    assert _current(place) == second.version
    assert _version_of(place.python(second.version)) == second.version
    assert (place.root / "cli" / first.version).is_dir()  # the previous version stays until the next upgrade
    assert not stale.exists()
    assert (place.root / ".baton-install").is_file()
    launched = subprocess.run([str(place.launcher), "--help"], capture_output=True, check=False)
    assert launched.returncode == 0

    # The uninstall of such a folder goes through its current link too.
    (place.root / ".baton-install").unlink()
    removed = _install(second.scripts, place, BATON_ACTION="uninstall")

    assert removed.returncode == 0, removed.stdout + removed.stderr
    assert not place.root.exists()


def _sdist(folder: Path) -> Path:
    """A source distribution whose build, which an installer allowing sdists runs, takes flit_core from PyPI."""
    folder.mkdir(exist_ok=True)
    path = folder / "an_sdist-1.0.tar.gz"
    if path.exists():
        return path
    files = {
        "PKG-INFO": "Metadata-Version: 2.1\nName: an-sdist\nVersion: 1.0\n",
        "pyproject.toml": (
            '[build-system]\nrequires = ["flit_core>=3.9,<4"]\nbuild-backend = "flit_core.buildapi"\n\n'
            '[project]\nname = "an-sdist"\nversion = "1.0"\ndescription = "a build that runs code"\n'
        ),
        "an_sdist/__init__.py": '"""An sdist."""\n',
    }
    with tarfile.open(path, "w:gz") as archive:
        for name, text in files.items():
            data = text.encode("utf-8")
            member = tarfile.TarInfo(f"an_sdist-1.0/{name}")
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return path


@pytest.mark.parametrize("case", ["an entry with no hash", "an sdist with a hash"])
def test_a_requirement_without_a_hash_or_an_sdist_stops_the_upgrade_with_exit_5(
    site: Site, place: Place, tmp_path: Path, case: str
) -> None:
    # The requirements file's own hash matches (the scripts are written for it), so only uv's --require-hashes and
    # --only-binary :all: stand between these entries and the install: without them uv installs six with no hash, or
    # builds the sdist, running its build backend.
    first, second = site.first, site.second
    assert _install(first.scripts, place).returncode == 0
    if case == "an entry with no hash":
        entry = "six==1.17.0"
        refusal = (
            "error: In `--require-hashes` mode, all requirements must have a hash, but none were provided for: "
            "six==1.17.0"
        )
    else:
        sdist = _sdist(site.folder / "sdists")
        digest = hashlib.sha256(sdist.read_bytes()).hexdigest()
        entry = f"an-sdist @ {site.address}/sdists/{sdist.name} --hash=sha256:{digest}"
        refusal = "error: Building source distributions is disabled, but attempted to build `an-sdist`"
    changed = tmp_path / FILE
    changed.write_text((second.files / FILE).read_text(encoding="utf-8") + entry + "\n", encoding="utf-8")
    scripts = _scripts(site, f"second-{case.replace(' ', '-')}", second, changed)

    refused = _install(scripts, place)

    assert refused.returncode == 5, refused.stdout + refused.stderr
    assert refusal in refused.stderr
    assert f"could not install baton {second.version} (" in refused.stderr
    assert "the current install is kept" in refused.stderr
    assert not (place.root / "cli" / second.version).exists()
    assert _current(place) == first.version
    assert subprocess.run([str(place.launcher), "--help"], capture_output=True, check=False).returncode == 0


def test_uninstall_removes_what_a_failed_first_install_left(site: Site, place: Place, tmp_path: Path) -> None:
    changed = tmp_path / "httpx.txt"
    assert tamper([str(site.first.files / FILE), "httpx", "--out", str(changed)]) == 0
    scripts = _scripts(site, "first-httpx-changed", site.first, changed)

    failed = _install(scripts, place)

    assert failed.returncode == 5, failed.stdout + failed.stderr
    assert (place.root / ".baton-install").is_file()
    assert (place.root / "uv").is_dir()
    assert _current(place) == ""

    removed = _install(scripts, place, BATON_ACTION="uninstall")

    assert removed.returncode == 0, removed.stdout + removed.stderr
    assert not place.root.exists()


def test_running_the_command_again_after_a_failed_first_install_installs(
    site: Site, place: Place, tmp_path: Path
) -> None:
    changed = tmp_path / "httpx.txt"
    assert tamper([str(site.first.files / FILE), "httpx", "--out", str(changed)]) == 0
    failed = _install(_scripts(site, "first-httpx-changed-again", site.first, changed), place)
    assert failed.returncode == 5, failed.stdout + failed.stderr
    assert _current(place) == ""  # only the marker makes the folder baton's

    again = _install(site.first.scripts, place)

    assert again.returncode == 0, again.stdout + again.stderr
    assert _current(place) == site.first.version
