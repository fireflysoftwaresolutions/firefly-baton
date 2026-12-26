"""A standup's since is read in the reader's time zone (R31.2, EC-33): "since Friday 17:00" is Friday 17:00 where
the reader is, across a daylight saving change, and the server gets it as an RFC 3339 time with that zone."""

from __future__ import annotations

import datetime as dt
import urllib.parse
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import pytest
from baton_cli_testing.cli import MEMBER, PROJECT, Baton, git_folder, signed_in

from baton_cli.context import CommandError
from baton_cli.knowledge import since_in_zone

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

MADRID = ZoneInfo("Europe/Madrid")
MONDAY_09_00_MADRID = dt.datetime(2027, 3, 29, 7, 0, tzinfo=dt.UTC)
EMPTY: dict[str, object] = {"since": "2027-03-26T17:00:00+01:00", "time_zone": "Europe/Madrid", "entries": []}


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    api.answer("resolveProject", {"project": {"id": PROJECT, "key": "acme/market-study"}, "coordinated": True})
    return signed_in(sandbox, api.origin, git_folder(tmp_path / "market-study"))


def test_since_friday_17_00_on_monday_after_the_clocks_change_is_16_00_utc() -> None:
    """AC-84, the device CLI's side (the server's shows since in Madrid time): Lea, in Europe/Madrid, asks on
    Monday 2027-03-29 at 09:00 CEST for "since Friday 17:00": Friday 2027-03-26 17:00 CET, 16:00 UTC."""
    assert since_in_zone("Friday 17:00", MADRID, MONDAY_09_00_MADRID) == "2027-03-26T16:00:00Z"


def test_since_yesterday_17_00_on_the_day_the_clocks_change_counts_23_hours() -> None:
    """On Sunday 2027-03-28, the day Madrid moves to CEST, "yesterday 17:00" is Saturday 17:00 CET, 16:00 UTC: the
    day boundary counts 23 hours, not 24."""
    sunday_18_00 = dt.datetime(2027, 3, 28, 16, 0, tzinfo=dt.UTC)

    assert since_in_zone("yesterday 17:00", MADRID, sunday_18_00) == "2027-03-27T16:00:00Z"


def test_since_today_and_a_time_alone_are_today_and_a_weekday_that_is_today_but_later_is_last_week() -> None:
    """Today 08:00 and 08:00 alone are this morning; "Monday 10:00" asked on Monday at 09:00 is a week ago."""
    assert since_in_zone("today 08:00", MADRID, MONDAY_09_00_MADRID) == "2027-03-29T06:00:00Z"
    assert since_in_zone("08:00", MADRID, MONDAY_09_00_MADRID) == "2027-03-29T06:00:00Z"
    assert since_in_zone("Monday 10:00", MADRID, MONDAY_09_00_MADRID) == "2027-03-22T09:00:00Z"


def test_an_rfc_3339_since_passes_as_it_is_and_words_it_cannot_read_are_refused() -> None:
    """A time with its zone needs no reading; "last sprint" is neither a time nor a day and a time."""
    assert since_in_zone("2026-12-20T09:00:00Z", MADRID, MONDAY_09_00_MADRID) == "2026-12-20T09:00:00Z"
    with pytest.raises(CommandError, match="since"):
        since_in_zone("last sprint", MADRID, MONDAY_09_00_MADRID)


def test_the_standup_reads_a_relative_since_in_the_readers_own_zone_and_sends_it(baton: Baton, api: ApiServer) -> None:
    """With no --tz, "since Friday 17:00" is read in the time zone of the reader's profile, and the standup asks the
    server for that zone, so its times show in it: the since sent is a Friday at 17:00 in Madrid."""
    api.answer("getMe", {"member": {"id": MEMBER, "display_name": "Lea Vidal", "time_zone": "Europe/Madrid"}})
    api.answer("reportStandup", EMPTY)

    code, out, _ = baton("standup", "--since", "Friday 17:00")

    assert (code, out) == (0, "Nothing happened since 2027-03-26T17:00:00+01:00.\n")
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(api.calls("reportStandup")[0].path).query)
    since = dt.datetime.fromisoformat(query["since"][0]).astimezone(MADRID)
    assert (since.strftime("%A %H:%M"), query["tz"]) == ("Friday 17:00", ["Europe/Madrid"])


def test_a_zone_of_300_characters_is_refused_in_words(baton: Baton, api: ApiServer) -> None:
    """A --tz of 256 characters or more names no zone: the command says so instead of failing with a traceback."""
    code, _, err = baton("standup", "--since", "Friday 17:00", "--tz", "Europe/" + "x" * 300)

    assert (code != 0, "--tz names an IANA time zone" in err, "Traceback" in err) == (True, True, False)
    assert api.calls("reportStandup") == []
