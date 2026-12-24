"""A dataset source is an address only, and a research corpus keeps a version per change (R42.3, R42.4), over HTTP:
baton never connects to the warehouse a dataset names, and each change of a corpus names its member and time.

D968: a bound corpus is at version 1 (the contract's minimum), so two additions and a removal take it to version 4;
the removal's member and time are its journal entry's."""

from __future__ import annotations

import socket
from typing import Any

import pytest

from packages.server.tests.unit.portfolio.test_portfolio_services import ANA, BEN
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_portfolio import RETRIEVED, Web, register, web

__all__ = ["web"]  # the fixture this file's tests take

DATASET = "bigquery://acme-analytics/sales.orders"
CORPUS = {"url": "urn:baton:corpus:eu-pricing", "kind": "corpus", "name": "EU pricing"}


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every way out to the network refuses and is recorded, as on a server with no route to BigQuery."""
    tried: list[Any] = []

    def refused(*args: Any, **_: Any) -> Any:
        tried.append(args)
        raise OSError("no route to the network")

    monkeypatch.setattr(socket, "create_connection", refused)
    monkeypatch.setattr(socket, "getaddrinfo", refused)
    monkeypatch.setattr(socket.socket, "connect", lambda self, *args: refused(*args))
    monkeypatch.setattr(socket.socket, "connect_ex", lambda self, *args: refused(*args))
    return tried


def test_a_dataset_is_added_without_a_connection_and_a_corpus_is_versioned_with_the_member_and_time_of_each_change(
    web: Web, no_network: list[Any]
) -> None:
    """AC-244: with no route to BigQuery, Ana adds the dataset source ``bigquery://acme-analytics/sales.orders``; it
    is added and nothing tried the network. Ben adds two entries to the corpus "EU pricing" and Ana removes one: the
    corpus is at version 4 (D968) listing the other, each addition names Ben and its time, and the removal's journal
    entry names Ana, its time and the version it made."""
    project = answer(register(web), "createProject", 201)["id"]
    sources = f"/v1/projects/{project}/sources"
    dataset = web.client.post(sources, headers=bearer("ana"), json={"url": DATASET, "kind": "dataset"})
    added = answer(dataset, "bindSource", 201)["source"]
    assert (added["kind"], added["display_url"]) == ("dataset", DATASET)
    assert no_network == [], "adding a dataset source never connects to it"

    corpus = answer(web.client.post(sources, headers=bearer("ana"), json=CORPUS), "bindSource", 201)["source"]
    entries = f"/v1/sources/{corpus['id']}/corpus-entries"
    first, second = (
        answer(
            web.client.post(
                entries,
                headers=bearer("ben"),
                json={"uri": f"https://example.org/{name}.pdf", "title": title, "retrieved_at": RETRIEVED},
            ),
            "addCorpusEntry",
            201,
        )
        for name, title in (("de-fees", "German fee survey"), ("fr-fees", "French fee survey"))
    )
    removed = web.client.delete(f"{entries}/{first['id']}", headers=bearer("ana"))
    assert answer(removed, "removeCorpusEntry", 204) is None

    now = answer(web.client.get(entries, headers=bearer("ben")), "listCorpusEntries", 200)
    assert (now["corpus_version"], [item["id"] for item in now["items"]]) == (4, [second["id"]])
    assert [(entry["added_in_version"], entry["added_by"]["member"]["display_name"]) for entry in (first, second)] == [
        (2, "Ben"),
        (3, "Ben"),
    ]
    assert first["added_at"] <= second["added_at"]
    changes = [
        (entry.type, entry.payload["corpus_version"], entry.attribution.member_id, entry.recorded_at)
        for chain in web.harness.memory.entries_by_chain.values()
        for entry in chain
        if entry.type.startswith("corpus.entry_")
    ]
    assert [change[:3] for change in changes] == [
        ("corpus.entry_added", 2, BEN),
        ("corpus.entry_added", 3, BEN),
        ("corpus.entry_removed", 4, ANA),
    ]
    assert all(change[3] is not None for change in changes)
    assert no_network == []
