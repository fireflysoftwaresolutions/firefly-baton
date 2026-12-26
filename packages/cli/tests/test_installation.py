"""How the CLI was installed, as ``baton doctor`` reports it (ADR 0054, contracts/packaging.md "Distribution")."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from baton_cli.installation import DISTRIBUTIONS, check, checks, installed

RELEASE = "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v26.12.0/"
WHEEL = RELEASE + "firefly_baton_cli-26.12.0-py3-none-any.whl"
PASTE = (
    "curl --proto '=https' --tlsv1.2 -fsSL "
    "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | sh"
)
PASTE_WINDOWS = (
    "irm https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.ps1 | iex"
)
RELEASE_PREFIX = str(Path("/home/ana/.local/share/firefly-baton/cli/26.12.0"))
CELLAR = str(Path("/opt/homebrew/Cellar/firefly-baton-cli/26.12.0/libexec"))
HOMEBREW_OK = ("ok", "Homebrew, baton 26.12.0 from the GitHub release: upgrade with brew upgrade firefly-baton-cli")


def _direct(url: str, **info: object) -> str:
    """A ``direct_url.json`` as pip and uv write it (PEP 610)."""
    return json.dumps({"url": url, **info})


def _release(distribution: str, version: str = "26.12.0") -> tuple[str, str]:
    """What the install script leaves: the release's wheel URL, and archive_info with no hash."""
    return _direct(f"{RELEASE}{distribution.replace('-', '_')}-{version}-py3-none-any.whl", archive_info={}), version


def test_the_install_script_s_release_install_is_ok_and_upgrades_with_the_paste_command() -> None:
    state, detail = check(_direct(WHEEL, archive_info={}), "26.12.0", RELEASE_PREFIX, "linux")

    assert state == "ok"
    assert detail == f"the GitHub release, baton 26.12.0 in {RELEASE_PREFIX}: upgrade with {PASTE}"


def test_on_windows_the_upgrade_is_the_powershell_paste_command() -> None:
    _, detail = check(
        _direct(WHEEL), "26.12.0", str(Path("/Users/ana/AppData/Local/firefly-baton/cli/26.12.0")), "win32"
    )

    assert detail.endswith(f"upgrade with {PASTE_WINDOWS}")


def test_a_homebrew_keg_upgrades_with_brew() -> None:
    assert check(_direct(WHEEL), "26.12.0", CELLAR, "darwin") == HOMEBREW_OK


def test_a_homebrew_keg_installed_from_the_formula_s_staged_wheel_is_ok() -> None:
    """The formula downloads each wheel from the release (using: :nounzip) and pip installs it from the file Homebrew
    staged under the wheel's own name, so direct_url.json names that local file."""
    staged = "file:///private/tmp/firefly-baton-cli-20261224-41267-1x2y3z/firefly_baton_cli-26.12.0-py3-none-any.whl"

    assert check(_direct(staged, archive_info={}), "26.12.0", CELLAR, "darwin") == HOMEBREW_OK


@pytest.mark.parametrize(
    "url",
    [
        "file:///private/tmp/firefly-baton-cli-20261224-41267-1x2y3z/firefly_baton_cli-26.11.0-py3-none-any.whl",
        "file:///private/tmp/firefly-baton-cli-20261224-41267-1x2y3z/firefly_baton_sdk-26.12.0-py3-none-any.whl",
        "file:///private/tmp/firefly-baton-cli-20261224-41267-1x2y3z/firefly_baton_cli-26.12.0.tar.gz",
        "https://downloads.example.org/firefly_baton_cli-26.12.0-py3-none-any.whl",
    ],
)
def test_in_a_homebrew_keg_a_file_other_than_this_version_s_staged_wheel_fails(url: str) -> None:
    """Another version, another distribution's wheel, an sdist, a download from another host named as the wheel."""
    state, detail = check(_direct(url, archive_info={}), "26.12.0", CELLAR, "darwin")

    assert state == "fail"
    assert detail.startswith(f"baton was installed from {url}, which is not its wheel on baton's GitHub release:")


def test_a_development_checkout_is_ok() -> None:
    direct = _direct("file:///Users/ana/firefly-baton/packages/cli", dir_info={"editable": True})

    state, detail = check(direct, "26.12.0.dev0", "/Users/ana/firefly-baton/.venv", "darwin")

    assert (state, detail) == (
        "ok",
        f"a development checkout (editable): {Path('/Users/ana/firefly-baton/packages/cli')}",
    )


@pytest.mark.parametrize(
    ("prefix", "removal"),
    [
        (Path("/home/ana/.local/share/uv/tools/firefly-baton-cli"), "uv tool uninstall firefly-baton-cli"),
        (Path("/home/ana/.local/share/pipx/venvs/firefly-baton-cli"), "pipx uninstall firefly-baton-cli"),
        (Path("/home/ana/project/.venv"), "pip uninstall firefly-baton-cli"),
    ],
)
def test_an_install_by_name_from_an_index_fails_with_its_removal_and_the_paste_command(
    prefix: Path, removal: str
) -> None:
    """No ``direct_url.json``: pip and uv write none for a package they found by name on an index."""
    assert check(None, "26.12.0", str(prefix), "linux") == (
        "fail",
        "baton was installed from a package index, where anyone can publish its name: remove it with "
        f"{removal}, then install it with {PASTE}",
    )


LOOPBACK = "http://127.0.0.1:8123/firefly_baton_cli-26.12.0-py3-none-any.whl"
"""A local copy of the release, as the install scripts' tests serve it: the install script installs from it."""


def _script_root(root: Path) -> str:
    """The environment the install script builds, ``<root>/cli/<V>``, beside the marker it writes in ``<root>``."""
    (root / "cli" / "26.12.0").mkdir(parents=True)
    (root / ".baton-install").write_text("This folder holds the baton CLI's installation\n", encoding="utf-8")
    return str(root / "cli" / "26.12.0")


def test_the_install_script_s_environment_is_removed_with_its_uninstall_and_installed_again_in_its_folder(
    tmp_path: Path,
) -> None:
    """The script builds the environment with uv and no pip, and the paste command alone keeps a current release of
    the same version: its own uninstall of that folder removes it, and the paste command into it installs again."""
    root = tmp_path / "Lea Park" / "firefly-baton"

    state, detail = check(_direct(LOOPBACK), "26.12.0", _script_root(root), "linux")

    assert state == "fail"
    assert detail == (
        f"baton was installed from {LOOPBACK}, which is not its wheel on baton's GitHub release: remove it with "
        "curl --proto '=https' --tlsv1.2 -fsSL "
        "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | "
        f"BATON_INSTALL_DIR='{root}' BATON_ACTION=uninstall sh, then install it with "
        "curl --proto '=https' --tlsv1.2 -fsSL "
        "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | "
        f"BATON_INSTALL_DIR='{root}' sh"
    )


def test_on_windows_the_install_script_s_environment_is_removed_and_installed_again_in_powershell(
    tmp_path: Path,
) -> None:
    """PowerShell takes a quote in a single-quoted string doubled."""
    root = tmp_path / "O'Neil" / "firefly-baton"
    quoted = str(root).replace("'", "''")
    paste = "irm https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.ps1 | iex"

    _, detail = check(None, "26.12.0", _script_root(root), "win32", distribution="firefly-baton-sdk")

    assert detail == (
        "firefly-baton-sdk was installed from a package index, where anyone can publish its name: remove it with "
        f"$env:BATON_INSTALL_DIR = '{quoted}'; $env:BATON_ACTION = 'uninstall'; {paste}; "
        "Remove-Item Env:BATON_ACTION, Env:BATON_INSTALL_DIR, then install baton with "
        f"$env:BATON_INSTALL_DIR = '{quoted}'; {paste}; Remove-Item Env:BATON_INSTALL_DIR"
    )


def test_a_cli_folder_without_the_install_script_s_marker_is_removed_with_pip(tmp_path: Path) -> None:
    prefix = tmp_path / "work" / "cli" / "26.12.0"
    prefix.mkdir(parents=True)

    _, detail = check(_direct(LOOPBACK), "26.12.0", str(prefix), "linux")

    assert detail.endswith(f"remove it with pip uninstall firefly-baton-cli, then install it with {PASTE}")


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/someone/firefly-baton/releases/download/v26.12.0/firefly_baton_cli-26.12.0-py3-none-any.whl",
        WHEEL.replace("https://github.com/", "https://github.example/"),
        RELEASE.replace("v26.12.0", "v26.11.0") + "firefly_baton_cli-26.11.0-py3-none-any.whl",
        "http://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v26.12.0/firefly_baton_cli-26.12.0-py3-none-any.whl",
        RELEASE + "extra/firefly_baton_cli-26.12.0-py3-none-any.whl",
        "file:///tmp/dist/firefly_baton_cli-26.12.0-py3-none-any.whl",
        RELEASE + "firefly_baton_sdk-26.12.0-py3-none-any.whl",
        RELEASE + "firefly_baton_cli-26.11.0-py3-none-any.whl",
        "http://127.0.0.1:8123/firefly_baton_cli-26.12.0-py3-none-any.whl",
    ],
)
def test_a_file_that_is_not_this_release_s_wheel_of_the_cli_fails(url: str) -> None:
    """Another repository, another host, another release than the one installed, plain HTTP, a nested path, a local
    build, another distribution's wheel, another version's wheel in this release, a local copy of the release that
    the install scripts' tests serve."""
    state, detail = check(_direct(url), "26.12.0", "/home/ana/project/.venv", "linux")

    assert state == "fail"
    assert detail.startswith(f"baton was installed from {url}, which is not its wheel on baton's GitHub release:")


def test_a_release_install_of_the_four_distributions_says_so_in_one_line() -> None:
    every = {distribution: _release(distribution) for distribution in DISTRIBUTIONS}

    assert checks(every, RELEASE_PREFIX, "linux") == [
        ("ok", f"the GitHub release, baton 26.12.0 in {RELEASE_PREFIX}: upgrade with {PASTE}")
    ]


def test_an_sdk_installed_by_name_beside_a_release_cli_fails_and_names_the_sdk() -> None:
    found = {
        "firefly-baton-cli": _release("firefly-baton-cli"),
        "firefly-baton-protocol": _release("firefly-baton-protocol"),
        "firefly-baton-sdk": (None, "26.12.0"),
    }

    assert checks(found, RELEASE_PREFIX, "linux") == [
        ("ok", f"the GitHub release, baton 26.12.0 in {RELEASE_PREFIX}: upgrade with {PASTE}"),
        (
            "fail",
            "firefly-baton-sdk was installed from a package index, where anyone can publish its name: remove it "
            f"with pip uninstall firefly-baton-sdk, then install baton with {PASTE}",
        ),
    ]


def test_each_distribution_must_name_its_own_wheel() -> None:
    found = {
        "firefly-baton-cli": _release("firefly-baton-cli"),
        "firefly-baton-devkit-import": (_direct(WHEEL, archive_info={}), "26.12.0"),
    }

    lines = checks(found, RELEASE_PREFIX, "linux")

    assert [state for state, _ in lines] == ["ok", "fail"]
    assert lines[1][1].startswith(f"firefly-baton-devkit-import was installed from {WHEEL}, which is not its wheel")


def test_a_cli_without_installed_metadata_runs_from_files() -> None:
    assert checks({}, "/home/ana/project/.venv", "linux") == [
        ("warn", "no installed metadata of firefly-baton-cli: it runs from files")
    ]


def test_installed_reads_the_distributions_of_this_environment_from_their_metadata() -> None:
    """The suite runs the workspace's editable installs, whose direct_url.json names each package's folder."""
    found = installed()

    folders = {name: json.loads(found[name][0] or "{}")["url"].rsplit("/", 1)[-1] for name in found}
    assert {"firefly-baton-cli": "cli", "firefly-baton-sdk": "sdk", "firefly-baton-protocol": "protocol"}.items() <= (
        folders.items()
    )


def test_no_cli_text_suggests_an_install_by_name_from_an_index() -> None:
    """``uv tool install``, pipx and pip ask an index for baton's names, where anyone can publish them (ADR 0054):
    neither the CLI's sources nor the comments of its pyproject.toml tell anyone to run one."""
    import re

    import baton_cli

    pattern = re.compile(r"\b(?:uv tool install|pipx install|pip install)\b")
    package = Path(baton_cli.__file__).parent
    sources = [*sorted(package.rglob("*.py")), package.parents[1] / "pyproject.toml"]
    found = [
        f"{path.name}:{number}"
        for path in sources
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if pattern.search(line)
    ]

    assert sources
    assert found == []
