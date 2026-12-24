"""A standup shows its times in the reader's time zone, with the zone named (R31.2, EC-33)."""

from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_knowledge import Web, reports  # noqa: F401

SINCE = "/v1/reports/standup?since=2027-03-26T16:00:00Z&tz=Europe/Madrid"


def test_a_standup_since_friday_17_00_in_madrid_shows_since_in_madrid_time(reports: Web) -> None:  # noqa: F811
    """AC-84, the server's side (the device CLI reads "since Friday 17:00" in the reader's zone): Lea's
    standup since Friday 2027-03-26 16:00 UTC, read in Europe/Madrid, shows since as 17:00 CET, in the answer and in
    the Markdown, with the zone named."""
    standup = answer(reports.client.get(SINCE, headers=bearer("ana")), "reportStandup", 200)
    markdown = reports.client.get(f"{SINCE}&format=markdown", headers=bearer("ana"))

    assert (standup["since"], standup["time_zone"]) == ("2027-03-26T17:00:00+01:00", "Europe/Madrid")
    assert markdown.body.decode().splitlines()[0] == "# Standup since 2027-03-26 17:00 (Europe/Madrid)"


def test_a_standup_in_a_zone_that_is_not_an_iana_zone_is_422(reports: Web) -> None:  # noqa: F811
    """A tz that names no IANA time zone is refused, instead of being echoed beside times shown in UTC."""
    refused = reports.client.get(
        "/v1/reports/standup?since=2027-03-26T16:00:00Z&tz=Mars/Olympus", headers=bearer("ana")
    )

    assert answer(refused, "reportStandup", 422)["slug"] == "validation"


def test_a_standup_in_a_zone_of_300_characters_is_422(reports: Web) -> None:  # noqa: F811
    """A name of 256 characters or more is no zone either: refused as unknown, not answered with a server error."""
    long = "Europe/" + "x" * 300
    refused = reports.client.get(f"/v1/reports/standup?since=2027-03-26T16:00:00Z&tz={long}", headers=bearer("ana"))

    assert answer(refused, "reportStandup", 422)["slug"] == "validation"
