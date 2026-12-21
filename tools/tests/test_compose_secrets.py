from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from tools.compose_secrets import ROOT, RUNTIME, write_secrets


def _variables(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines)


def test_writes_one_environment_file_per_service_with_distinct_strong_passwords(tmp_path: Path) -> None:
    written, kept = write_secrets(tmp_path)

    postgres = _variables(tmp_path / "postgres.env")
    keycloak = _variables(tmp_path / "keycloak.env")
    passwords = [postgres["POSTGRES_PASSWORD"], keycloak["KC_BOOTSTRAP_ADMIN_PASSWORD"]]
    assert sorted(path.name for path in written) == ["keycloak.env", "postgres.env"]
    assert kept == []
    assert keycloak["KC_BOOTSTRAP_ADMIN_USERNAME"] == "admin"
    assert len(set(passwords)) == 2
    assert all(len(password) >= 40 for password in passwords)


def test_keeps_existing_secrets_unless_forced(tmp_path: Path) -> None:
    write_secrets(tmp_path)
    first = (tmp_path / "postgres.env").read_text(encoding="utf-8")

    _, kept = write_secrets(tmp_path)
    kept_text = (tmp_path / "postgres.env").read_text(encoding="utf-8")
    write_secrets(tmp_path, force=True)
    forced_text = (tmp_path / "postgres.env").read_text(encoding="utf-8")

    assert len(kept) == 2
    assert kept_text == first
    assert forced_text != first


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_only_the_owner_can_read_the_secrets(tmp_path: Path) -> None:
    write_secrets(tmp_path / "runtime")

    assert stat.S_IMODE((tmp_path / "runtime").stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "runtime/postgres.env").stat().st_mode) == 0o600


def test_git_ignores_the_generated_secrets() -> None:
    target = (RUNTIME / "postgres.env").relative_to(ROOT)

    result = subprocess.run(["git", "check-ignore", "--quiet", str(target)], cwd=ROOT, check=False)

    assert result.returncode == 0, f"{target} is not ignored by git"
