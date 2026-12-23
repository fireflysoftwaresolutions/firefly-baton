"""The settings of organization sign-in (ADR 0049 decisions 8 and 15, D307): the key ring, the private and insecure
issuers, the DNS resolvers, and the prod profile refusing the emulation or a missing key ring."""

from __future__ import annotations

import base64

import pytest
from pyfly.core import Config

from baton_server.configuration import BatonProperties

OIDC = {"issuer": "https://id.example.org/realms/operator", "client-id": "baton-console", "client-secret": "s3cret"}
# A key of the ring as an operator writes it: 32 bytes in base64url (here the bytes 0 to 31).
KEY = base64.urlsafe_b64encode(bytes(range(32))).rstrip(b"=").decode()
RING = {"keys": f"k1={KEY}", "active-key": "k1"}


def bind(**baton: object) -> BatonProperties:
    return Config({"baton": {"public-url": "http://127.0.0.1:8080", "profile": "test", **baton}}).bind(BatonProperties)


def prod(**baton: object) -> BatonProperties:
    return bind(**{"profile": "prod", "public-url": "https://baton.example.org", "oidc": OIDC, **baton})


def test_production_starts_with_a_key_ring_and_no_emulation() -> None:
    loaded = prod(secrets=RING, identity={"private-issuers": "idp.corp.example"})
    assert loaded.secrets.key_ring() == {"k1": bytes(range(32))}
    assert loaded.identity.private_issuers == ("idp.corp.example",)
    assert KEY not in repr(loaded)
    assert KEY not in str(loaded.model_dump())


def test_production_refuses_to_start_without_a_key_ring() -> None:
    with pytest.raises(ValueError, match="key ring"):
        prod()


@pytest.mark.parametrize(
    "emulation",
    [
        {"entra-authority": "http://127.0.0.1:8080/realms"},
        {"google-issuer": "http://127.0.0.1:8080/realms/google"},
        {"insecure-issuers": "127.0.0.1"},
    ],
)
def test_production_refuses_every_emulation_setting(emulation: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="emulation"):
        prod(secrets=RING, identity={"emulation": emulation})


def test_the_test_profile_takes_the_emulation_and_runs_without_a_key_ring() -> None:
    loaded = bind(
        identity={
            "emulation": {
                "entra-authority": "http://127.0.0.1:8080/realms/",
                "insecure-issuers": "127.0.0.1, Keycloak",
            },
            "dns": {"nameservers": "127.0.0.1:5353, [::1]:53, 10.0.0.2"},
        }
    )
    assert loaded.identity.emulation.entra_authority == "http://127.0.0.1:8080/realms"
    assert loaded.identity.emulation.insecure_issuers == ("127.0.0.1", "keycloak")
    assert loaded.identity.dns.nameservers == (("127.0.0.1", 5353), ("::1", 53), ("10.0.0.2", 53))
    assert not loaded.secrets.configured


@pytest.mark.parametrize(
    ("secrets", "reason"),
    [
        ({"keys": "k1=" + "A" * 20, "active-key": "k1"}, "32 bytes"),
        ({"keys": "k1=not*base64*at*all*****************", "active-key": "k1"}, "k1"),
        ({"keys": f"k1={KEY}", "active-key": "k2"}, "names no key"),
        ({"keys": f"k1={KEY}"}, "together"),
        ({"active-key": "k1"}, "together"),
        ({"keys": f"bad key={KEY}", "active-key": "bad key"}, "key id"),
        ({"keys": KEY, "active-key": "k1"}, "pairs"),
        # A stray character inside a valid key is refused, never dropped (non-strict base64 would keep 32 bytes).
        ({"keys": f"k1={KEY[:20]}*{KEY[20:]}", "active-key": "k1"}, "k1 is not base64url"),
        ({"keys": f"k1={KEY[:20]}+{KEY[20:]}", "active-key": "k1"}, "k1 is not base64url"),
        ({"keys": f"k1={KEY},k1={base64.urlsafe_b64encode(bytes(32)).decode()}", "active-key": "k1"}, "twice"),
    ],
)
def test_an_unusable_key_ring_stops_the_server(secrets: dict[str, str], reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        bind(secrets=secrets)


@pytest.mark.parametrize(
    ("identity", "reason"),
    [
        ({"private-issuers": "idp corp"}, "private-issuers"),
        ({"emulation": {"insecure-issuers": "http://keycloak"}}, "insecure-issuers"),
        ({"emulation": {"entra-authority": "keycloak/realms"}}, "entra-authority"),
        ({"emulation": {"entra-authorty": "http://127.0.0.1:8080/realms"}}, "entra_authorty"),
        ({"dns": {"nameservers": "dns.example"}}, "not an IP address"),
        ({"dns": {"nameservers": "10.0.0.2:0"}}, "port"),
    ],
)
def test_unusable_identity_settings_stop_the_server(identity: dict[str, object], reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        bind(identity=identity)


def test_an_emulation_setting_from_the_environment_binds_despite_its_split_echo() -> None:
    """pyfly also splits ``BATON_IDENTITY_EMULATION_ENTRA_AUTHORITY`` at each underscore; that echo is not a typo."""
    loaded = bind(
        identity={
            "emulation": {
                "entra-authority": "http://127.0.0.1:8080/realms",
                "entra": {"authority": "http://127.0.0.1:8080/realms"},
                "insecure": {"issuers": "keycloak"},
            }
        }
    )
    assert loaded.identity.emulation.entra_authority == "http://127.0.0.1:8080/realms"
    assert loaded.identity.emulation.insecure_issuers == ("keycloak",)
    with pytest.raises(ValueError, match="entra"):
        bind(identity={"emulation": {"entra": {"authorty": "http://127.0.0.1:8080/realms"}}})
