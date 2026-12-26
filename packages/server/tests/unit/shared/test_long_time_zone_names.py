"""A time zone name of 256 characters or more is no IANA zone: Python's zoneinfo raises OSError (the file name is too
long) instead of ZoneInfoNotFoundError, and each place that reads a zone a caller names answers as for any unknown
zone, never with a server error."""

import pytest

from baton_server.integration.mcp.fallback import zone_of
from baton_server.knowledge.application.reports import reader_zone
from baton_server.ledger.domain.accounting import zone
from baton_server.portfolio.domain.projects import valid_time_zone
from baton_server.shared.kernel.errors import ValidationFailed

LONG = "Europe/" + "x" * 300


def test_a_standup_and_a_ledger_report_refuse_a_zone_of_300_characters_as_unknown() -> None:
    for read in (reader_zone, zone):
        with pytest.raises(ValidationFailed) as refused:
            read(LONG)
        assert refused.value.extensions["errors"] == [{"pointer": "/tz", "message": "unknown time zone"}]


def test_a_project_refuses_a_zone_of_300_characters_and_a_chat_falls_back_to_utc() -> None:
    with pytest.raises(ValidationFailed) as refused:
        valid_time_zone(LONG)

    assert refused.value.extensions["errors"][0]["pointer"] == "/time_zone"
    assert zone_of(LONG).key == "UTC"
