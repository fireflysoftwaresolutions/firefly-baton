"""The Homebrew formula written from a release's wheels and uv.lock.

The tests write a dist folder with baton's three wheels and a small uv.lock, then compare the formula with the text
Homebrew must get: baton from its wheels on the release's GitHub URL (baton is on no index, ADR 0054), and every other
package from files.pythonhosted.org at the version the lock pins, for macOS and the formula's Python only.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

HERE = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    # By path: the repository's packaging/ folder must never shadow the `packaging` library on sys.path.
    spec = importlib.util.spec_from_file_location("baton_homebrew_formula", HERE / "formula.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


formula = _load()

VERSION = "26.12.0"
# The wheels' bytes, with their SHA-256 worked out once with hashlib.
CLI = (b"wheel of the cli\n", "6191160c9a7cfefe77a8471033be88732fc5191b0c40978c2c3210b10f62505b")
SDK = (b"wheel of the sdk\n", "ed8506a3ac213bd54f80a071a7e44782ea1d5f507b8a740e67c09bebc2c2a9f4")
PROTOCOL = (b"wheel of the protocol\n", "67243fb9a50a63b20307f35a39296e604aea1e00ebf25af55cb19841d1d95b1b")
RELEASE = f"https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v{VERSION}"
CLI_URL = f"{RELEASE}/firefly_baton_cli-{VERSION}-py3-none-any.whl"
SDK_URL = f"{RELEASE}/firefly_baton_sdk-{VERSION}-py3-none-any.whl"
PROTOCOL_URL = f"{RELEASE}/firefly_baton_protocol-{VERSION}-py3-none-any.whl"
PYPI = "https://files.pythonhosted.org/packages/0a/1b/2c3d"

LOCK = f"""\
version = 1
requires-python = ">=3.11"

[[package]]
name = "firefly-baton-cli"
version = "{VERSION}"
source = {{ editable = "packages/cli" }}
dependencies = [
    {{ name = "firefly-baton-protocol" }},
    {{ name = "firefly-baton-sdk" }},
    {{ name = "keyring" }},
]

[package.optional-dependencies]
devkit = [{{ name = "firefly-baton-devkit-import" }}]

[[package]]
name = "firefly-baton-devkit-import"
version = "{VERSION}"
source = {{ editable = "packages/devkit-import" }}

[[package]]
name = "firefly-baton-protocol"
version = "{VERSION}"
source = {{ editable = "packages/protocol" }}

[[package]]
name = "firefly-baton-sdk"
version = "{VERSION}"
source = {{ editable = "packages/sdk" }}
dependencies = [
    {{ name = "firefly-baton-protocol" }},
    {{ name = "httpx", extra = ["http2"] }},
]

[[package]]
name = "h2"
version = "4.3.0"
source = {{ registry = "https://pypi.org/simple" }}
wheels = [{{ url = "{PYPI}/h2-4.3.0-py3-none-any.whl", hash = "sha256:{"2" * 64}", size = 61 }}]

[[package]]
name = "httpx"
version = "0.29.0"
source = {{ registry = "https://pypi.org/simple" }}
sdist = {{ url = "{PYPI}/httpx-0.29.0.tar.gz", hash = "sha256:{"3" * 64}", size = 141 }}
wheels = [{{ url = "{PYPI}/httpx-0.29.0-py3-none-any.whl", hash = "sha256:{"9" * 64}", size = 73 }}]

[package.optional-dependencies]
http2 = [{{ name = "h2" }}]

[[package]]
name = "importlib-metadata"
version = "8.7.0"
source = {{ registry = "https://pypi.org/simple" }}
sdist = {{ url = "{PYPI}/importlib_metadata-8.7.0.tar.gz", hash = "sha256:{"4" * 64}", size = 55 }}

[[package]]
name = "jaraco-classes"
version = "3.4.0"
source = {{ registry = "https://pypi.org/simple" }}
sdist = {{ url = "{PYPI}/jaraco.classes-3.4.0.tar.gz", hash = "sha256:{"5" * 64}", size = 11 }}
wheels = [
    {{ url = "{PYPI}/jaraco.classes-3.4.0-cp314-cp314-macosx_11_0_arm64.whl", hash = "sha256:{"a" * 64}", size = 9 }},
]

[[package]]
name = "keyring"
version = "25.7.0"
source = {{ registry = "https://pypi.org/simple" }}
dependencies = [
    {{ name = "importlib-metadata", marker = "python_full_version < '3.12'" }},
    {{ name = "jaraco-classes" }},
    {{ name = "pywin32-ctypes", marker = "sys_platform == 'win32'" }},
    {{ name = "secretstorage", marker = "sys_platform == 'linux'" }},
]
sdist = {{ url = "{PYPI}/keyring-25.7.0.tar.gz", hash = "sha256:{"6" * 64}", size = 63 }}

[[package]]
name = "pywin32-ctypes"
version = "0.2.3"
source = {{ registry = "https://pypi.org/simple" }}
sdist = {{ url = "{PYPI}/pywin32-ctypes-0.2.3.tar.gz", hash = "sha256:{"7" * 64}", size = 29 }}

[[package]]
name = "secretstorage"
version = "3.5.0"
source = {{ registry = "https://pypi.org/simple" }}
dependencies = [{{ name = "cryptography" }}]
sdist = {{ url = "{PYPI}/secretstorage-3.5.0.tar.gz", hash = "sha256:{"8" * 64}", size = 19 }}
"""

FORMULA = f"""\
# Written by packaging/homebrew/formula.py from the release's wheels and uv.lock: do not edit it by hand.
# The release workflow writes the tap's copy from the files it published on its GitHub release.
class FireflyBatonCli < Formula
  include Language::Python::Virtualenv

  desc "Plan, claim and hand over shared work with your team and its AI agents"
  homepage "https://github.com/fireflysoftwaresolutions/firefly-baton"
  url "{CLI_URL}", using: :nounzip
  sha256 "{CLI[1]}"
  license "Apache-2.0"

  depends_on :macos
  depends_on "python@3.14"

  # baton's distributions install from their pure-Python wheels: from an sdist, Homebrew would build
  # their build backend, uv_build, from source with a Rust toolchain it downloads first.
  resource "firefly-baton-protocol" do
    url "{PROTOCOL_URL}", using: :nounzip
    sha256 "{PROTOCOL[1]}"
  end

  resource "firefly-baton-sdk" do
    url "{SDK_URL}", using: :nounzip
    sha256 "{SDK[1]}"
  end

  # Every other package at the version uv.lock pins, as macOS and Python 3.14 need it: from its pure-Python
  # wheel when it has one, as an sdist's build backend can need a compiler too.
  resource "h2" do
    url "{PYPI}/h2-4.3.0-py3-none-any.whl", using: :nounzip
    sha256 "{"2" * 64}"
  end

  resource "httpx" do
    url "{PYPI}/httpx-0.29.0-py3-none-any.whl", using: :nounzip
    sha256 "{"9" * 64}"
  end

  resource "jaraco-classes" do
    url "{PYPI}/jaraco.classes-3.4.0.tar.gz"
    sha256 "{"5" * 64}"
  end

  resource "keyring" do
    url "{PYPI}/keyring-25.7.0.tar.gz"
    sha256 "{"6" * 64}"
  end

  def install
    venv = virtualenv_create(libexec, "python3.14")
    venv.pip_install resources
    venv.pip_install_and_link buildpath/"firefly_baton_cli-{VERSION}-py3-none-any.whl"
  end

  test do
    assert_match "usage: baton", shell_output("#{{bin}}/baton --help")
    assert_match "not signed in", shell_output("#{{bin}}/baton whoami 2>&1", 2)
  end
end
"""


def _dist(tmp_path: Path, version: str = VERSION, sdk_version: str = VERSION) -> Path:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / f"firefly_baton_cli-{version}-py3-none-any.whl").write_bytes(CLI[0])
    (dist / f"firefly_baton_sdk-{sdk_version}-py3-none-any.whl").write_bytes(SDK[0])
    (dist / f"firefly_baton_protocol-{version}-py3-none-any.whl").write_bytes(PROTOCOL[0])
    (dist / f"firefly_baton_cli-{version}.tar.gz").write_bytes(
        b"the sdist is a release file, not one Homebrew installs\n"
    )
    return dist


def _lock(tmp_path: Path, text: str = LOCK) -> Path:
    path = tmp_path / "uv.lock"
    path.write_text(text)
    return path


def test_baton_comes_from_its_wheels_and_the_rest_at_the_locked_versions_for_macos(tmp_path: Path) -> None:
    """Left out: the devkit extra, Windows-only and Linux-only packages (with what only they need), and what
    Python 3.11 needs but 3.14 does not. Kept: an extra a dependency asks for. A pure-Python wheel wins over an
    sdist; an sdist wins over a wheel built for one platform."""
    assert formula.render(_dist(tmp_path), _lock(tmp_path)) == FORMULA


WATCH_LOCK = (
    LOCK.replace(
        'devkit = [{{ name = "firefly-baton-devkit-import" }}]'.replace("{{", "{").replace("}}", "}"),
        'devkit = [{ name = "firefly-baton-devkit-import" }]\nwatch = [{ name = "watchfiles" }]',
    )
    + f"""
[[package]]
name = "anyio"
version = "4.16.0"
source = {{ registry = "https://pypi.org/simple" }}
sdist = {{ url = "{PYPI}/anyio-4.16.0.tar.gz", hash = "sha256:{"b" * 64}", size = 21 }}
wheels = [{{ url = "{PYPI}/anyio-4.16.0-py3-none-any.whl", hash = "sha256:{"c" * 64}", size = 13 }}]

[[package]]
name = "watchfiles"
version = "1.3.0"
source = {{ registry = "https://pypi.org/simple" }}
dependencies = [{{ name = "anyio" }}]
sdist = {{ url = "{PYPI}/watchfiles-1.3.0.tar.gz", hash = "sha256:{"d" * 64}", size = 108 }}
wheels = [
    {{ url = "{PYPI}/watchfiles-1.3.0-cp310-abi3-macosx_10_12_x86_64.whl", hash = "sha256:{"e" * 64}", size = 399 }},
    {{ url = "{PYPI}/watchfiles-1.3.0-cp310-abi3-macosx_11_0_arm64.whl", hash = "sha256:{"f" * 64}", size = 397 }},
    {{ url = "{PYPI}/watchfiles-1.3.0-cp310-abi3-manylinux_2_17_x86_64.whl", hash = "sha256:{"0" * 64}", size = 458 }},
    {{ url = "{PYPI}/watchfiles-1.3.0-cp310-abi3-win_amd64.whl", hash = "sha256:{"1" * 64}", size = 290 }},
]
"""
)


def test_the_folder_watcher_comes_from_its_mac_wheels_per_architecture_never_a_rust_build(tmp_path: Path) -> None:
    """The CLI's watch extra (ADR 0039, D448): watchfiles has no pure-Python wheel, and its sdist builds with Rust,
    so the formula takes its abi3 wheel of each Mac architecture; anyio, which it needs, comes as any package."""
    text = formula.render(_dist(tmp_path), _lock(tmp_path, WATCH_LOCK))

    assert (
        "  on_arm do\n"
        '    resource "watchfiles" do\n'
        f'      url "{PYPI}/watchfiles-1.3.0-cp310-abi3-macosx_11_0_arm64.whl", using: :nounzip\n'
        f'      sha256 "{"f" * 64}"\n'
        "    end\n"
        "  end\n"
    ) in text
    assert (
        "  on_intel do\n"
        '    resource "watchfiles" do\n'
        f'      url "{PYPI}/watchfiles-1.3.0-cp310-abi3-macosx_10_12_x86_64.whl", using: :nounzip\n'
        f'      sha256 "{"e" * 64}"\n'
        "    end\n"
        "  end\n"
    ) in text
    assert f'  resource "anyio" do\n    url "{PYPI}/anyio-4.16.0-py3-none-any.whl", using: :nounzip\n' in text
    assert "watchfiles-1.3.0.tar.gz" not in text
    assert 'depends_on "rust"' not in text


@pytest.mark.parametrize(
    ("marker", "holds"),
    [
        ("sys_platform == 'linux'", False),
        ("sys_platform == 'darwin'", True),
        ("platform_python_implementation != 'PyPy'", True),
        ("implementation_name != 'PyPy'", True),
        ("python_full_version < '3.15'", True),
        ("python_full_version < '3.12'", False),
        ("python_version >= '3.10' and os_name == 'nt'", False),
        ("(sys_platform == 'win32' or sys_platform == 'darwin') and python_version > '3.9'", True),
        ("'Dar' in platform_system", True),
        ("os_name not in 'nt java'", True),
        ("python_full_version == '3.14'", True),
        ("python_full_version ~= '3.13'", True),
        ("python_version ~= '3.12.1'", False),
        ("os_name === 'posix'", True),
    ],
)
def test_markers_hold_for_macos_and_the_formulas_python(marker: str, holds: bool) -> None:
    assert formula.evaluate(marker) is holds


@pytest.mark.parametrize(
    "marker",
    ["platform_release ~= '23'", "platform_machine == 'arm64'", "sys_platform <= 'z'", "os_name == 'posix' )"],
)
def test_a_marker_the_formula_cannot_decide_for_every_mac_is_refused(marker: str) -> None:
    """One formula serves Apple silicon and Intel Macs on any macOS release: a marker on either cannot be decided."""
    with pytest.raises(formula.FormulaError, match=re.escape(f'cannot evaluate the marker "{marker}"')):
        formula.evaluate(marker)


def test_a_lock_with_two_entries_of_a_dependency_and_no_version_to_choose_is_refused(tmp_path: Path) -> None:
    second = LOCK[LOCK.index('[[package]]\nname = "keyring"') :].replace('version = "25.7.0"', 'version = "25.6.0"', 1)

    with pytest.raises(
        formula.FormulaError, match=re.escape("uv.lock has 2 entries of keyring for this dependency; run uv lock")
    ):
        formula.render(_dist(tmp_path), _lock(tmp_path, LOCK + "\n" + second))


def test_a_locked_file_without_a_sha256_is_refused(tmp_path: Path) -> None:
    lock = LOCK.replace(f'hash = "sha256:{"6" * 64}"', f'hash = "md5:{"6" * 32}"')

    with pytest.raises(formula.FormulaError, match=re.escape("keyring 25.7.0: uv.lock gives no SHA-256 of")):
        formula.render(_dist(tmp_path), _lock(tmp_path, lock))


def test_a_package_without_an_sdist_or_a_pure_wheel_is_refused(tmp_path: Path) -> None:
    lock = LOCK.replace(
        f'sdist = {{ url = "{PYPI}/keyring-25.7.0.tar.gz", hash = "sha256:{"6" * 64}", size = 63 }}', ""
    )

    with pytest.raises(formula.FormulaError, match=r"keyring 25\.7\.0 has no sdist and no py3-none-any wheel"):
        formula.render(_dist(tmp_path), _lock(tmp_path, lock))


def test_a_dist_without_baton_wheels_names_the_command_that_builds_them(tmp_path: Path) -> None:
    dist = _dist(tmp_path)
    (dist / f"firefly_baton_sdk-{VERSION}-py3-none-any.whl").unlink()

    with pytest.raises(formula.FormulaError) as refused:
        formula.render(dist, _lock(tmp_path))

    assert str(refused.value) == (
        f"{dist} has no firefly_baton_sdk-{VERSION}-py3-none-any.whl: build the release's files with "
        "tools/release_dists.py build"
    )


def test_wheels_of_two_releases_are_refused(tmp_path: Path) -> None:
    with pytest.raises(formula.FormulaError, match=r"has no firefly_baton_sdk-26\.12\.0-py3-none-any\.whl"):
        formula.render(_dist(tmp_path, sdk_version="26.11.4"), _lock(tmp_path))


def test_formula_takes_batons_wheels_from_the_release_url(tmp_path: Path) -> None:
    text = formula.render(_dist(tmp_path), _lock(tmp_path))

    # by default the tag's release; every other package stays on files.pythonhosted.org at the locked version
    urls = re.findall(r'url "([^"]+)"', text)
    assert [url for url in urls if "firefly_baton_" in url] == [CLI_URL, PROTOCOL_URL, SDK_URL]
    assert [url for url in urls if "firefly_baton_" not in url]
    assert all(url.startswith("https://files.pythonhosted.org/") for url in urls if "firefly_baton_" not in url)


def test_a_url_base_points_the_baton_wheels_at_local_files_for_a_test_install(tmp_path: Path) -> None:
    dist = _dist(tmp_path)

    text = formula.render(dist, _lock(tmp_path), url_base=dist.as_uri())

    assert f'url "{dist.as_uri()}/firefly_baton_cli-{VERSION}-py3-none-any.whl", using: :nounzip' in text
    assert f'url "{dist.as_uri()}/firefly_baton_sdk-{VERSION}-py3-none-any.whl", using: :nounzip' in text
    assert f'url "{PYPI}/keyring-25.7.0.tar.gz"' in text
    assert CLI_URL not in text


def test_writing_it_again_changes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "firefly-baton-cli.rb"
    arguments = ["--dist", str(_dist(tmp_path)), "--lock", str(_lock(tmp_path)), "--out", str(out)]

    assert formula.main(arguments) == 0
    assert formula.main(arguments) == 0

    assert out.read_text() == FORMULA
    assert capsys.readouterr().out.splitlines() == [
        f"formula: wrote {out}: firefly-baton-cli {VERSION}, 2 baton wheels and 4 packages from uv.lock",
        f"formula: {out} is current",
    ]


def test_it_writes_only_where_out_says_and_never_into_the_repository(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        formula.main(["--dist", str(_dist(tmp_path)), "--lock", str(_lock(tmp_path))])

    assert stopped.value.code == 2
    assert "the following arguments are required: --out" in capsys.readouterr().err
    assert not (HERE / "firefly-baton-cli.rb").exists()


def test_a_refusal_exits_1_with_its_reason(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    assert formula.main(["--dist", str(empty), "--lock", str(_lock(tmp_path)), "--out", str(tmp_path / "f.rb")]) == 1
    assert capsys.readouterr().err == (
        f"formula: {empty} holds no firefly_baton_cli wheel: build the release's files with "
        "tools/release_dists.py build\n"
    )


def test_the_repositorys_lock_gives_the_cli_what_it_needs_on_macos(tmp_path: Path) -> None:
    lock = HERE.parents[1] / "uv.lock"
    version = formula.locked_version(lock, "firefly-baton-cli")

    text = formula.render(_dist(tmp_path, version, version), lock)

    resources = {line.split('"')[1] for line in text.splitlines() if line.startswith('  resource "')}
    assert {"firefly-baton-protocol", "firefly-baton-sdk", "keyring", "httpx", "platformdirs"} <= resources
    assert not {"secretstorage", "jeepney", "cryptography", "cffi", "pycparser", "pywin32-ctypes"} & resources
    assert "firefly-baton-devkit-import" not in resources
