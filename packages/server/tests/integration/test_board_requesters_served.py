"""The served application binds the board's take requesters to the PostgreSQL read (``BoardCard.take_requested_by``,
D403): without it every card would name nobody, whatever its open take requests."""

from __future__ import annotations

from baton_server.work.adapters.persistence.board import SqlBoard
from baton_server.work.application.board import BoardDeps
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running

port, application = served.port, served.application


def test_the_board_reads_who_asks_to_take_its_cards_from_the_inbox_requests(application: Running) -> None:
    assert isinstance(application.bean(BoardDeps).requesters, SqlBoard)
