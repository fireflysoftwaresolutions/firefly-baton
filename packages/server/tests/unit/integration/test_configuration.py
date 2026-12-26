"""Server properties bound from pyfly's Config: origins, cookies per profile, OIDC, trusted proxies."""

import re
from pathlib import Path

import pytest
from pyfly.core import Config

from baton_server.configuration import BatonProperties

OIDC = {"issuer": "https://id.example.org/realms/firefly", "client-id": "baton-console", "client-secret": "s3cret"}
SECRETS = {"keys": "k1=" + "A" * 43, "active-key": "k1"}
RESOURCES = Path(__file__).resolve().parents[3] / "src" / "baton_server" / "resources"
REPOSITORY = Path(__file__).resolve().parents[5]
LISTENERS = 2
"""Connections each worker holds outside its pool: the live stream's and the lesson cache's LISTEN."""


def bind(**baton: object) -> BatonProperties:
    return Config({"baton": baton}).bind(BatonProperties)


def test_a_production_origin_uses_host_cookies_and_names_the_mcp_resource() -> None:
    loaded = bind(profile="prod", **{"public-url": "https://baton.example.org/", "oidc": OIDC, "secrets": SECRETS})
    assert loaded.public_url == "https://baton.example.org"
    assert loaded.cookie_name == "__Host-baton_session"
    assert loaded.csrf_cookie_name == "__Host-baton_csrf"
    assert loaded.mcp_resource == "https://baton.example.org/mcp"
    assert loaded.device_verification_uri == "https://baton.example.org/device"
    assert loaded.oidc.configured
    assert "s3cret" not in repr(loaded)
    assert "AAAA" not in repr(loaded)


def test_the_test_profile_on_loopback_drops_the_host_prefix() -> None:
    loaded = bind(profile="test", **{"public-url": "http://127.0.0.1:8123", "trusted-proxies": "127.0.0.1, ::1"})
    assert loaded.cookie_name == "baton_session"
    assert loaded.trusted_proxy_addresses == {"127.0.0.1", "::1"}


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        ({"profile": "prod", "public-url": "http://127.0.0.1:8080", "oidc": OIDC}, "HTTPS"),
        ({"profile": "test", "public-url": "http://baton.example.org"}, "HTTPS"),
        ({"profile": "prod", "public-url": "https://baton.example.org"}, "prod profile needs"),
        ({"profile": "prod", "public-url": "https://baton.example.org", "oidc": OIDC}, "key ring"),
        (
            {
                "profile": "prod",
                "public-url": "https://baton.example.org",
                "oidc": OIDC,
                "secrets": SECRETS,
                "identity": {"emulation": {"entra-authority": "http://127.0.0.1:8080/realms"}},
            },
            "emulation",
        ),
        ({"profile": "test", "public-url": "https://baton.example.org/app"}, "origin"),
        ({"profile": "test"}, "public_url"),
        (
            {"profile": "test", "public-url": "http://127.0.0.1", "oidc": {"issuer": "https://id.example.org"}},
            "together",
        ),
        ({"profile": "test", "public-url": "http://127.0.0.1", "trusted-proxies": "proxy.local"}, "not an IP"),
        ({"profile": "staging", "public-url": "https://baton.example.org"}, "profile"),
    ],
)
def test_unusable_settings_stop_the_server(values: dict[str, object], reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        bind(**values)


@pytest.mark.parametrize("profile", ["dev", "test"])
def test_the_packaged_profiles_bind(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYFLY_BATON_PUBLIC_URL", raising=False)
    config = Config.from_file(RESOURCES / "pyfly.yaml", active_profiles=[profile])
    loaded = config.bind(BatonProperties)
    assert loaded.profile == profile
    assert config.get("pyfly.cqrs.enabled") in (True, "true")
    assert config.get("pyfly.web.problem-details.enabled") in (False, "false")


def test_the_prod_profile_takes_its_origin_and_identity_provider_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYFLY_BATON_PUBLIC_URL", "https://baton.example.org")
    monkeypatch.setenv("PYFLY_BATON_OIDC_ISSUER", "https://id.example.org/realms/firefly")
    monkeypatch.setenv("PYFLY_BATON_OIDC_CLIENT_ID", "baton-console")
    monkeypatch.setenv("PYFLY_BATON_OIDC_CLIENT_SECRET", "s3cret")
    monkeypatch.setenv("PYFLY_BATON_SECRETS_KEYS", "k1=" + "A" * 43)
    monkeypatch.setenv("PYFLY_BATON_SECRETS_ACTIVE_KEY", "k1")
    loaded = Config.from_file(RESOURCES / "pyfly.yaml", active_profiles=["prod"]).bind(BatonProperties)
    assert loaded.profile == "prod"
    assert loaded.secure_origin
    assert loaded.oidc.client_secret is not None
    assert loaded.oidc.client_secret.get_secret_value() == "s3cret"
    assert loaded.secrets.active_key == "k1"
    assert list(loaded.secrets.key_ring()) == ["k1"]


@pytest.mark.parametrize("profile", ["dev", "test", "prod"])
def test_the_management_port_serves_no_admin_dashboard_in_any_packaged_profile(profile: str) -> None:
    """pyfly's own defaults switch its unauthenticated admin dashboard on (``/admin`` on the management port); baton
    switches it off, so the port answers only health, info and metrics (docs/operations.md)."""
    config = Config.from_file(RESOURCES / "pyfly.yaml", active_profiles=[profile])
    assert str(config.get("pyfly.admin.enabled", "false")).lower() not in ("true", "1", "yes")


@pytest.mark.parametrize("profile", ["dev", "test", "prod"])
def test_two_replicas_of_the_images_workers_fit_postgresqls_connections_with_the_v1_pool(profile: str) -> None:
    """ADR 0057: a v1 replica runs the image's 4 workers, each with a pool of 10 and an overflow of 5 beside its
    LISTEN connections, and the two replicas of a deployment fit inside its PostgreSQL's max_connections."""
    config = Config.from_file(RESOURCES / "pyfly.yaml", active_profiles=[profile])
    pool = int(config.get("pyfly.data.relational.pool.size"))
    overflow = int(config.get("pyfly.data.relational.pool.max-overflow"))
    image = (REPOSITORY / "deploy" / "docker" / "Dockerfile").read_text(encoding="utf-8")
    named = re.search(r"\bPYFLY_SERVER_WORKERS=(\d+)", image)
    workers = int(named.group(1)) if named else 0
    postgres = (REPOSITORY / "deploy" / "postgres" / "postgresql.baton.conf").read_text(encoding="utf-8")
    limit = re.search(r"^max_connections = (\d+)", postgres, re.MULTILINE)
    assert limit is not None

    assert (pool, overflow, workers) == (10, 5, 4)
    assert 2 * workers * (pool + overflow + LISTENERS) <= int(limit.group(1))
