from __future__ import annotations

import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from tools.ci_native_services import (
    COMPOSE_FILE,
    KEYCLOAK_SHA256,
    Keycloak,
    ServiceError,
    expected_sha256,
    extract,
    is_ready,
    keycloak_version,
    main,
    postgres_url,
    prepare,
    start_command,
    verified_archive,
)

SERVICE_FILE = "[postgres]\nhost=localhost\nport=5432\nuser=postgres\npassword=p@ss:word\ndbname=postgres\n"


def _service_file(tmp_path: Path) -> Path:
    path = tmp_path / "pg_service.conf"
    path.write_text(SERVICE_FILE, encoding="utf-8")
    return path


def _archive(tmp_path: Path, version: str) -> Path:
    archive = tmp_path / f"keycloak-{version}.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        script = b"#!/bin/sh\n"
        entry = tarfile.TarInfo(f"keycloak-{version}/bin/kc.sh")
        entry.size, entry.mode = len(script), 0o755
        bundle.addfile(entry, io.BytesIO(script))
    return archive


def test_the_postgres_url_comes_from_the_service_file_with_its_password_quoted(tmp_path: Path) -> None:
    assert postgres_url(_service_file(tmp_path)) == "postgresql://postgres:p%40ss%3Aword@localhost:5432/postgres"


def test_a_file_without_a_service_is_refused(tmp_path: Path) -> None:
    empty = tmp_path / "pg_service.conf"
    empty.write_text("", encoding="utf-8")

    with pytest.raises(ServiceError, match="no PostgreSQL connection service file"):
        postgres_url(empty)


def test_the_keycloak_version_is_the_one_compose_pins() -> None:
    compose = "    image: quay.io/keycloak/keycloak:26.8.4@sha256:787cf57bff6f1b363a17e15bb87e08b9\n"

    assert keycloak_version(compose) == "26.8.4"


def test_the_version_compose_pins_today_has_a_recorded_digest() -> None:
    version = keycloak_version(COMPOSE_FILE.read_text(encoding="utf-8"))

    assert len(expected_sha256(version)) == 64


def test_a_version_without_a_recorded_digest_is_refused_with_what_to_do() -> None:
    with pytest.raises(ServiceError, match=r"add the digest of keycloak-99\.1\.0\.tar\.gz"):
        expected_sha256("99.1.0")


def test_an_archive_with_another_digest_is_refused_and_removed(tmp_path: Path) -> None:
    archive = _archive(tmp_path, "26.8.4")

    with pytest.raises(ServiceError, match="expected"):
        verified_archive(archive, KEYCLOAK_SHA256["26.8.4"])
    assert not archive.exists()


def test_an_archive_with_the_recorded_digest_is_kept(tmp_path: Path) -> None:
    archive = _archive(tmp_path, "26.8.4")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()

    assert verified_archive(archive, digest) == archive


def test_extract_keeps_the_start_script_executable(tmp_path: Path) -> None:
    home = extract(_archive(tmp_path, "26.8.4"), tmp_path / "work", "26.8.4")

    assert (home / "bin" / "kc.sh").stat().st_mode & 0o100


def test_windows_starts_kc_bat_through_cmd_and_others_kc_sh(tmp_path: Path) -> None:
    windows = start_command(tmp_path, "win32", 8180, 9000)
    macos = start_command(tmp_path, "darwin", 8180, 9000)

    assert windows[:3] == ["cmd.exe", "/c", str(tmp_path / "bin" / "kc.bat")]
    assert macos[0] == str(tmp_path / "bin" / "kc.sh")
    assert macos[1:] == ["start-dev", "--http-port=8180", "--http-management-port=9000", "--health-enabled=true"]


@pytest.mark.parametrize(
    ("answer", "ready"),
    [(b'{"status": "UP"}', True), (b'{"status": "DOWN"}', False), (b"<html>", False), (b"[]", False)],
)
def test_keycloak_is_ready_only_when_its_readiness_says_up(answer: bytes, ready: bool) -> None:
    assert is_ready(answer) is ready


def test_linux_needs_no_native_services(tmp_path: Path) -> None:
    assert prepare("linux", {}, tmp_path) is None


def test_without_the_postgres_setup_step_the_native_runners_fail(tmp_path: Path) -> None:
    with pytest.raises(ServiceError, match="PGSERVICEFILE is not set"):
        prepare("win32", {}, tmp_path)


def test_the_native_runners_get_the_suite_settings_and_the_password_is_masked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def started(home: Path, platform: str, log: Path) -> Keycloak:
        assert (home / "bin" / "kc.sh").is_file()
        return Keycloak("http://127.0.0.1:8180", "admin", "s3cret")

    lines = prepare(
        "darwin",
        {"PGSERVICEFILE": str(_service_file(tmp_path))},
        tmp_path / "work",
        start=started,
        fetch=lambda version, folder: _archive(tmp_path, version),
    )

    assert lines == [
        "BATON_E2E_POSTGRES_URL=postgresql://postgres:p%40ss%3Aword@localhost:5432/postgres",
        "BATON_E2E_KEYCLOAK_URL=http://127.0.0.1:8180",
        "BATON_E2E_KEYCLOAK_ADMIN=admin",
        "BATON_E2E_KEYCLOAK_ADMIN_PASSWORD=s3cret",
    ]
    assert capsys.readouterr().out.splitlines()[0] == "::add-mask::s3cret"


def test_on_linux_the_environment_file_is_left_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "linux")
    env_file = tmp_path / "github_env"
    env_file.write_text("A=1\n", encoding="utf-8")

    assert main(["--env-file", str(env_file), "--work", str(tmp_path / "work")]) == 0
    assert env_file.read_text(encoding="utf-8") == "A=1\n"
