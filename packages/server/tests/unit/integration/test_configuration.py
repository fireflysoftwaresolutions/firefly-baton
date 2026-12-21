"""Server settings: origins, cookies per profile, OIDC, trusted proxies."""

import pytest

from baton_server.configuration import BatonSettings, ConfigurationError, MappingConfig, load_settings

OIDC = {
    "baton.oidc.issuer": "https://id.example.org/realms/firefly",
    "baton.oidc.client-id": "baton-console",
    "baton.oidc.client-secret": "s3cret",
}


def settings(**values: object) -> BatonSettings:
    return load_settings(MappingConfig(values))


def test_a_production_origin_uses_host_cookies_and_names_the_mcp_resource() -> None:
    loaded = settings(**{"pyfly.profiles.active": "prod", "baton.public-url": "https://baton.example.org/", **OIDC})
    assert loaded.cookie_name == "__Host-baton_session"
    assert loaded.mcp_resource == "https://baton.example.org/mcp"
    assert loaded.device_verification_uri == "https://baton.example.org/device"
    assert loaded.oidc is not None
    assert "s3cret" not in repr(loaded)


def test_the_test_profile_on_loopback_drops_the_host_prefix() -> None:
    loaded = settings(
        **{
            "pyfly.profiles.active": "test",
            "baton.public-url": "http://127.0.0.1:8123",
            "baton.trusted-proxies": "127.0.0.1",
        }
    )
    assert loaded.cookie_name == "baton_session"
    assert loaded.trusted_proxies == {"127.0.0.1"}


@pytest.mark.parametrize(
    "values",
    [
        {"pyfly.profiles.active": "prod", "baton.public-url": "http://127.0.0.1:8080", **OIDC},
        {"pyfly.profiles.active": "test", "baton.public-url": "http://baton.example.org"},
        {"pyfly.profiles.active": "prod", "baton.public-url": "https://baton.example.org"},
        {"pyfly.profiles.active": "test", "baton.public-url": "https://baton.example.org/app"},
        {"pyfly.profiles.active": "test"},
        {
            "pyfly.profiles.active": "test",
            "baton.public-url": "http://127.0.0.1",
            "baton.oidc.issuer": "https://id.example.org",
        },
        {
            "pyfly.profiles.active": "test",
            "baton.public-url": "http://127.0.0.1",
            "baton.trusted-proxies": "proxy.local",
        },
        {"pyfly.profiles.active": "staging", "baton.public-url": "https://baton.example.org"},
    ],
)
def test_unusable_settings_stop_the_server(values: dict[str, object]) -> None:
    with pytest.raises(ConfigurationError):
        load_settings(MappingConfig(values))
