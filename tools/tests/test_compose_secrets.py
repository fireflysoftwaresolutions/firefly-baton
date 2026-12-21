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
    passwords = [
        postgres["POSTGRES_PASSWORD"],
        keycloak["KC_BOOTSTRAP_ADMIN_PASSWORD"],
        keycloak["BATON_CONSOLE_CLIENT_SECRET"],
        keycloak["BATON_RESOURCE_CLIENT_SECRET"],
    ]
    assert sorted(path.name for path in written) == ["keycloak.env", "postgres.env", "server.env"]
    assert kept == []
    assert keycloak["KC_BOOTSTRAP_ADMIN_USERNAME"] == "admin"
    assert len(set(passwords)) == 4
    assert all(len(password) >= 40 for password in passwords)


def test_keycloak_and_the_server_hold_the_same_client_secrets_and_origin(tmp_path: Path) -> None:
    write_secrets(tmp_path, public_url="http://127.0.0.1:8765/")

    keycloak = _variables(tmp_path / "keycloak.env")
    server = _variables(tmp_path / "server.env")
    assert keycloak["BATON_PUBLIC_URL"] == server["PYFLY_BATON_PUBLIC_URL"] == "http://127.0.0.1:8765"
    assert server["PYFLY_SERVER_PORT"] == "8765"
    assert server["PYFLY_BATON_OIDC_CLIENT_SECRET"] == keycloak["BATON_CONSOLE_CLIENT_SECRET"]
    assert server["PYFLY_BATON_KEYCLOAK_CLIENT_SECRET"] == keycloak["BATON_RESOURCE_CLIENT_SECRET"]
    assert server["PYFLY_BATON_OIDC_ISSUER"] == "http://localhost:8080/realms/baton"
    assert server["PYFLY_BATON_OIDC_CLIENT_ID"] == "baton-console"
    assert (server["PYFLY_BATON_KEYCLOAK_CLIENT_ID"], server["PYFLY_BATON_KEYCLOAK_REALM"]) == (
        "baton-resource",
        "baton",
    )


def test_an_older_keycloak_file_gains_the_realm_values_and_keeps_its_admin_password(tmp_path: Path) -> None:
    (tmp_path / "keycloak.env").write_text("KC_BOOTSTRAP_ADMIN_USERNAME=admin\nKC_BOOTSTRAP_ADMIN_PASSWORD=first\n")

    written, _ = write_secrets(tmp_path)

    keycloak = _variables(tmp_path / "keycloak.env")
    assert tmp_path / "keycloak.env" in written
    assert keycloak["KC_BOOTSTRAP_ADMIN_PASSWORD"] == "first"  # noqa: S105 - the earlier test value
    assert (
        keycloak["BATON_CONSOLE_CLIENT_SECRET"] == _variables(tmp_path / "server.env")["PYFLY_BATON_OIDC_CLIENT_SECRET"]
    )


def test_a_missing_keycloak_file_takes_the_secret_the_server_already_has(tmp_path: Path) -> None:
    write_secrets(tmp_path)
    server = _variables(tmp_path / "server.env")
    (tmp_path / "keycloak.env").unlink()

    write_secrets(tmp_path)

    keycloak = _variables(tmp_path / "keycloak.env")
    assert keycloak["BATON_CONSOLE_CLIENT_SECRET"] == server["PYFLY_BATON_OIDC_CLIENT_SECRET"]
    assert keycloak["BATON_RESOURCE_CLIENT_SECRET"] == server["PYFLY_BATON_KEYCLOAK_CLIENT_SECRET"]
    assert _variables(tmp_path / "server.env") == server


def test_keeps_existing_secrets_unless_forced(tmp_path: Path) -> None:
    write_secrets(tmp_path)
    first = (tmp_path / "postgres.env").read_text(encoding="utf-8")
    first_console = _variables(tmp_path / "keycloak.env")["BATON_CONSOLE_CLIENT_SECRET"]

    _, kept = write_secrets(tmp_path)
    kept_text = (tmp_path / "postgres.env").read_text(encoding="utf-8")
    write_secrets(tmp_path, force=True)
    forced_text = (tmp_path / "postgres.env").read_text(encoding="utf-8")
    forced = _variables(tmp_path / "keycloak.env")

    assert len(kept) == 3
    assert kept_text == first
    assert forced_text != first
    assert forced["BATON_CONSOLE_CLIENT_SECRET"] != first_console
    assert (
        _variables(tmp_path / "server.env")["PYFLY_BATON_OIDC_CLIENT_SECRET"] == forced["BATON_CONSOLE_CLIENT_SECRET"]
    )


def test_a_public_url_that_is_no_origin_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="origin"):
        write_secrets(tmp_path, public_url="http://127.0.0.1:8000/console")


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_only_the_owner_can_read_the_secrets(tmp_path: Path) -> None:
    write_secrets(tmp_path / "runtime")

    assert stat.S_IMODE((tmp_path / "runtime").stat().st_mode) == 0o700
    for name in ("postgres.env", "keycloak.env", "server.env"):
        assert stat.S_IMODE((tmp_path / "runtime" / name).stat().st_mode) == 0o600, name


def test_git_ignores_the_generated_secrets() -> None:
    for name in ("postgres.env", "keycloak.env", "server.env"):
        target = (RUNTIME / name).relative_to(ROOT)

        result = subprocess.run(["git", "check-ignore", "--quiet", str(target)], cwd=ROOT, check=False)

        assert result.returncode == 0, f"{target} is not ignored by git"
