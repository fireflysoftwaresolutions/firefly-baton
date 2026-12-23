"""What the server's log redaction keeps of sign-in and download requests (ADR 0049 decisions 2 and 3, D310).

The redactor is built from ``resources/pyfly.yaml`` as the server builds it, and run on access log lines: a typed
email keeps only its domain, an identity link's id is replaced, a data request download's one-time reference is
replaced, and other record ids stay for support.
"""

from __future__ import annotations

from importlib.resources import files
from typing import Any, cast

import pytest
import yaml
from pyfly.logging.redaction.engine import RegexRedactor


def redactor() -> RegexRedactor:
    document = yaml.safe_load(files("baton_server.resources").joinpath("pyfly.yaml").read_text(encoding="utf-8"))
    redaction = cast("dict[str, Any]", document["pyfly"]["logging"]["redaction"])
    return RegexRedactor(
        redaction["entities"],
        redaction["mask"],
        redaction["extra-patterns"],
        redaction["preserve-patterns"],
    )


@pytest.mark.parametrize(
    "line",
    [
        "GET /auth/login?login_hint=omar%40acme.example&return_to=%2F HTTP/1.1",
        "GET /auth/login?return_to=%2F&login_hint=omar.k%2Bbaton%40acme.example HTTP/1.1",
    ],
)
def test_a_typed_email_keeps_only_its_domain(line: str) -> None:
    redacted = redactor().redact(line)

    assert "omar" not in redacted
    assert "acme.example" in redacted


def test_an_identity_links_id_is_replaced_and_other_ids_stay() -> None:
    line = "GET /link/lnk_01jfb0q4z6x8n2m4k6h8g0f2d4 member=mbr_01jfb0q4z6x8n2m4k6h8g0f2d5"

    redacted = redactor().redact(line)

    assert "lnk_01jfb0q4z6x8n2m4k6h8g0f2d4" not in redacted
    assert "mbr_01jfb0q4z6x8n2m4k6h8g0f2d5" in redacted


def test_a_data_request_downloads_one_time_reference_is_replaced() -> None:
    ref = "Zm9vYmFyYmF6cXV4LTEyMzQ1Njc4OTBhYmNkZWZnaGk"
    line = f"GET /v1/data-requests/drq_01jfb0q4z6x8n2m4k6h8g0f2d4/artifact?ref={ref} HTTP/1.1 200"

    redacted = redactor().redact(line)

    assert len(ref) == 43
    assert ref not in redacted
    assert "drq_01jfb0q4z6x8n2m4k6h8g0f2d4" in redacted
