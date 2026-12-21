"""RFC 8785 (JCS) for registry documents: their digest and their size limit (ADR 0033, ADR 0035).

The journal's canonical form (``baton_protocol.canonical``) is JCS over a restricted domain of snake_case keys and
integers; registry documents are JSON Schemas with keys such as ``$ref`` and ``additionalProperties`` and numbers
such as ``0.5``, so they take the whole of RFC 8785: object members sorted by the UTF-16 code units of their names,
strings with the minimal escapes of JSON, and numbers written as ECMAScript writes a double.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from typing import cast


class NotCanonicalError(ValueError):
    """A value JSON cannot carry: a NaN or an infinity, a non-string key, or a Python object."""


def _number(value: float) -> str:
    if math.isnan(value) or math.isinf(value):
        raise NotCanonicalError("NaN and infinities are not JSON numbers")
    if value == 0:
        return "0"
    if value.is_integer() and abs(value) < 2**53:
        return str(int(value))
    sign = "-" if value < 0 else ""
    mantissa, _, exponent = repr(abs(value)).partition("e")
    whole, _, fraction = mantissa.partition(".")
    digits = (whole + fraction).lstrip("0")
    point = len(whole.lstrip("0")) if whole.strip("0") else -(len(fraction) - len(fraction.lstrip("0")))
    n = point + (int(exponent) if exponent else 0)  # value = 0.digits * 10^n
    digits = digits.rstrip("0")
    k = len(digits)
    if k <= n <= 21:
        return sign + digits + "0" * (n - k)
    if 0 < n <= 21:
        return sign + digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * -n + digits
    e = n - 1
    tail = "." + digits[1:] if k > 1 else ""
    return f"{sign}{digits[0]}{tail}e{'+' if e > 0 else '-'}{abs(e)}"


def _encode(value: object, out: list[str]) -> None:
    if value is None:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, int):
        out.append(str(value))
    elif isinstance(value, float):
        out.append(_number(value))
    elif isinstance(value, str):
        out.append(json.dumps(value, ensure_ascii=False))
    elif isinstance(value, Mapping):
        members = cast("Mapping[object, object]", value)
        if not all(isinstance(key, str) for key in members):
            raise NotCanonicalError("object member names are strings")
        out.append("{")
        for index, key in enumerate(sorted(cast("list[str]", list(members)), key=lambda k: k.encode("utf-16-be"))):
            if index:
                out.append(",")
            out.append(json.dumps(key, ensure_ascii=False))
            out.append(":")
            _encode(members[key], out)
        out.append("}")
    elif isinstance(value, list | tuple):
        out.append("[")
        for index, item in enumerate(cast("list[object]", value)):
            if index:
                out.append(",")
            _encode(item, out)
        out.append("]")
    else:
        raise NotCanonicalError(f"{type(value).__name__} is not a JSON value")


def jcs(value: object) -> bytes:
    """The RFC 8785 bytes of ``value``."""
    out: list[str] = []
    _encode(value, out)
    return "".join(out).encode("utf-8")


def digest(value: object) -> bytes:
    """SHA-256 of the RFC 8785 form: the digest the registry stores for a published document."""
    return hashlib.sha256(jcs(value)).digest()
