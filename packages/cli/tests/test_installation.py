"""How the CLI was installed, as ``baton doctor`` reports it (ADR 0054, contracts/packaging.md "Distribution")."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from baton_cli.installation import check

RELEASE = "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v26.12.0/"
WHEEL = RELEASE + "firefly_baton_cli-26.12.0-py3-none-any.whl"
PASTE = (
    "curl --proto '=https' --tlsv1.2 -fsSL "
    "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | sh"
)
PASTE_WINDOWS = (
    "irm https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.ps1 | iex"
)


def _direct(url: str, **info: object) -> str:
    """A ``direct_url.json`` as pip and uv write it (PEP 610)."""
    return json.dumps({"url": url, **info})


def test_the_install_script_s_release_install_is_ok_and_upgrades_with_the_paste_command() -> None:
    prefix = str(Path("/home/ana/.local/share/firefly-baton/cli/26.12.0"))

    state, detail = check(_direct(WHEEL, archive_info={"hashes": {"sha256": "0" * 64}}), "26.12.0", prefix, "linux")

    assert state == "ok"
    assert detail == f"the GitHub release, baton 26.12.0 in {prefix}: upgrade with {PASTE}"


def test_on_windows_the_upgrade_is_the_powershell_paste_command() -> None:
    _, detail = check(
        _direct(WHEEL), "26.12.0", str(Path("/Users/ana/AppData/Local/firefly-baton/cli/26.12.0")), "win32"
    )

    assert detail.endswith(f"upgrade with {PASTE_WINDOWS}")


def test_a_homebrew_keg_upgrades_with_brew() -> None:
    prefix = str(Path("/opt/homebrew/Cellar/firefly-baton-cli/26.12.0/libexec"))

    assert check(_direct(WHEEL), "26.12.0", prefix, "darwin") == (
        "ok",
        "Homebrew, baton 26.12.0 from the GitHub release: upgrade with brew upgrade firefly-baton-cli",
    )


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


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/someone/firefly-baton/releases/download/v26.12.0/firefly_baton_cli-26.12.0-py3-none-any.whl",
        WHEEL.replace("https://github.com/", "https://github.example/"),
        RELEASE.replace("v26.12.0", "v26.11.0") + "firefly_baton_cli-26.11.0-py3-none-any.whl",
        "http://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v26.12.0/firefly_baton_cli-26.12.0-py3-none-any.whl",
        RELEASE + "extra/firefly_baton_cli-26.12.0-py3-none-any.whl",
        "file:///tmp/dist/firefly_baton_cli-26.12.0-py3-none-any.whl",
    ],
)
def test_a_file_that_is_not_one_of_this_release_s_fails(url: str) -> None:
    """Another repository, another host, another release than the one installed, plain HTTP, a nested path, a local
    build."""
    state, detail = check(_direct(url), "26.12.0", "/home/ana/project/.venv", "linux")

    assert state == "fail"
    assert detail.startswith(f"baton was installed from {url}, which is no file of baton's GitHub release:")


def test_no_cli_text_suggests_an_install_by_name_from_an_index() -> None:
    """``uv tool install``, pipx and pip ask an index for baton's names, where anyone can publish them (ADR 0054)."""
    import re

    import baton_cli

    pattern = re.compile(r"\b(?:uv tool install|pipx install|pip install)\b")
    sources = sorted(Path(baton_cli.__file__).parent.rglob("*.py"))
    found = [
        f"{path.name}:{number}"
        for path in sources
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if pattern.search(line)
    ]

    assert sources
    assert found == []
