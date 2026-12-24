"""The requirements file the release's refusal checks install from: one package's hashes changed, nothing else.

Each test writes a requirements file the way tools/export_requirements.py does (a header, every pin with its hashes,
markers, ``# via`` notes), changes one package, and compares the whole result with the text worked out by hand.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tools.release_tamper import ZERO, main

ROOT = Path(__file__).resolve().parents[2]
CLI_WHEEL = "7564c9afe539fe8da0882f6000b3bf93d2d737b52cbaed1027dd3462d4244304"
CLI_URL = (
    "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v26.12.0/"
    "firefly_baton_cli-26.12.0-py3-none-any.whl"
)
HTTPX_WHEEL = "6734dcf742ced6e8018e45d3f9f7728975b6b3e1085a24f3e2c056069d858bd1"
HTTPX_SDIST = "700928ee6c1f4213795e67c47eba8f8553639069fea89199f71d654e38edc593"
SSE_WHEEL = "1c2b2f0aa9d1d9b4e4d4b1bd51b2c0f2c1e2c3d4e5f60718293a4b5c6d7e8f90"
PYWIN = "e0c11dcd4af1b9a2ae64de5b2e3dbd3db0cdbe4ea33fd1d7f4ad56ed07dc3b1b"
KEYRING = ("0b6c5c3a1f6e4d2c9a8b7e6d5c4b3a291807f6e5d4c3b2a1908f7e6d5c4b3a29", "f" * 64)


def _requirements(
    cli: str = CLI_WHEEL, httpx: tuple[str, str] = (HTTPX_WHEEL, HTTPX_SDIST), keyring: tuple[str, str] = KEYRING
) -> str:
    return (
        "# firefly-baton-cli 26.12.0 and every package it and its extras (devkit, watch) install, at the version the\n"
        f"# the CLI's line reads firefly-baton-cli @ <its wheel's URL> --hash=sha256:{CLI_WHEEL}\n"
        f"firefly-baton-cli @ {CLI_URL} \\\n"
        f"    --hash=sha256:{cli}\n"
        "httpx==0.29.0 \\\n"
        f"    --hash=sha256:{httpx[0]} \\\n"
        f"    --hash=sha256:{httpx[1]}\n"
        "    # via firefly-baton-sdk\n"
        "httpx-sse==0.4.3 \\\n"
        f"    --hash=sha256:{SSE_WHEEL}\n"
        f"keyring==25.7.0 --hash=sha256:{keyring[0]} --hash=sha256:{keyring[1]}\n"
        "pywin32-ctypes==0.2.3 ; sys_platform == 'win32' \\\n"
        f"    --hash=sha256:{PYWIN}\n"
    )


@pytest.mark.parametrize(
    ("package", "expected", "pin"),
    [
        ("firefly-baton-cli", _requirements(cli=ZERO), f"firefly-baton-cli @ {CLI_URL}"),
        ("httpx", _requirements(httpx=(ZERO, ZERO)), "httpx==0.29.0"),
        ("Firefly_Baton.CLI", _requirements(cli=ZERO), f"firefly-baton-cli @ {CLI_URL}"),
        ("keyring", _requirements(keyring=(ZERO, ZERO)), "keyring==25.7.0"),
    ],
    ids=[
        "the CLI's wheel by its release URL, not the comment that quotes its hash",
        "every file of a dependency, its sibling httpx-sse kept",
        "a name as pip compares it",
        "two hashes on one line",
    ],
)
def test_every_hash_of_the_package_is_changed_and_every_other_byte_is_kept(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], package: str, expected: str, pin: str
) -> None:
    (tmp_path / "requirements.txt").write_text(_requirements(), encoding="utf-8", newline="\n")

    assert main([str(tmp_path / "requirements.txt"), package, "--out", str(tmp_path / "tampered.txt")]) == 0
    assert (tmp_path / "tampered.txt").read_bytes() == expected.encode()
    assert pin in capsys.readouterr().out


@pytest.mark.parametrize(
    ("text", "package"),
    [
        (_requirements(), "platformdirs"),
        (_requirements(), "httpx-ss"),
        ("httpx==0.29.0\n    # via firefly-baton-sdk\n", "httpx"),
    ],
    ids=["a package the file does not pin", "only a prefix of a pinned name", "a pin without a hash"],
)
def test_a_package_with_no_hash_to_change_is_refused_and_nothing_is_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str, package: str
) -> None:
    (tmp_path / "requirements.txt").write_text(text, encoding="utf-8", newline="\n")

    assert main([str(tmp_path / "requirements.txt"), package, "--out", str(tmp_path / "tampered.txt")]) == 1
    assert f"no hash of {package}" in capsys.readouterr().err
    assert not (tmp_path / "tampered.txt").exists()


def test_help_describes_the_tool() -> None:
    result = subprocess.run(
        [sys.executable, "tools/release_tamper.py", "--help"], cwd=ROOT, capture_output=True, text=True, check=False
    )

    assert result.returncode == 0, result.stderr
    assert "usage: release_tamper.py" in result.stdout
    assert "--require-hashes" in result.stdout
