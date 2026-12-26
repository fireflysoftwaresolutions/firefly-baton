"""``listJournalEntries`` pages by cursor on PostgreSQL 17 (R15.3): a query that 1,234 entries match, read with the
default page size, answers 25 pages of at most 50 entries, each entry exactly once."""

from __future__ import annotations

import uuid
from typing import Any

from pyfly.context import ApplicationContext

from baton_protocol.ids import encode
from baton_server.journal.application.commands import ListJournalEntries
from baton_server.shared.kernel.events import EntryDraft
from packages.server.tests.integration.test_journal_filters import (  # noqa: F401 - the journal fixture
    Policies,
    admin,
    in_unit,
    journal,
    list_handler,
    record,
    settings,
)

MATCHING = 1_234


async def test_a_query_that_1234_entries_match_reads_in_25_pages_of_50_with_each_entry_once(
    journal: ApplicationContext,  # noqa: F811 - the fixture imported above
    organization: Any,
) -> None:
    """AC-72: 1,234 ``claim.granted`` entries match a query among others that do not; read with the default page
    size, the query answers 50 entries a page, 25 pages, and no entry twice or missing."""
    session = uuid.uuid4()
    claims = [uuid.uuid4() for _ in range(MATCHING)]
    granted = [EntryDraft("claim.granted", "claim", claim, {"mode": "exclusive"}) for claim in claims]
    released = [EntryDraft("claim.released", "claim", uuid.uuid4(), {"reason": "done"}) for _ in range(30)]
    for start in range(0, MATCHING, 200):
        await record(organization, session, *granted[start : start + 200], *released[start // 200 :: 7])
    handler = list_handler(Policies())

    pages: list[list[dict[str, Any]]] = []
    cursor: str | None = None
    while True:
        query = ListJournalEntries(
            admin(organization), project_id=organization.project_id, type="claim.granted", cursor=cursor
        )
        body = await in_unit(settings(organization), lambda read=query: handler.do_handle(read), read_only=True)
        pages.append(body["items"])
        cursor = body["next_cursor"]
        if cursor is None or len(pages) > 30:
            break

    assert [len(page) for page in pages] == [50] * 24 + [34]
    read = [item["subject"]["id"] for page in pages for item in page]
    assert len(read) == len(set(read)) == MATCHING
    assert set(read) == {encode("clm", claim) for claim in claims}
