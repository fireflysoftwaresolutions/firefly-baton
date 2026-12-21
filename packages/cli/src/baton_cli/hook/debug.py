"""Debug output for the CLI: stderr only, and only after redaction (C-DX-11, the same patterns as C-BE-22).

``BATON_DEBUG=1`` (or ``--debug`` on a command) turns it on. stdout belongs to the host's hook protocol and is never
used for debugging.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping

_PATTERNS = (
    re.compile(r"btn_[A-Za-z]+_[0-9A-Za-z]+(?:_[0-9A-Za-z]+)?"),
    re.compile(r"eyJ[0-9A-Za-z_-]+\.[0-9A-Za-z_-]+\.[0-9A-Za-z_-]*"),
    re.compile(r"(?i)(authorization|cookie)(\s*[:=]\s*)(\S+(?:\s+\S+)?)"),
    re.compile(r"(?i)\b(code|state|device_code)=([^&\s]+)"),
)


def redact(text: str) -> str:
    """Replace tokens, JWT-shaped strings, credential headers and OAuth parameters with ``[redacted]``."""
    text = _PATTERNS[0].sub("[redacted]", text)
    text = _PATTERNS[1].sub("[redacted]", text)
    text = _PATTERNS[2].sub(lambda match: f"{match.group(1)}{match.group(2)}[redacted]", text)
    return _PATTERNS[3].sub(lambda match: f"{match.group(1)}=[redacted]", text)


def enabled(environment: Mapping[str, str]) -> bool:
    return environment.get("BATON_DEBUG", "") not in ("", "0", "false")


def debug(environment: Mapping[str, str], message: str) -> None:
    if enabled(environment):
        sys.stderr.write("baton debug: " + redact(message) + "\n")
        sys.stderr.flush()
