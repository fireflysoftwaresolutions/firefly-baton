"""The served application takes a console violation report with no token, CSRF header or Idempotency-Key
(``reportCspViolation``, public): the report filter answers before the CSRF check and authentication."""

from __future__ import annotations

import json

import httpx
import pytest

from packages.server.tests.mcp.conftest import Running

pytestmark = pytest.mark.asyncio(loop_scope="module")

REPORT = {"csp-report": {"effective-directive": "style-src-elem", "disposition": "report", "blocked-uri": "inline"}}


async def test_a_browsers_report_is_taken_without_credentials_even_with_a_console_cookie(application: Running) -> None:
    async with httpx.AsyncClient(base_url=application.url) as browser:
        answer = await browser.post(
            "/v1/csp-reports",
            content=json.dumps(REPORT).encode(),
            headers={"Content-Type": "application/csp-report", "Cookie": "baton_session=whatever"},
        )
        oversized = await browser.post(
            "/v1/csp-reports",
            content=json.dumps({"csp-report": {"script-sample": "x" * 9000}}).encode(),
            headers={"Content-Type": "application/csp-report"},
        )

    assert answer.status_code == 204, answer.text
    assert oversized.status_code == 413
