"""Logs never carry baton tokens, JWTs, OAuth parameters or access reasons (C-BE-22), with the packaged
configuration on pyfly's redaction engine."""

from pathlib import Path
from typing import Any

import pytest
from pyfly.config.properties.logging import LoggingProperties
from pyfly.core import Config
from pyfly.logging.redaction.engine import build_redactor
from pyfly.logging.redaction.processor import make_structlog_redactor

from baton_server.shared.web.problems import trace_of

RESOURCES = Path(__file__).resolve().parents[3] / "src" / "baton_server" / "resources"
TOKEN = "btn_dev_" + "A" * 43 + "_BBBBBB"


@pytest.fixture
def redact() -> Any:
    properties = Config.from_file(RESOURCES / "pyfly.yaml", active_profiles=["prod"]).bind(LoggingProperties)
    redactor = build_redactor(properties.redaction)
    assert redactor is not None
    return make_structlog_redactor(redactor, properties.redaction.allow_fields, properties.redaction.deny_fields)


@pytest.mark.parametrize(
    ("line", "secret"),
    [
        (f"token {TOKEN} used", TOKEN),
        ("GET /auth/callback?code=s3cr3t&state=xyz", "s3cr3t"),
        ("POST /v1/auth/device/token device_code=d3v1c3", "d3v1c3"),
        ("jwt eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJhbmEifQ.c2lnbmF0dXJl", "eyJzdWIiOiJhbmEifQ"),
        ("Authorization: Bearer opaque-value-123", "opaque-value-123"),
    ],
)
def test_secrets_in_the_event_text_are_redacted(redact: Any, line: str, secret: str) -> None:
    event = redact(None, "info", {"event": line})
    assert secret not in event["event"]


def test_denied_fields_are_redacted_whatever_they_hold(redact: Any) -> None:
    event = redact(
        None,
        "info",
        {
            "event": "member_history_read",
            "access_reason": "Reviewing the incident of 12 December for the audit",
            "authorization": "Bearer abc",
            "cookie": "baton_session=abc",
        },
    )
    assert "incident" not in event["access_reason"]
    assert "abc" not in event["authorization"]
    assert "abc" not in event["cookie"]


def test_typeids_and_request_ids_stay_readable(redact: Any) -> None:
    event = redact(None, "info", {"event": "claim granted clm_01jfb0q4z6x8n2m4k6h8g0f2d4", "request_id": "req-42"})
    assert "clm_01jfb0q4z6x8n2m4k6h8g0f2d4" in event["event"]
    assert event["request_id"] == "req-42"


def test_the_trace_of_an_unexpected_error_is_redacted_like_any_field(redact: Any) -> None:
    try:
        raise RuntimeError(f"the upstream refused {TOKEN}")
    except RuntimeError as error:
        event = redact(None, "error", {"event": "unhandled_error", "trace": trace_of(error)})
    assert TOKEN not in event["trace"]
    assert "RuntimeError: the upstream refused" in event["trace"]
