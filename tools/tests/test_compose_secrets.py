from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml

from baton_server.configuration import BrokerProperties
from tools.compose_secrets import ROOT, RUNTIME, main, write_secrets

COMPOSE_FILE = ROOT / "deploy/compose/compose.yaml"


def _variables(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines)


def _broker(server: dict[str, str]) -> BrokerProperties:
    """The broker settings of ``server.env`` as the server reads them (``PYFLY_BATON_BROKER_*``)."""
    return BrokerProperties.model_validate(
        {
            "client_secret": server["PYFLY_BATON_BROKER_CLIENT_SECRET"],
            "redirect_uri": server["PYFLY_BATON_BROKER_REDIRECT_URI"],
            "signing_keys": server["PYFLY_BATON_BROKER_SIGNING_KEYS"],
            "active_signing_key": server["PYFLY_BATON_BROKER_ACTIVE_SIGNING_KEY"],
        }
    )


def test_writes_one_environment_file_per_service_with_distinct_strong_passwords(tmp_path: Path) -> None:
    written, kept = write_secrets(tmp_path)

    postgres = _variables(tmp_path / "postgres.env")
    keycloak = _variables(tmp_path / "keycloak.env")
    passwords = [
        postgres["POSTGRES_PASSWORD"],
        keycloak["KC_BOOTSTRAP_ADMIN_PASSWORD"],
        keycloak["BATON_BROKER_CLIENT_SECRET"],
        keycloak["BATON_RESOURCE_CLIENT_SECRET"],
        keycloak["BATON_OPERATOR_CLIENT_SECRET"],
    ]
    assert sorted(path.name for path in written) == ["keycloak.env", "postgres.env", "server.env"]
    assert kept == []
    assert keycloak["KC_BOOTSTRAP_ADMIN_USERNAME"] == "admin"
    assert len(set(passwords)) == 5
    assert all(len(password) >= 40 for password in passwords)


def test_keycloak_and_the_server_hold_the_same_client_secrets_and_origin(tmp_path: Path) -> None:
    write_secrets(tmp_path, public_url="http://127.0.0.1:8765/")

    keycloak = _variables(tmp_path / "keycloak.env")
    server = _variables(tmp_path / "server.env")
    assert keycloak["BATON_PUBLIC_URL"] == server["PYFLY_BATON_PUBLIC_URL"] == "http://127.0.0.1:8765"
    assert server["PYFLY_SERVER_PORT"] == "8765"
    assert server["PYFLY_BATON_KEYCLOAK_CLIENT_SECRET"] == keycloak["BATON_RESOURCE_CLIENT_SECRET"]
    assert server["PYFLY_BATON_BROKER_CLIENT_SECRET"] == keycloak["BATON_BROKER_CLIENT_SECRET"]
    assert (server["PYFLY_BATON_KEYCLOAK_CLIENT_ID"], server["PYFLY_BATON_KEYCLOAK_REALM"]) == (
        "baton-resource",
        "baton",
    )


def test_the_console_signs_in_at_the_operator_realm_and_the_baton_realm_has_no_console_client(tmp_path: Path) -> None:
    write_secrets(tmp_path)

    keycloak = _variables(tmp_path / "keycloak.env")
    server = _variables(tmp_path / "server.env")
    assert server["PYFLY_BATON_OIDC_ISSUER"] == "http://localhost:8080/realms/operator"
    assert server["PYFLY_BATON_OIDC_CLIENT_ID"] == "baton-console"
    assert server["PYFLY_BATON_OIDC_CLIENT_SECRET"] == keycloak["BATON_OPERATOR_CLIENT_SECRET"]
    assert "BATON_CONSOLE_CLIENT_SECRET" not in keycloak


def test_the_broker_settings_are_complete_and_name_the_realms_broker_endpoint(tmp_path: Path) -> None:
    write_secrets(tmp_path)

    server = _variables(tmp_path / "server.env")
    broker = _broker(server)
    assert broker.configured
    assert broker.redirect_uri == "http://localhost:8080/realms/baton/broker/baton/endpoint"
    assert list(broker.key_ring()) == [broker.active_signing_key]
    # Connectors stay off until the developer turns them on; the realm they sign in at is named already.
    assert server["PYFLY_BATON_MCP_OAUTH_ISSUER"] == "http://localhost:8080/realms/baton"
    assert "PYFLY_BATON_MCP_OAUTH_ENABLED" not in server


def test_each_stack_gets_its_own_broker_key_ring_and_keeps_it_unless_forced(tmp_path: Path) -> None:
    write_secrets(tmp_path / "one")
    write_secrets(tmp_path / "two")
    first = _variables(tmp_path / "one" / "server.env")["PYFLY_BATON_BROKER_SIGNING_KEYS"]

    write_secrets(tmp_path / "one")
    again = _variables(tmp_path / "one" / "server.env")["PYFLY_BATON_BROKER_SIGNING_KEYS"]
    write_secrets(tmp_path / "one", force=True)
    forced = _variables(tmp_path / "one" / "server.env")

    assert first != _variables(tmp_path / "two" / "server.env")["PYFLY_BATON_BROKER_SIGNING_KEYS"]
    assert again == first
    assert forced["PYFLY_BATON_BROKER_SIGNING_KEYS"] != first
    assert _broker(forced).configured


def test_a_broken_key_ring_is_replaced_by_a_whole_new_one(tmp_path: Path) -> None:
    write_secrets(tmp_path)
    server = _variables(tmp_path / "server.env")
    server["PYFLY_BATON_BROKER_ACTIVE_SIGNING_KEY"] = "gone"
    (tmp_path / "server.env").write_text("".join(f"{name}={value}\n" for name, value in server.items()))

    write_secrets(tmp_path)

    repaired = _variables(tmp_path / "server.env")
    assert repaired["PYFLY_BATON_BROKER_SIGNING_KEYS"] != server["PYFLY_BATON_BROKER_SIGNING_KEYS"]
    assert _broker(repaired).configured


def test_an_older_stack_moves_the_console_to_the_operator_realm_and_keeps_what_keycloak_stores(tmp_path: Path) -> None:
    (tmp_path / "keycloak.env").write_text(
        "KC_BOOTSTRAP_ADMIN_USERNAME=admin\nKC_BOOTSTRAP_ADMIN_PASSWORD=first\nBATON_PUBLIC_URL=http://127.0.0.1:8000\n"
        "BATON_CONSOLE_CLIENT_SECRET=the-old-console-secret-of-the-baton-realm-000\n"
        "BATON_OPERATOR_CLIENT_SECRET=the-operator-realm-secret-keycloak-holds-0000\n"
    )
    (tmp_path / "server.env").write_text(
        "PYFLY_BATON_OIDC_ISSUER=http://localhost:8080/realms/baton\n"
        "PYFLY_BATON_OIDC_CLIENT_SECRET=the-old-console-secret-of-the-baton-realm-000\n"
    )

    write_secrets(tmp_path)

    keycloak = _variables(tmp_path / "keycloak.env")
    server = _variables(tmp_path / "server.env")
    assert keycloak["KC_BOOTSTRAP_ADMIN_PASSWORD"] == "first"  # noqa: S105 - the earlier test value
    assert "BATON_CONSOLE_CLIENT_SECRET" not in keycloak
    assert server["PYFLY_BATON_OIDC_ISSUER"] == "http://localhost:8080/realms/operator"
    assert server["PYFLY_BATON_OIDC_CLIENT_SECRET"] == "the-operator-realm-secret-keycloak-holds-0000"  # noqa: S105
    assert _broker(server).configured


def test_keycloak_reaches_the_server_at_a_host_compose_maps_to_the_host_gateway(tmp_path: Path) -> None:
    write_secrets(tmp_path, public_url="http://127.0.0.1:8765")
    write_secrets(tmp_path)  # a later run without --public-url keeps the stack's origin

    back_channel = urlsplit(_variables(tmp_path / "keycloak.env")["BATON_BACK_CHANNEL_URL"])
    keycloak = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))["services"]["keycloak"]
    assert (back_channel.scheme, back_channel.port, back_channel.path) == ("http", 8765, "")
    assert _variables(tmp_path / "server.env")["PYFLY_SERVER_PORT"] == "8765"
    assert f"{back_channel.hostname}:host-gateway" in keycloak["extra_hosts"]


def test_an_older_keycloak_file_gains_the_realm_values_and_keeps_its_admin_password(tmp_path: Path) -> None:
    (tmp_path / "keycloak.env").write_text("KC_BOOTSTRAP_ADMIN_USERNAME=admin\nKC_BOOTSTRAP_ADMIN_PASSWORD=first\n")

    written, _ = write_secrets(tmp_path)

    keycloak = _variables(tmp_path / "keycloak.env")
    assert tmp_path / "keycloak.env" in written
    assert keycloak["KC_BOOTSTRAP_ADMIN_PASSWORD"] == "first"  # noqa: S105 - the earlier test value
    assert (
        keycloak["BATON_BROKER_CLIENT_SECRET"]
        == _variables(tmp_path / "server.env")["PYFLY_BATON_BROKER_CLIENT_SECRET"]
    )


def test_a_missing_keycloak_file_takes_the_secret_the_server_already_has(tmp_path: Path) -> None:
    write_secrets(tmp_path)
    server = _variables(tmp_path / "server.env")
    (tmp_path / "keycloak.env").unlink()

    write_secrets(tmp_path)

    keycloak = _variables(tmp_path / "keycloak.env")
    assert keycloak["BATON_OPERATOR_CLIENT_SECRET"] == server["PYFLY_BATON_OIDC_CLIENT_SECRET"]
    assert keycloak["BATON_RESOURCE_CLIENT_SECRET"] == server["PYFLY_BATON_KEYCLOAK_CLIENT_SECRET"]
    assert keycloak["BATON_BROKER_CLIENT_SECRET"] == server["PYFLY_BATON_BROKER_CLIENT_SECRET"]
    assert _variables(tmp_path / "server.env") == server


def test_keeps_existing_secrets_unless_forced(tmp_path: Path) -> None:
    write_secrets(tmp_path)
    first = (tmp_path / "postgres.env").read_text(encoding="utf-8")
    first_broker = _variables(tmp_path / "keycloak.env")["BATON_BROKER_CLIENT_SECRET"]

    _, kept = write_secrets(tmp_path)
    kept_text = (tmp_path / "postgres.env").read_text(encoding="utf-8")
    write_secrets(tmp_path, force=True)
    forced_text = (tmp_path / "postgres.env").read_text(encoding="utf-8")
    forced = _variables(tmp_path / "keycloak.env")

    assert len(kept) == 3
    assert kept_text == first
    assert forced_text != first
    assert forced["BATON_BROKER_CLIENT_SECRET"] != first_broker
    assert (
        _variables(tmp_path / "server.env")["PYFLY_BATON_BROKER_CLIENT_SECRET"] == forced["BATON_BROKER_CLIENT_SECRET"]
    )


def test_a_public_url_that_is_no_origin_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="origin"):
        write_secrets(tmp_path, public_url="http://127.0.0.1:8000/console")


@pytest.mark.parametrize(
    "public_url",
    [
        "http://127.0.0.1\nX=1:8000",  # urlsplit drops the newline; the raw value added the line X=1:8000
        "http://127.0.0.1:8000\nX=1",
        "http://127.0.0.1:8000\n",
        "http://127.0.0.1:8000\rX=1",
        "http://127.0.0.1:8000\tX",
        " http://127.0.0.1:8000",
        "http://user@127.0.0.1:8000",
        "http://user:secret@127.0.0.1:8000",
        "http://127.0.0.1:8000#console",
        "http://127.0.0.1:8000?",
        "http://127.0.0.1:99999",
        "http://exa mple.org",
        "HTTP://127.0.0.1:8000",
    ],
)
def test_a_public_url_its_parsed_parts_do_not_rebuild_is_refused_before_a_file_is_written(
    tmp_path: Path, public_url: str
) -> None:
    with pytest.raises(ValueError, match="origin"):
        write_secrets(tmp_path, public_url=public_url)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("public_url", "origin"),
    [
        ("http://127.0.0.1:8765/", "http://127.0.0.1:8765"),
        ("https://baton.example.org", "https://baton.example.org"),
        ("http://[::1]:8000", "http://[::1]:8000"),
    ],
)
def test_an_origin_is_written_as_its_parts_rebuild_it(tmp_path: Path, public_url: str, origin: str) -> None:
    write_secrets(tmp_path, public_url=public_url)
    assert _variables(tmp_path / "server.env")["PYFLY_BATON_PUBLIC_URL"] == origin
    assert _variables(tmp_path / "keycloak.env")["BATON_PUBLIC_URL"] == origin


def test_the_command_refuses_a_public_url_with_a_newline_before_it_writes(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as refused:
        main(["--public-url", "http://127.0.0.1:8000\nPYFLY_BATON_PROFILE=prod"])
    assert refused.value.code == 2
    assert "is not an origin such as http://127.0.0.1:8000" in capsys.readouterr().err


def test_the_command_says_what_it_does_and_refuses_a_public_url_that_is_no_origin(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as shown:
        main(["--help"])
    usage = capsys.readouterr().out
    with pytest.raises(SystemExit) as refused:
        main(["--public-url", "http://127.0.0.1:8000/console"])
    error = capsys.readouterr().err

    assert shown.value.code == 0
    assert "usage:" in usage
    assert "Generate the secrets and settings of the local development stack" in usage
    assert refused.value.code == 2
    assert "is not an origin such as http://127.0.0.1:8000" in error


@pytest.mark.parametrize(("platform", "on_linux"), [("linux", True), ("darwin", False)])
def test_with_chat_connectors_on_linux_the_server_listens_where_keycloaks_container_reaches_its_broker(
    platform: str,
    on_linux: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # On Linux host.docker.internal is the Docker bridge's gateway, which a server on the loopback never answers; only
    # the broker of the chat connectors is called from a container, so the server stays on the loopback otherwise.
    monkeypatch.setattr("tools.compose_secrets.ROOT", tmp_path)
    monkeypatch.setattr("tools.compose_secrets.RUNTIME", tmp_path / "runtime")
    monkeypatch.setattr("sys.platform", platform)

    assert main([]) == 0
    printed = capsys.readouterr().out.splitlines()

    (server,) = [line for line in printed if line.startswith("baton server: ")]
    (connectors,) = [line for line in printed if line.startswith("chat connectors: ")]
    assert server.endswith(" and start it with PYFLY_SERVER_HOST=127.0.0.1 uv run baton-server")
    linux = (
        ", which on Linux is the Docker bridge's gateway, not 127.0.0.1: start the server with"
        " PYFLY_SERVER_HOST=0.0.0.0 then, and keep its port closed to other machines (a host firewall)"
    )
    assert connectors.endswith(f"Keycloak calls its broker at host.docker.internal{linux if on_linux else ''}")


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
