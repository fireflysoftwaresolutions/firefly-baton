"""What each wheel and sdist of a release holds, and the metadata it carries, before anything is published.

Each test writes a wheel and an sdist the way ``uv build`` lays them out (the package, its dist-info with METADATA
and the license files; the sdist's top folder with PKG-INFO and the same files), gets one thing wrong, and asserts
what the check reports.
"""

from __future__ import annotations

import io
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from tools.check_packaging import LICENSE_FIX, ROOT, main, problems

VERSION = "26.12.0"
NAME = "firefly-baton-cli"
STEM = "firefly_baton_cli"
WHEEL = f"{STEM}-{VERSION}-py3-none-any.whl"
SDIST = f"{STEM}-{VERSION}.tar.gz"
README = "# `firefly-baton-cli`\n\nInstall it with `uv tool install firefly-baton-cli`.\n"
# A baton token's shape (identity/domain/tokens.py), made up here: never a real one.
BATON_TOKEN = "btn" + "_dev_" + "A1b2C3d4E5" * 4 + "xyz" + "_" + "Q9w8E7"

FIELDS: dict[str, str | list[str]] = {
    "Metadata-Version": "2.4",
    "Name": NAME,
    "Version": VERSION,
    "Summary": "The baton command for shared work.",
    "License-Expression": "Apache-2.0",
    "License-File": "LICENSE",
    "Classifier": [
        "Operating System :: MacOS",
        "Operating System :: Microsoft :: Windows",
        "Operating System :: POSIX :: Linux",
        "Programming Language :: Python :: 3.11",
    ],
    "Requires-Python": ">=3.11",
    "Project-URL": ["Repository, https://github.com/fireflysoftwaresolutions/firefly-baton"],
    "Description-Content-Type": "text/markdown",
}


def _metadata(fields: dict[str, str | list[str]], readme: str) -> str:
    lines: list[str] = []
    for key, value in fields.items():
        lines += [f"{key}: {item}" for item in ([value] if isinstance(value, str) else value)]
    return "\n".join(lines) + "\n\n" + readme


def _wheel(
    dist: Path,
    files: dict[str, str] | None = None,
    fields: dict[str, str | list[str]] | None = None,
    readme: str = README,
    license_files: tuple[str, ...] = ("LICENSE", "NOTICE"),
    name: str = WHEEL,
) -> Path:
    info = f"{STEM}-{VERSION}.dist-info"
    path = dist / name
    with zipfile.ZipFile(path, "w") as wheel:
        for member, text in {
            "baton_cli/__init__.py": "",
            "baton_cli/main.py": "def main(): ...\n",
            **(files or {}),
        }.items():
            wheel.writestr(member, text)
        wheel.writestr(f"{info}/METADATA", _metadata({**FIELDS, **(fields or {})}, readme))
        wheel.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nTag: py3-none-any\n")
        for license_file in license_files:
            wheel.writestr(f"{info}/licenses/{license_file}", f"{license_file} text\n")
    return path


def _sdist(
    dist: Path,
    files: dict[str, str] | None = None,
    fields: dict[str, str | list[str]] | None = None,
    license_files: tuple[str, ...] = ("LICENSE", "NOTICE"),
) -> Path:
    top = f"{STEM}-{VERSION}"
    members = {
        "PKG-INFO": _metadata({**FIELDS, **(fields or {})}, README),
        "pyproject.toml": '[project]\nname = "firefly-baton-cli"\n',
        **{license_file: f"{license_file} text\n" for license_file in license_files},
        "README.md": README,
        "src/baton_cli/__init__.py": "",
        **(files or {}),
    }
    path = dist / SDIST
    with tarfile.open(path, "w:gz") as sdist:
        for member, text in members.items():
            data = text.encode()
            entry = tarfile.TarInfo(f"{top}/{member}")
            entry.size = len(data)
            sdist.addfile(entry, io.BytesIO(data))
    return path


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    folder = tmp_path / "dist"
    folder.mkdir()
    (folder / ".gitignore").write_text("*\n")  # uv build writes it; nothing uploads it
    return folder


def test_a_clean_wheel_and_sdist_at_the_tags_version_pass(dist: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _wheel(dist)
    _sdist(dist)

    assert main([str(dist), f"v{VERSION}"]) == 0
    assert capsys.readouterr().out == f"check_packaging: the 2 files in {dist} are fit to publish as {VERSION}\n"


def test_a_wheel_without_its_license_file_is_refused(dist: Path) -> None:
    _wheel(dist, license_files=("NOTICE",))

    assert problems(dist, VERSION) == [
        f'{WHEEL}: no {STEM}-{VERSION}.dist-info/licenses/LICENSE; add license-files = ["LICENSE", "NOTICE"] to '
        "pyproject.toml and run tools/build_integrations.py, which copies both beside it"
    ]


def test_a_wheel_and_an_sdist_without_the_notice_are_refused(dist: Path) -> None:
    _wheel(dist, license_files=("LICENSE",))
    _sdist(dist, license_files=("LICENSE",))

    assert problems(dist, VERSION) == [
        f"{WHEEL}: no {STEM}-{VERSION}.dist-info/licenses/NOTICE; {LICENSE_FIX}",
        f"{SDIST}: no {STEM}-{VERSION}/NOTICE; {LICENSE_FIX}",
    ]


@pytest.mark.parametrize(
    "member",
    ["tests/test_main.py", "baton_cli/tests/fixtures/answer.json", "baton_cli/test_login.py", "conftest.py"],
)
def test_a_wheel_that_ships_tests_is_refused(dist: Path, member: str) -> None:
    _wheel(dist, files={member: "def test_it(): ...\n"})

    assert problems(dist, VERSION) == [f"{WHEEL}: ships tests ({member}); keep tests outside the package's src"]


def test_a_wheel_with_compiled_caches_is_refused(dist: Path) -> None:
    _wheel(dist, files={"baton_cli/__pycache__/main.cpython-313.pyc": "\x00"})

    assert problems(dist, VERSION) == [
        f"{WHEEL}: ships compiled caches (baton_cli/__pycache__/main.cpython-313.pyc); build from a clean checkout"
    ]


@pytest.mark.parametrize("member", ["baton_cli/.env", "baton_cli/certs/server.pem", "id_ed25519", ".pypirc"])
def test_a_file_named_like_a_secret_is_refused(dist: Path, member: str) -> None:
    _wheel(dist, files={member: "nothing secret, only the name\n"})

    assert problems(dist, VERSION) == [
        f"{WHEEL}: {member} is a secret's kind of file; remove it and rotate it if it was ever real"
    ]


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        # Each made-up secret is joined from two halves at run time, so that no literal in this file is one.
        ("-----BEGIN OPENSSH " + "PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n", "a private key"),
        ('value = "gh' + "p_" + "a1B2c3D4e5" * 4 + '"\n', "a GitHub token"),
        ("value = pypi" + "-AgEIcHlwaS5vcmc" + "Q1w2E3r4T5y6U7i8O9p0" * 3 + "\n", "a PyPI token"),
        ("value = AK" + "IA" + "Q7W2E9R4T6Y1U3I8" + "\n", "an AWS access key"),
        (f"value = {BATON_TOKEN}\n", "a baton token"),
        ("value = 'sk-" + "ant-api03-" + "AbC1dE2fG3" * 9 + "'\n", "an Anthropic key"),
        ("value = sk-" + "proj-" + "AbC1dE2fG3" * 5 + "\n", "an OpenAI key"),
        # A key in a JSON or Python string: its line breaks are the two characters backslash and n.
        (
            '{"private_key": "-----BEGIN PRIVATE ' + 'KEY-----\\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\\n"}\n',
            "a private key",
        ),
        # An encrypted PKCS#1 key: its Proc-Type and DEK-Info headers and a blank line come before the body.
        (
            "-----BEGIN RSA " + "PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,3F17F5316E2BAC89\n\n"
            "b3BlbnNzaC1rZXktdjEAAAAA\n",
            "a private key",
        ),
        ("value = sk-" + "AbC1dE2fG3hI4jK5lM6n" + "T3Blbk" + "FJ" + "oP7qR8sT9uV0wX1yZ2aB" + "\n", "an OpenAI key"),
    ],
    # Named by kind, so the test ids, and the JUnit reports and caches that keep them, never spell a made-up secret.
    ids=[
        "private-key",
        "github-token",
        "pypi-token",
        "aws-access-key",
        "baton-token",
        "anthropic-key",
        "openai-key",
        "private-key-in-a-string",
        "encrypted-pkcs1-key",
        "legacy-openai-key",
    ],
)
def test_a_key_or_token_inside_a_file_is_refused(dist: Path, text: str, kind: str) -> None:
    _wheel(dist, files={"baton_cli/settings.py": text})

    assert problems(dist, VERSION) == [
        f"{WHEEL}: baton_cli/settings.py holds {kind}; remove it, rotate it, and build again"
    ]


def test_code_that_only_describes_a_token_passes(dist: Path) -> None:
    """The CLI redacts tokens: the patterns it matches, and the prefixes it names, are not secrets."""
    _wheel(
        dist,
        files={
            "baton_cli/redact.py": 'TOKEN = re.compile(r"btn_[a-z]{3}_[0-9A-Za-z]{43}_[0-9A-Za-z]{6}")\n'
            'GITHUB = re.compile(r"ghp_[A-Za-z0-9]{36}")\nprint("-----BEGIN PRIVATE KEY----- marks a key")\n'
            'HINT = "-----BEGIN PRIVATE KEY-----\\n[base64 body]\\n-----END PRIVATE KEY-----"\n'  # gitleaks:allow
            'OPENAI = re.compile(r"sk-[A-Za-z0-9]{20}T3BlbkFJ[A-Za-z0-9]{20}")\n'
        },
    )

    assert problems(dist, VERSION) == []


def test_a_wheel_whose_version_is_not_the_tags_is_refused(dist: Path) -> None:
    _wheel(dist, fields={"Version": "26.12.0.dev0"})

    assert problems(dist, VERSION) == [
        f"{WHEEL}: its metadata says version 26.12.0.dev0, the tag says {VERSION}; run "
        f"tools/release_version.py set {VERSION} and build again"
    ]


def test_the_metadata_people_read_is_complete(dist: Path) -> None:
    _wheel(
        dist,
        fields={
            "Summary": "",
            "Requires-Python": ">=3.13",
            "Classifier": ["Operating System :: MacOS"],
            "Project-URL": [],
            "License-Expression": [],
            "Description-Content-Type": "text/x-rst",
        },
    )

    assert problems(dist, VERSION) == [
        f"{WHEEL}: no summary; set description in pyproject.toml",
        f'{WHEEL}: no license expression; set license = "Apache-2.0" in pyproject.toml',
        f'{WHEEL}: requires Python >=3.13; the clients run on 3.11 and later (requires-python = ">=3.11")',
        f"{WHEEL}: no project URLs; add [project.urls] with the repository",
        f"{WHEEL}: no classifier Operating System :: Microsoft :: Windows",
        f"{WHEEL}: no classifier Operating System :: POSIX :: Linux",
        f"{WHEEL}: no classifier Programming Language :: Python :: 3.11",
        f'{WHEEL}: its description is text/x-rst, not Markdown; set readme = "README.md"',
    ]


def test_a_readme_link_that_leads_nowhere_outside_the_repository_is_refused(dist: Path) -> None:
    """The README travels inside the file without the repository around it: a relative file link leads nowhere."""
    readme = (
        README + "\nSee [the reference](../../docs/cli.md), [Install](#install) and [uv](https://docs.astral.sh/uv/).\n"
    )
    _wheel(dist, readme=readme)

    assert problems(dist, VERSION) == [
        f"{WHEEL}: its description links to ../../docs/cli.md, which leads nowhere outside the repository; link to "
        "the file on GitHub"
    ]


def test_an_sdist_is_checked_for_its_license_secrets_and_version(dist: Path) -> None:
    _sdist(dist, files={"src/baton_cli/.env": "BATON_TOKEN=\n"}, fields={"Version": "26.11.3"}, license_files=())

    assert problems(dist, VERSION) == [
        f"{SDIST}: no {STEM}-{VERSION}/LICENSE; {LICENSE_FIX}",
        f"{SDIST}: no {STEM}-{VERSION}/NOTICE; {LICENSE_FIX}",
        f"{SDIST}: src/baton_cli/.env is a secret's kind of file; remove it and rotate it if it was ever real",
        f"{SDIST}: its metadata says version 26.11.3, the tag says {VERSION}; run "
        f"tools/release_version.py set {VERSION} and build again",
    ]


def test_a_folder_without_distributions_is_a_wrong_argument(dist: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(dist), f"v{VERSION}"]) == 2
    assert capsys.readouterr().err == (
        f"check_packaging: {dist} holds no wheel or sdist; build them with tools/release_dists.py build\n"
    )


def test_a_tag_that_names_no_release_is_a_wrong_argument(dist: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _wheel(dist)

    assert main([str(dist), "v26.12.0-rc1"]) == 2
    assert "is not a release tag" in capsys.readouterr().err


def test_problems_exit_1_and_say_nothing_may_be_published(dist: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _wheel(dist, license_files=("LICENSE",))

    assert main([str(dist), f"v{VERSION}"]) == 1
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"check_packaging: 1 problem in {dist}; nothing of it may be published"
    )


def test_it_runs_as_a_script_with_the_runners_python(dist: Path) -> None:
    """The release workflow runs it with python3, outside the workspace's environment."""
    _wheel(dist)

    result = subprocess.run(
        [sys.executable, "-I", str(ROOT / "tools" / "check_packaging.py"), str(dist), f"v{VERSION}"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert (result.returncode, result.stderr) == (0, "")
