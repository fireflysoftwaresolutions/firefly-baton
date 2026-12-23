"""Every sign-in setting an operator sets from the environment binds from it: pyfly binds a ``PYFLY_*`` variable to
a key only when ``resources/pyfly.yaml`` declares that key, and otherwise splits the name at every underscore, so an
undeclared key's variable is silently ignored."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pyfly.core import Config

from baton_server.configuration import BatonProperties

RESOURCES = Path(__file__).resolve().parents[3] / "src" / "baton_server" / "resources"


def _bound(monkeypatch: pytest.MonkeyPatch, **variables: str) -> BatonProperties:
    monkeypatch.setenv("PYFLY_BATON_PUBLIC_URL", "http://127.0.0.1:8080")
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    return Config.from_file(RESOURCES / "pyfly.yaml", active_profiles=["test"]).bind(BatonProperties)


def test_the_sign_in_button_s_name_binds_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded = _bound(monkeypatch, PYFLY_BATON_OIDC_PROVIDER_NAME="Acme sign-in")
    assert loaded.oidc.provider_name == "Acme sign-in"


def test_the_break_glass_second_factor_binds_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded = _bound(
        monkeypatch,
        PYFLY_BATON_OIDC_SECOND_FACTOR_AMR="hwk",
        PYFLY_BATON_OIDC_SECOND_FACTOR_ACR="urn:acme:loa:2,urn:acme:loa:3",
    )
    assert loaded.oidc.second_factor.amr == ("hwk",)
    assert loaded.oidc.second_factor.acr == ("urn:acme:loa:2", "urn:acme:loa:3")


def test_unset_second_factor_values_keep_the_rfc_8176_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded = _bound(monkeypatch)
    assert loaded.oidc.second_factor.amr == ("mfa", "otp", "hwk", "swk")
    assert loaded.oidc.second_factor.acr == ()
    assert loaded.oidc.provider_name is None


def test_the_broker_binds_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    der = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    key = base64.urlsafe_b64encode(der).rstrip(b"=").decode("ascii")
    loaded = _bound(
        monkeypatch,
        PYFLY_BATON_BROKER_CLIENT_SECRET="c" * 40,
        PYFLY_BATON_BROKER_REDIRECT_URI="https://id.example.org/realms/baton/broker/baton/endpoint",
        PYFLY_BATON_BROKER_SIGNING_KEYS=f"k2026={key}",
        PYFLY_BATON_BROKER_ACTIVE_SIGNING_KEY="k2026",
    )
    assert loaded.broker.configured is True
    assert list(loaded.broker.key_ring()) == ["k2026"]
    assert loaded.broker.redirect_uri == "https://id.example.org/realms/baton/broker/baton/endpoint"
