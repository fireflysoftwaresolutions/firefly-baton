"""RFC 8785 (JCS) for registry documents: their digest and their size limit (ADR 0033, ADR 0035, ADR 0055).

The journal's canonical form (``baton_protocol.canonical.canonical_json``) is JCS over a restricted domain of
snake_case keys and integers; registry documents are JSON Schemas with keys such as ``$ref`` and
``additionalProperties`` and numbers such as ``0.5``, so they take the whole of RFC 8785, which
``baton_protocol.canonical.jcs`` writes for the server and its request digests alike.
"""

from __future__ import annotations

import hashlib

from baton_protocol.canonical import CanonicalValueError, jcs

NotCanonicalError = CanonicalValueError
"""A value RFC 8785 cannot write: a NaN or an infinity, an integer outside the safe range, a lone surrogate, a
non-string key, nesting deeper than 64 or a Python object."""


def digest(value: object) -> bytes:
    """SHA-256 of the RFC 8785 form: the digest the registry stores for a published document."""
    return hashlib.sha256(jcs(value)).digest()


__all__ = ["NotCanonicalError", "digest", "jcs"]
