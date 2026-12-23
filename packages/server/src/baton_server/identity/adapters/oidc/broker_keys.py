"""The broker's signing key ring (ADR 0049 decision 13): ``baton.broker.signing-keys`` and ``active-signing-key``.

The active key signs every ID token, ES256 only, with its ``kid`` in the header. ``jwks`` publishes the public half
of every key of the ring, the active one included, so a key added to the ring is published before it signs, and a
retired key stays published as long as it is left in the ring: the windows themselves (10 minutes before a key
signs, 15 minutes after it last signed) are the rotation steps of deploy/keycloak/README.md.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm
from pyfly.container import component

from baton_server.configuration import BatonProperties
from baton_server.identity.application.broker import BrokerSigner

ALGORITHM = "ES256"


class KeyRingSigner(BrokerSigner):
    """Signs with the active key of a ring of P-256 keys; publishes all of them, sorted by ``kid``."""

    def __init__(self, ring: Mapping[str, ec.EllipticCurvePrivateKey], active: str | None) -> None:
        if active is not None and active not in ring:
            raise ValueError("the active signing key is not in the ring")
        self._ring = dict(ring)
        self._active = active

    @property
    def configured(self) -> bool:
        return self._active is not None

    def sign(self, claims: Mapping[str, Any]) -> str:
        if self._active is None:
            raise RuntimeError("the broker has no signing key")
        return jwt.encode(
            dict(claims), self._ring[self._active], algorithm=ALGORITHM, headers={"kid": self._active, "typ": "JWT"}
        )

    def jwks(self) -> dict[str, Any]:
        keys = []
        for kid in sorted(self._ring):
            public = ECAlgorithm.to_jwk(self._ring[kid].public_key(), as_dict=True)
            keys.append(
                {
                    "kty": "EC",
                    "crv": "P-256",
                    "x": public["x"],
                    "y": public["y"],
                    "kid": kid,
                    "use": "sig",
                    "alg": ALGORITHM,
                }
            )
        return {"keys": keys}


@component
class ConfiguredBrokerSigner(KeyRingSigner):
    """The ring of ``baton.broker``; unconfigured, it signs nothing and publishes an empty key set."""

    def __init__(self, properties: BatonProperties) -> None:
        broker = properties.broker
        super().__init__(broker.key_ring(), broker.active_signing_key)
